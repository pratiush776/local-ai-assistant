"""Private sessions through the complete web API with disposable profiles."""

import runpy
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import test_api_app as web
import test_picture_sequence as sequence
import test_pictures as pictures
from fake_model_server import final, reply, tool_call

from assistant.api import private_chat
from assistant.conversations import store
from assistant.media import jobs
from assistant.models import gateway
from assistant.tools import menu, registry

db, start, client, names, ran = web.db, web.start, web.client, web.names, web.ran
picture_engine, engine, ffmpeg, paired = (
    sequence.picture_engine,
    sequence.engine,
    sequence.ffmpeg,
    sequence.paired,
)


def begin(c):
    res = c.post("/v0/private")
    assert res.status_code == 201 and res.headers["cache-control"] == "no-store"
    body = res.json()
    return body["thread_id"], {private_chat.HEADER: body["token"]}


def ask(c, tid, h, text, client_id="1", **extra):
    res = c.post(
        f"/v0/threads/{tid}/messages",
        json=dict(text=text, client_id=client_id, **extra),
        headers=h,
    )
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    return list(web.parse(res))


def test_private_history_is_volatile(client, model_server, db, names, monkeypatch):
    monkeypatch.setattr(gateway, "CALL_LOG_DIR", db.parent / "calls")
    marker = "volatile-zephyr-3794"
    tid, h = begin(client)
    other, second = begin(client)
    base = f"/v0/threads/{tid}"
    model_server.script(reply("A private response."), reply("Ready."))
    messages = ask(
        client,
        tid,
        h,
        marker,
        voice_input=True,
        screen={"app": "today", "item": "secret"},
    )
    assert web.glued(messages) == "A private response.", messages
    view = client.get(base, headers=h).json()
    assert view["memory"] == "none"
    assert view["turns"][0]["voice_input"] is True
    assert client.get(base).status_code == 404
    assert client.get(base, headers=second).status_code == 403
    assert client.get(f"/v0/threads/{other}", headers=h).status_code == 403
    assert client.get("/v0/threads").json()["threads"] == []
    assert client.get("/v0/waiting").json()["waiting"] == []
    assert client.post(base + "/save", headers=h).status_code == 403
    assert client.get("/v0/storage", headers=h).status_code == 403
    assert client.get("/v0/preparation", headers=h).status_code == 403
    assert (
        client.put("/v0/preparation", headers=h, json={"enabled": True}).status_code
        == 403
    )
    assert client.post("/v0/preparation/run", headers=h).status_code == 403
    assert client.post("/v0/preparation/project", headers=h, json={}).status_code == 403
    assert client.post("/v0/threads", headers=h).status_code == 403
    assert store.get_thread(tid, db_path=db) is None
    assert not names.chats
    assert not (db.parent / "traces").exists()
    assert not (db.parent / "calls").exists()
    ask(client, tid, h, "Repeat that", client_id="2", voice_input=False)
    turns = client.get(base, headers=h).json()["turns"]
    assert [turn["voice_input"] for turn in turns] == [True, False]
    assert marker in str(model_server.chats[-1].json["messages"])
    assert not any(
        marker.encode() in p.read_bytes() for p in db.parent.rglob("*") if p.is_file()
    )
    assert client.delete("/v0/private", headers=h).status_code == 204
    assert client.get(base, headers=h).status_code == 410
    assert client.get(f"/v0/threads/{other}", headers=second).status_code == 200
    assert client.delete("/v0/private", headers=second).status_code == 204
    assert not list((db.parent / ".private").iterdir())


CLOSED = {
    "find": ({"what": "notes", "words": "boats"}, menu.PRIVATE_NOTES),
    "save_person": ({"person": "Maya Lin"}, menu.PRIVATE_PEOPLE),
    "open": ({"what": "calendar"}, menu.PRIVATE_SCREEN),
    "picture": ({"description": "A boat."}, menu.PRIVATE_PICTURES),
}


def test_the_menu_is_the_same_and_what_is_closed_says_so(client, model_server, ran):
    tid, h = begin(client)
    for n, (name, (arguments, said)) in enumerate(CLOSED.items()):
        model_server.script(
            final(tool_calls=[tool_call(name, arguments)]), reply("It is closed.")
        )
        messages = ask(client, tid, h, f"Try {n}", client_id=str(n))
        assert not [m for m in messages if m["event"] == "decision"]
        sent = model_server.chats[-1].json
        assert sent["messages"][-1]["content"] == said
        assert sent["tools"] == registry.menu()  # the thirteen, private or not
    assert not ran.calls


def test_knowledge_is_opt_in_and_scoped(client, model_server, ran):
    tid, h = begin(client)
    look = final(tool_calls=[tool_call("find", {"what": "notes", "words": "boats"})])

    def asked(text, client_id):
        model_server.script(look, reply("Okay."))
        ask(client, tid, h, text, client_id=client_id)
        return model_server.chats[-1].json["messages"][-1]["content"]

    def share(on):
        answer = client.patch("/v0/private", json={"knowledge": on}, headers=h)
        assert answer.status_code == 204

    assert asked("Look for my boats", "1") == menu.PRIVATE_NOTES
    assert not ran.calls
    share(True)
    assert menu.PRIVATE_NOTES not in asked("Find my saved information", "2")
    assert ran.calls == [("search_knowledge", {"query": "boats"})]
    # looking is all that opens: nobody is saved, and no app is shown
    names = {"update_person", "delete_person", "add_person", "screen"}
    model_server.script(
        final(tool_calls=[tool_call("save_person", {"person": "Maya Lin"})]),
        reply("No."),
    )
    ask(client, tid, h, "Save Maya", client_id="3")
    assert model_server.chats[-1].json["messages"][-1]["content"] == menu.PRIVATE_PEOPLE
    assert names.isdisjoint(name for name, _ in ran.calls)
    share(False)
    assert asked("Tell me more about boats", "4") == menu.PRIVATE_NOTES
    assert len(ran.calls) == 1


def test_private_search_requires_review(client, model_server, ran):
    tid, h = begin(client)
    model_server.script(
        final(tool_calls=[tool_call("web_search", {"query": "boats in art"})]),
        reply("Fine."),
    )
    messages = ask(client, tid, h, "Search the web for boats in art")
    assert not ran.calls
    [card] = [m["data"] for m in messages if m["event"] == "decision"]
    assert "provider" in card["warning"] and "boats in art" in str(card["rows"])
    res = client.post(
        f"/v0/threads/{tid}/decisions/{card['request_id']}",
        json={"answer": "no"},
        headers=h,
    )
    assert res.status_code == 200 and not ran.calls


def test_private_sequences_read_but_cannot_set_generation_quality(paired, model_server):
    quick = {"picture_quality": "quick"}
    assert paired.put("/v0/settings", json=quick).status_code == 200
    tid, h = begin(paired)
    assert paired.get("/v0/settings", headers=h).json()["picture_quality"] == "quick"
    assert (
        paired.put(
            "/v0/settings", json={"picture_quality": "normal"}, headers=h
        ).status_code
        == 403
    )
    for n, (text, expected) in enumerate(
        [
            (sequence.REQUEST, "Quick"),
            ("Generate a normal quality picture of a boat, then animate it.", "Normal"),
        ]
    ):
        asked = {"description": "A boat", "motion": "Ripples"}
        model_server.script(
            final(tool_calls=[tool_call(sequence.pictures.SEQUENCE, asked)])
        )
        card = ask(paired, tid, h, text, client_id=str(n))[-2]["data"]
        rows = {row["label"]: row["value"] for row in card["rows"]}
        assert rows["Quality"] == expected
    assert paired.delete("/v0/private", headers=h).status_code == 204


def test_private_media_uses_own_queue(paired, db, monkeypatch, model_server):
    commands = []
    launch = jobs.subprocess.Popen

    def capture(argv, **kwargs):
        env = kwargs.get("env") or {}
        if "--prompt-file" in argv or "-filter_complex" in argv or "-vf" in argv:
            command = tuple(map(str, argv))
            scratch = Path(command[-1]).parent
            prompt = None
            if "--prompt-file" in command:
                path = Path(command[command.index("--prompt-file") + 1])
                assert path.parent == scratch
                prompt = path.read_text(encoding="utf-8")
            commands.append((command, prompt, scratch))
            assert scratch.is_relative_to(db.parent / ".private")
            assert all(env[k] == str(scratch) for k in ("TMPDIR", "TMP", "TEMP"))
            assert "FFREPORT" not in env
        return launch(argv, **kwargs)

    monkeypatch.setattr(jobs.subprocess, "Popen", capture)
    monkeypatch.setenv("FFREPORT", "file=unwanted.log")
    tid, h = begin(paired)
    paired.headers.update(h)
    request = sequence.preview(paired, tid, model_server)
    messages = pictures.answered(paired, tid, request, "yes")
    first, second = [m["data"] for m in messages if m["event"] == "job"]
    image = pictures.ended(paired, first["id"])
    video = pictures.ended(paired, second["id"])
    assert image["state"] == video["state"] == "done"
    assert video["source_ids"] == [image["attachment"]["id"]]
    # The two-piece video makes a second process, cuts a tail and joins the pieces.
    assert len(commands) == 5
    assert [p for _, p, _ in commands if p] == [
        image["description"],
        video["description"],
        video["description"],
    ]
    assert "--no-exif" in commands[0][0]
    for args, _, _ in commands:
        assert not any(
            image["description"] in a or video["description"] in a for a in args
        )
    url = f"/v0/threads/{tid}/attachments/{image['attachment']['id']}"
    assert paired.get(url).content == pictures.PNG
    assert not (db.parent / "attachments" / tid).exists()
    assert paired.delete("/v0/private").status_code == 204
    del paired.headers[private_chat.HEADER]
    assert paired.get(url).status_code == 404
    assert paired.get("/v0/jobs/" + first["id"]).status_code == 404
    assert not list((db.parent / ".private").iterdir())
    assert all(not scratch.exists() for _, _, scratch in commands)


def test_private_video_launcher_reads_file_inside_process(tmp_path, monkeypatch):
    """Run the actual launcher with lightweight stand-ins for the MLX imports."""

    class Encoder:
        load = None

    args = []
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("--motion starts gently\nthen slows 🌅", encoding="utf-8")
    for name, value in {
        "mlx": SimpleNamespace(core=None),
        "mlx.core": SimpleNamespace(),
        "ltx_core_mlx.utils.memory": SimpleNamespace(aggressive_cleanup=None),
        "ltx_pipelines_mlx.utils": SimpleNamespace(
            blocks=SimpleNamespace(PromptEncoder=Encoder)
        ),
        "ltx_pipelines_mlx.cli": SimpleNamespace(main=lambda: args.extend(sys.argv)),
    }.items():
        monkeypatch.setitem(sys.modules, name, value)
    monkeypatch.setattr(
        sys, "argv", [str(jobs.VIDEO_CODE), "generate", "--prompt-file", str(prompt)]
    )
    runpy.run_path(str(jobs.VIDEO_CODE))
    assert args == ["ltx-2-mlx", "generate", "--prompt=" + prompt.read_text()]


def test_private_render_stays_redacted_while_stopping(
    paired, monkeypatch, engine, model_server
):
    monkeypatch.setenv("FAKE_VIDEO_MODE", "hang")
    tid, headers = begin(paired)
    session = paired.app.state.private_sessions.items[headers[private_chat.HEADER]]
    paired.headers.update(headers)
    request = sequence.preview(paired, tid, model_server)
    pictures.answered(paired, tid, request, "yes")
    web.until(lambda: engine.log.stat().st_size > 0, "private video")
    assert paired.get("/v0/status").json()["away"]["thread_id"] == tid
    del paired.headers[private_chat.HEADER]
    expected = {"thread_id": "private", "job_id": "private", "kind": "video"}
    assert paired.get("/v0/status").json()["away"] == expected
    stopping, release = threading.Event(), threading.Event()
    stop = session.worker.stop

    def paused_stop():
        stopping.set()
        release.wait(5)
        stop()

    monkeypatch.setattr(session.worker, "stop", paused_stop)
    with ThreadPoolExecutor() as pool:
        closing = pool.submit(paired.delete, "/v0/private", headers=headers)
        try:
            assert stopping.wait(5)
            assert paired.get("/v0/threads/" + tid, headers=headers).status_code == 410
            assert paired.get("/v0/status").json()["away"] == expected
        finally:
            release.set()
        assert closing.result().status_code == 204
    assert paired.get("/v0/status").json()["away"] is None


def test_timeout_upload_and_crash_cleanup(db, start, model_server, names):
    orphan = db.parent / ".private" / ("99999999-" + "a" * 32)
    orphan.mkdir(parents=True)
    (orphan / "temp.wav").write_bytes(b"sample")
    with web.serving(db) as c:
        assert not orphan.exists()
        tid, h = begin(c)
        res = c.post(
            f"/v0/threads/{tid}/attachments",
            content=pictures.PNG,
            headers={**h, "content-type": "image/png"},
        )
        assert res.status_code == 201
        sessions = c.app.state.private_sessions
        session = sessions.items[h[private_chat.HEADER]]
        assert not session.path.exists()
        assert list(session.privacy.folder.rglob(res.json()["id"]))
        session.touched -= private_chat.IDLE_SECONDS + 10
        sessions.expire()
        assert not session.privacy.folder.exists()
        assert c.get(f"/v0/threads/{tid}", headers=h).status_code == 410
        begin(c)
    assert not list((db.parent / ".private").iterdir())


def test_private_reminder_only_runs_on_explicit_approval(client, model_server, ran):
    tid, h = begin(client)
    model_server.script(
        final(tool_calls=[tool_call("add_reminder", web.REMINDER)]), reply("Done.")
    )
    messages = ask(client, tid, h, "remind me to buy milk")
    assert not ran.calls
    [card] = [m["data"] for m in messages if m["event"] == "decision"]
    assert "remain" in card["warning"]
    url = f"/v0/threads/{tid}/decisions/{card['request_id']}"
    assert client.post(url, json={"answer": "yes"}).status_code == 404
    assert not ran.calls
    assert client.post(url, json={"answer": "yes"}, headers=h).status_code == 200
    assert ran.calls == [("add_reminder", web.REMINDER)]
    assert client.delete("/v0/private", headers=h).status_code == 204
    assert client.get("/v0/threads").json()["threads"] == []


def test_private_does_not_change_regular_chat(client, model_server, db):
    tid, h = begin(client)
    model_server.script(reply("private response"), reply("ordinary response"))
    ask(client, tid, h, "private marker")
    ordinary = web.new_thread(client)
    web.whole_turn(client, ordinary, "ordinary marker")
    assert "private marker" not in str(model_server.chats[-1].json)
    assert "ordinary marker" in str(client.get("/v0/threads/" + ordinary).json())
    assert [t["thread_id"] for t in client.get("/v0/threads").json()["threads"]] == [
        ordinary
    ]
    assert not any(
        b"private marker" in p.read_bytes() for p in db.parent.rglob("*") if p.is_file()
    )
    assert client.delete("/v0/private", headers=h).status_code == 204
    assert client.get("/v0/threads/" + ordinary).status_code == 200


def test_close_while_media_runs_stops_worker(
    paired, db, monkeypatch, picture_engine, model_server
):
    monkeypatch.setenv("FAKE_ENGINE_MODE", "hang")
    tid, h = begin(paired)
    paired.headers.update(h)
    request = sequence.preview(paired, tid, model_server)
    pictures.answered(paired, tid, request, "yes")
    web.until(lambda: pictures.runs_of(picture_engine), "the render")
    assert paired.delete("/v0/private").status_code == 204
    [run] = pictures.runs_of(picture_engine)
    web.until(lambda: not pictures.alive(run["pid"]), "cancelled worker")
    assert not list((db.parent / ".private").iterdir())


def test_protected_calls_do_not_echo_failures_or_retain_thread_ids(
    client, model_server, caplog
):
    from assistant import volatile
    from assistant.agent import between_turns, engine
    from assistant.knowledge.evidence import Evidence
    from assistant.tools import web as web_tools

    tid, h = begin(client)
    model_server.script(reply("Hello."))
    ask(client, tid, h, "a temporary question")
    session = client.app.state.private_sessions.items[h[private_chat.HEADER]]
    token = volatile.current.set(session.privacy)
    try:
        registry.log.error("synthetic failure marker")
        web_tools._failures()[tid] = ("turn", 1)
        assert "synthetic failure marker" not in caplog.text
        assert tid not in web_tools._failed_fetches
        assert tid not in between_turns._thread_locks
        ev = Evidence(
            id="mail:11", text="example", address="unknown@example.com", score=1
        )
        assert engine._piece(ev, 1, session.path)["ref"] is None
    finally:
        volatile.current.reset(token)
    assert client.delete("/v0/private", headers=h).status_code == 204
    assert not session.privacy.failed_fetches
    assert not session.live.get(tid)


def test_a_no_to_a_search_is_no_change_left_and_the_model_answers_without_it(
    client, model_server, ran
):
    tid, h = begin(client)
    model_server.script(
        final(tool_calls=[tool_call("web_search", {"query": "art books"})]),
        reply("I know of two from memory."),
    )
    messages = ask(client, tid, h, "Search the web for art books")
    [card] = [m["data"] for m in messages if m["event"] == "decision"]
    url = f"/v0/threads/{tid}/decisions/{card['request_id']}"
    answered = client.post(url, json={"answer": "no"}, headers=h)
    said = [m["data"]["text"] for m in web.parse(answered) if m["event"] == "delta"]
    assert "".join(said) == "I know of two from memory."
    assert not ran.calls
    assert client.delete("/v0/private", headers=h).status_code == 204


def test_a_private_search_asks_and_the_day_is_read_without_a_question(
    client, model_server, ran
):
    tid, h = begin(client)
    model_server.script(
        final(tool_calls=[tool_call("web_search", {"query": "art books"})]),
        reply("Done."),
    )
    messages = ask(client, tid, h, "Search the web for art books")
    assert not ran.calls
    [card] = [m["data"] for m in messages if m["event"] == "decision"]
    url = f"/v0/threads/{tid}/decisions/{card['request_id']}"
    assert client.post(url, json={"answer": "yes"}, headers=h).status_code == 200
    assert ran.calls == [("web_search", {"query": "art books"})]
    model_server.script(final(tool_calls=[tool_call("day", {})]), reply("Okay."))
    messages = ask(
        client, tid, h, "What's happening on my schedule today?", client_id="2"
    )
    assert not [m for m in messages if m["event"] == "decision"]
    assert ran.calls[1:] == [("day", {})]
    assert client.delete("/v0/private", headers=h).status_code == 204
