"""Private sessions through the complete web API with disposable profiles."""

import test_api_app as web
import test_picture_sequence as sequence
import test_pictures as pictures
from fake_model_server import final, reply, tool_call

from assistant.api import private_chat
from assistant.conversations import store
from assistant.models import gateway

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
    messages = ask(client, tid, h, marker, screen={"app": "today", "item": "secret"})
    assert web.glued(messages) == "A private response.", messages
    assert client.get(base, headers=h).json()["memory"] == "none"
    assert client.get(base).status_code == 404
    assert client.get(base, headers=second).status_code == 403
    assert client.get(f"/v0/threads/{other}", headers=h).status_code == 403
    assert client.get("/v0/threads").json()["threads"] == []
    assert client.get("/v0/waiting").json()["waiting"] == []
    assert client.post(base + "/save", headers=h).status_code == 403
    assert client.get("/v0/storage", headers=h).status_code == 403
    assert client.post("/v0/threads", headers=h).status_code == 403
    assert store.get_thread(tid, db_path=db) is None
    assert not names.chats
    assert not (db.parent / "traces").exists()
    assert not (db.parent / "calls").exists()
    ask(client, tid, h, "Repeat that", client_id="2")
    assert marker in str(model_server.chats[-1].json["messages"])
    assert not any(
        marker.encode() in p.read_bytes() for p in db.parent.rglob("*") if p.is_file()
    )
    assert client.delete("/v0/private", headers=h).status_code == 204
    assert client.get(base, headers=h).status_code == 410
    assert client.get(f"/v0/threads/{other}", headers=second).status_code == 200
    assert client.delete("/v0/private", headers=second).status_code == 204
    assert not list((db.parent / ".private").iterdir())


def test_knowledge_is_opt_in_and_scoped(client, model_server, ran):
    tid, h = begin(client)

    def menu():
        return {
            t["function"]["name"] for t in model_server.chats[-1].json.get("tools", [])
        }

    model_server.script(
        final(tool_calls=[tool_call("search_knowledge", {"query": "colours"})]),
        reply("No."),
        reply("Yes."),
        reply("Done."),
    )
    ask(client, tid, h, "Look for the colours of my boat")
    assert not ran.calls
    assert "search_knowledge" not in menu()
    assert (
        client.patch("/v0/private", json={"knowledge": True}, headers=h).status_code
        == 204
    )
    ask(client, tid, h, "Find my saved information about boats", client_id="2")
    assert "search_knowledge" in menu()
    assert menu().isdisjoint(
        {"update_person", "delete_person", "add_person", "delete_file", "screen"}
    )
    assert (
        client.patch("/v0/private", json={"knowledge": False}, headers=h).status_code
        == 204
    )
    ask(client, tid, h, "Tell me more about boats", client_id="3")
    assert "search_knowledge" not in menu()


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


def test_private_media_uses_own_queue(paired, db):
    tid, h = begin(paired)
    paired.headers.update(h)
    request = sequence.preview(paired, tid)
    messages = pictures.answered(paired, tid, request, "yes")
    first, second = [m["data"] for m in messages if m["event"] == "job"]
    image = pictures.ended(paired, first["id"])
    video = pictures.ended(paired, second["id"])
    assert image["state"] == video["state"] == "done"
    assert video["source_ids"] == [image["attachment"]["id"]]
    url = f"/v0/threads/{tid}/attachments/{image['attachment']['id']}"
    assert paired.get(url).content == pictures.PNG
    assert not (db.parent / "attachments" / tid).exists()
    assert paired.delete("/v0/private").status_code == 204
    del paired.headers[private_chat.HEADER]
    assert paired.get(url).status_code == 404
    assert paired.get("/v0/jobs/" + first["id"]).status_code == 404
    assert not list((db.parent / ".private").iterdir())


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


def test_close_while_media_runs_stops_worker(paired, db, monkeypatch, picture_engine):
    monkeypatch.setenv("FAKE_ENGINE_MODE", "hang")
    tid, h = begin(paired)
    paired.headers.update(h)
    request = sequence.preview(paired, tid)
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
    from assistant.tools import registry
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


def test_private_approved_search_and_declined_today_are_isolated(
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
    model_server.script(final(tool_calls=[tool_call("read_today", {})]), reply("Okay."))
    messages = ask(
        client, tid, h, "What's happening on my schedule today?", client_id="2"
    )
    [card] = [m["data"] for m in messages if m["event"] == "decision"]
    assert "Today" in card["warning"]
    assert client.delete("/v0/private", headers=h).status_code == 204
    assert len(ran.calls) == 1
