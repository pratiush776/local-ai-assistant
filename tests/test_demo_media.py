"""Offline sample media, profile guards and restart behavior."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import test_demo_launcher
from fastapi.testclient import TestClient

from assistant.api import app
from assistant.conversations import attachments, record, store
from assistant.machine import Machine, Pictures
from assistant.media import jobs
from assistant.today import decision_notes, mira
from assistant.tools import store as tools

demo = test_demo_launcher.script("demo_media")


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".splash-mira").touch()
    path = tmp_path / "data/assistant.db"
    path.parent.mkdir()
    monkeypatch.setattr(tools, "DB_PATH", path)
    monkeypatch.setattr(tools, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed(profile="demo-ren")
    decision_notes.seed(path, [], product=True)
    return path


def supported():
    return Machine(
        pictures=Pictures(
            Path(sys.executable), Path.cwd(), "test", "test", (), (), {}, {}
        )
    )


def test_regular_sample_chats_reopen_keep_real_links_and_do_not_reappear(profile):
    work = profile.parent.parent
    real = store.create_thread(title="Already here", db_path=profile)
    record.append_user(real, "old", "Earlier draft", surface="web", db_path=profile)
    before = store.get_thread(real, db_path=profile)
    demo.seed(work, supported())
    demo.seed(work, supported())
    assert json.loads((profile.parent / app.SETTINGS_FILE).read_text())["pictures_on"]
    assert store.get_thread(real, db_path=profile) == before
    assert not store.harvestable_thread_ids(db_path=profile)
    client = TestClient(
        app.create_app(db_path=profile), base_url="http://127.0.0.1:8000"
    )
    data = client.get("/v0/storage").raise_for_status().json()
    chats = [row for row in data["threads"] if row["files"]]
    assert [x["title"] for x in chats] == ["Paper boat", "Blue hour", "Alpine lake"]
    assert data["media_bytes"] == sum(
        f.stat().st_size for f in demo.ART.glob("*") if f.suffix in {".png", ".mp4"}
    )
    for entry, count, days in zip(chats, [4, 4, 3], [8, None, 22], strict=True):
        tid = entry["thread_id"]
        assert entry["extracted"] and entry["pinned"] == (days is None)
        if days:
            left = datetime.fromisoformat(entry["expires_at"]) - datetime.now(UTC)
            assert timedelta(days=days - 1) < left <= timedelta(days=days)
        files = entry["files"]
        assert [f["version"] for f in files] == [
            "Original",
            "Edit 1",
            "Edit 2",
            "Clip",
        ][:count]
        history = client.get("/v0/threads/" + tid).raise_for_status().json()["turns"]
        assert len(history) == count - 1
        for old, new, turn in zip(files[:-1], files[1:], history, strict=True):
            assert new["source_ids"] == [old["id"]]
            assert new["root_id"] == files[0]["id"]
            assert turn["user_attachments"][0]["id"] == old["id"]
            assert turn["reply_attachments"][0]["id"] == new["id"]
            job = jobs.get(turn["jobs"][0]["id"], db_path=profile)
            assert job.source_hashes == jobs.source_hashes(
                tid, [old["id"]], db_path=profile
            )
            raw, mime = attachments.read(tid, new["id"], db_path=profile)
            assert mime == new["media_type"] and len(raw) == new["bytes"]
        if days == 8:
            assert client.delete("/v0/threads/" + tid).status_code == 204
    demo.seed(work, supported())
    assert sorted(t.title for t in store.list_threads(db_path=profile)) == [
        "Alpine lake",
        "Already here",
        "Blue hour",
    ]


def test_no_engine_keeps_switch_off(profile):
    demo.seed(profile.parent.parent, Machine())
    assert not (profile.parent / app.SETTINGS_FILE).exists()


def test_saved_switches_are_respected(profile):
    target = profile.parent / app.SETTINGS_FILE
    target.write_text('{"voice_on":true,"pictures_on":false}')
    demo.seed(profile.parent.parent, supported())
    demo.seed(profile.parent.parent, supported())
    assert target.read_text() == '{"voice_on":true,"pictures_on":false}'


def test_no_seed_outside_marked_product(profile):
    root = profile.parent.parent
    marker = root / ".splash-mira"
    marker.unlink()
    with pytest.raises(ValueError):
        demo.seed(root, supported())
    marker.touch()
    with tools.connect() as con:
        con.execute("DELETE FROM product_knowledge")
    with pytest.raises(ValueError):
        demo.seed(root, supported())
    assert not store.list_threads(db_path=profile)
    assert not (profile.parent / app.SETTINGS_FILE).exists()


def test_incomplete_seed_rolls_back_and_retries(profile, monkeypatch):
    work = profile.parent.parent
    original = attachments.save

    def fail_video(tid, data, **kw):
        if attachments.media_type(data) == "video/mp4":
            raise OSError("Disk full")
        return original(tid, data, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(attachments, "save", fail_video)
        with pytest.raises(OSError):
            demo.seed(work, supported())
    assert not store.list_threads(db_path=profile)
    assert not list((profile.parent / attachments.FOLDER).glob("*"))
    demo.seed(work, supported())
    assert len(store.list_threads(db_path=profile)) == 3
