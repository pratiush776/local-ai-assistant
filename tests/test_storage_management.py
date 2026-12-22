"""Storage, media lineage, and the real host's idle deletion sweep."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import test_api_app as api
import test_picture_sequence as sequence
import test_pictures as chat

from assistant import machine
from assistant.api import storage_management as storage
from assistant.conversations import attachments, harvest, record, store
from assistant.jobs import control
from assistant.media import jobs

db, client, start, names, ran = api.db, api.client, api.start, api.names, api.ran
paired, picture_engine = sequence.paired, sequence.picture_engine
engine, ffmpeg = sequence.engine, sequence.ffmpeg


def review(tid):
    return f"/v0/storage/threads/{tid}"


def file(tid, key):
    return f"{review(tid)}/files/{key}"


def keep(key):
    return f"/v0/storage/kept/{key}"


def photo(tid, db, data=chat.PNG):
    return attachments.save(tid, data, db_path=db)["id"]


def test_keep_is_an_independent_link_and_no_second_charge(client, db):
    tid = chat.new_thread(client)
    api.whole_turn(client, tid, "a distinct test chat")
    key = photo(tid, db)
    for _ in range(2):
        assert client.put(file(tid, key) + "/keep").status_code == 204
    source = db.parent / "attachments" / tid / key
    retained = db.parent / storage.KEPT / key
    assert source.samefile(retained)
    overview = client.get("/v0/storage")
    assert overview.headers["cache-control"] == "no-store"
    totals = overview.json()
    assert totals["media_bytes"] == len(chat.PNG)
    assert totals["kept_bytes"] == 0
    [entry] = totals["threads"]
    assert entry == client.get(review(tid)).json()
    assert entry["files"][0]["kept"] and entry["files"][0]["origin"] == "upload"
    assert client.delete(f"/v0/threads/{tid}?unsaved=discard").status_code == 204
    totals = client.get("/v0/storage").json()
    assert not totals["threads"] and totals["media_bytes"] == 0
    assert totals["kept_bytes"] == len(chat.PNG)
    assert tid not in str(totals) and "distinct test chat" not in str(totals)
    [item] = totals["kept"]
    assert item["id"] == key and item["source_ids"] == []
    kept = client.get(keep(key))
    assert kept.headers["cache-control"] == "no-store"
    assert kept.content == chat.PNG
    assert client.delete(keep(key)).status_code == 204
    assert client.get(keep(key)).status_code == 404 and not retained.exists()


def test_unkeep_and_remove_are_independent_and_scoped(client, db):
    tid, other = chat.new_thread(client), chat.new_thread(client)
    key = photo(tid, db)
    assert client.put(file(other, key) + "/keep").status_code == 404
    assert client.delete(file(other, key)).status_code == 404
    assert client.delete(file(tid, "bad")).status_code == 404
    assert client.get(keep("bad")).status_code == 404
    assert client.put(file(tid, key) + "/keep").status_code == 204
    assert client.delete(keep(key)).status_code == 204
    assert attachments.read(tid, key, db_path=db)[0] == chat.PNG
    assert client.put(file(tid, key) + "/keep").status_code == 204
    assert client.delete(file(tid, key)).status_code == 204
    assert client.delete(file(tid, key)).status_code == 404
    assert client.get(keep(key)).content == chat.PNG


def test_reused_upload_removed_from_every_turn_without_removing_text(client, db):
    tid = chat.new_thread(client)
    key, other = photo(tid, db), photo(tid, db)
    images = attachments.described(tid, [key, other], db_path=db)
    for n in range(2):
        record.append_user(
            tid, f"t{n}", "Keep this", surface="web", attachments=images, db_path=db
        )
    assert client.delete(file(tid, key)).status_code == 204
    turns = chat.read_thread(client, tid)["turns"]
    assert len(turns) == 2
    for turn in turns:
        assert turn["user"] == "Keep this"
        assert turn["user_attachments"] == [images[1]]


def test_generation_video_and_edit_survive_removal_of_the_parent(
    paired, db, model_server
):
    tid = chat.new_thread(paired)
    request = sequence.preview(paired, tid, model_server)
    answer = chat.answered(paired, tid, request, "yes")
    first, movie = [m["data"] for m in answer if m["event"] == "job"]
    source = chat.ended(paired, first["id"])["attachment"]["id"]
    film = chat.ended(paired, movie["id"])["attachment"]["id"]
    chat.idle(paired, tid)
    response = paired.post(
        f"/v0/threads/{tid}/messages",
        json={
            "text": "Flip horizontally",
            "edit": True,
            "attachments": [source],
            "client_id": "branch",
        },
    )
    question = list(chat.parse(response))[-2]["data"]["request_id"]
    answer = chat.answered(paired, tid, question, "yes")
    edit = chat.ended(paired, chat.job_in(answer)["id"])["attachment"]["id"]
    chat.idle(paired, tid)
    files = paired.get(review(tid)).json()["files"]
    assert [f["version"] for f in files] == ["Generated", "Clip", "Edit 1"]
    assert files[1]["duration_s"] == 4
    assert files[-1]["label"] == "Flip horizontally"
    assert files[-1]["source_label"] == files[1]["source_label"] == "Generated"
    assert "Flip horizontally" not in paired.get("/v0/storage").text
    assert [f["origin"] for f in files] == ["generation", "video", "edit"]
    assert [f["source_ids"] for f in files] == [[], [source], [source]]
    assert paired.delete(file(tid, source)).status_code == 204
    assert paired.get(f"/v0/jobs/{first['id']}").status_code == 404
    assert paired.get(f"/v0/threads/{tid}/attachments/{source}").status_code == 404
    assert [f["id"] for f in paired.get(review(tid)).json()["files"]] == [film, edit]
    old, new = chat.read_thread(paired, tid)["turns"]
    assert [a["id"] for a in old["reply_attachments"]] == [film]
    assert [j["id"] for j in old["jobs"]] == [movie["id"]]
    assert new["user_attachments"] == []
    assert [a["id"] for a in new["reply_attachments"]] == [edit]
    assert paired.put(file(tid, film) + "/keep").status_code == 204
    clip = paired.get(f"/v0/threads/{tid}/attachments/{film}").content
    assert paired.delete(f"/v0/threads/{tid}?unsaved=discard").status_code == 204
    part = paired.get(keep(film), headers={"Range": "bytes=0-11"})
    assert part.status_code == 206 and part.content == clip[:12]


def test_ongoing_render_protects_source_and_chat(client, db):
    tid = old_thread(db)
    key = photo(tid, db)
    job, _ = jobs.make(tid, "version", "one", "small", 8, db_path=db, source_ids=(key,))
    assert client.delete(file(tid, key)).status_code == 409
    assert sweep(client) == []
    assert client.get(review(tid)).status_code == 200
    jobs.cancel(job.id, db_path=db)
    assert client.delete(file(tid, key)).status_code == 204
    assert sweep(client) == [tid]


def test_pending_sources_and_the_root_of_a_branch(paired, db):
    tid = chat.new_thread(paired)
    original = photo(tid, db)
    parent = original
    for n in range(2):
        request = paired.post(
            f"/v0/threads/{tid}/messages",
            json={
                "text": "Flip horizontally",
                "edit": True,
                "attachments": [parent],
                "client_id": f"step-{n}",
            },
        )
        question = list(chat.parse(request))[-2]["data"]["request_id"]
        chat.idle(paired, tid)
        assert paired.delete(file(tid, parent)).status_code == 409
        answer = chat.answered(paired, tid, question, "yes")
        child = chat.ended(paired, chat.job_in(answer)["id"])["attachment"]["id"]
        chat.idle(paired, tid)
        if n == 0:
            parent = child
    assert paired.delete(file(tid, parent)).status_code == 204
    first, latest = paired.get(review(tid)).json()["files"]
    assert first["version"] == "Original"
    assert latest["version"] == "Edit 2" and latest["source_label"] == "Edit 1"
    assert first["root_id"] == latest["root_id"] == original
    assert latest["source_ids"] == [parent] and latest["id"] == child
    for turn in chat.read_thread(paired, tid)["turns"]:
        for part in turn["parts"]:
            if part["type"] == "decision":
                assert parent not in part["decision"].get("source_ids", [])
    assert paired.delete(file(tid, child)).status_code == 204
    # Removing an edit must not make a subsequent "edit it" silently
    # choose the old source associated with that turn.
    assert not jobs.of_thread(tid, db_path=db)[-1].attachment_id


def test_unlink_failure_keeps_job_and_file(paired, db, monkeypatch, model_server):
    tid = chat.new_thread(paired)
    request = sequence.preview(paired, tid, model_server)
    answer = chat.answered(paired, tid, request, "yes")
    first, movie = [m["data"] for m in answer if m["event"] == "job"]
    key = chat.ended(paired, first["id"])["attachment"]["id"]
    assert chat.ended(paired, movie["id"])["state"] == "done"

    def refused(*args, **kwargs):
        raise OSError("file in use")

    monkeypatch.setattr(attachments, "discard", refused)
    assert paired.delete(file(tid, key)).status_code == 500
    assert jobs.get(first["id"], db_path=db).attachment_id == key
    assert attachments.read(tid, key, db_path=db)[0] == chat.PNG


def old_thread(db, days=31, saved=True):
    stamp = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    tid = store.create_thread(now=stamp, db_path=db)
    record.append_user(
        tid, "turn-" + tid, "Synthetic", surface="web", now=stamp, db_path=db
    )
    if saved:
        assert harvest.harvest_chat(
            tid, datetime.now(UTC), distill=lambda *_: None, db_path=db
        )
    return tid


def sweep(client):
    job = client.app.state.sweeps.get_job("conversation-expiry")
    return job.func(*job.args)


def test_expiry_requires_success_idle_and_unpinned_and_preserves_keep(client, db):
    eligible = old_thread(db)
    pinned = old_thread(db)
    pending = old_thread(db, saved=False)
    recent = old_thread(db, days=29)
    key = photo(eligible, db)
    assert client.put(file(eligible, key) + "/keep").status_code == 204
    assert client.put(review(pinned) + "/pin", json={"pinned": True}).status_code == 204
    assert client.get(review(pinned)).json()["expires_at"] is None
    assert chat.read_thread(client, pinned)["pinned"]
    assert sweep(client) == [eligible]
    assert client.get(review(eligible)).status_code == 404
    assert client.get(keep(key)).content == chat.PNG
    remaining = client.get("/v0/storage").json()["threads"]
    assert {t["thread_id"] for t in remaining} == {pinned, pending, recent}
    assert (
        client.put(review(pinned) + "/pin", json={"pinned": False}).status_code == 204
    )
    assert sweep(client) == [pinned]


@pytest.mark.parametrize("condition", ["paused", "busy", "away", "changed"])
def test_expiry_respects_guards_and_rechecks_after_scan(
    client, db, monkeypatch, condition
):
    tid = old_thread(db)
    _, live, keeper = client.app.state.sweeps.get_job("conversation-expiry").args
    if condition == "paused":
        monkeypatch.setattr(control, "jobs_enabled", lambda: False)
    elif condition == "busy":
        monkeypatch.setattr(live, "settle", lambda _: False)
    elif condition == "away":
        monkeypatch.setattr(keeper, "away", lambda: {"kind": "video"})
    else:

        def return_to_chat(thread_id):
            record.append_user(thread_id, "new", "Back", surface="web", db_path=db)
            return True

        monkeypatch.setattr(live, "settle", return_to_chat)
    assert sweep(client) == []
    assert live.held(tid) is None
    assert store.get_thread(tid, db_path=db)


def test_totals_count_only_profile_files_and_known_models_once(client, db, monkeypatch):
    for folder in ("blobs", "media-scratch", ".private", "external"):
        directory = db.parent / folder
        directory.mkdir(exist_ok=True)
        (directory / "example").write_bytes(folder.encode())
    root = db.parent / "external"
    (root / "linked").hardlink_to(root / "example")
    pictures = chat.engine_at(db.parent / "draw", root)
    model = db.parent / "model.gguf"
    model.write_bytes(b"the model")
    monkeypatch.setattr(storage.gateway, "model_files", lambda: [model])
    info = storage.overview(db, machine.Machine(pictures=pictures))
    assert info["knowledge_bytes"] == len(b"blobs")
    assert info["temporary_bytes"] == len(b"media-scratch")
    assert info["models_bytes"] == len(b"external" + b"the model")
    assert info["other_bytes"] == db.stat().st_size
    assert info["total_bytes"] == sum(
        info[k]
        for k in (
            "knowledge_bytes",
            "temporary_bytes",
            "models_bytes",
            "other_bytes",
            "media_bytes",
            "kept_bytes",
        )
    )
    monkeypatch.setattr(
        storage.shutil, "disk_usage", lambda _: SimpleNamespace(free=92)
    )
    assert client.get("/v0/storage/pressure").json() == {
        "free_bytes": 92,
        "low_space": True,
    }


def test_no_inventory_or_keep_via_symlink(client, db):
    tid = chat.new_thread(client)
    key = photo(tid, db)
    folder = db.parent / "attachments" / tid
    fake = "e" * 32
    (folder / fake).symlink_to(folder / key)
    assert [f["id"] for f in client.get(review(tid)).json()["files"]] == [key]
    assert client.put(file(tid, fake) + "/keep").status_code == 404
    assert client.delete(file(tid, fake)).status_code == 404
