"""The files a chat's messages carry (pictures), below the web app: what a file is by
its own bytes, where it is kept, what the record takes, what the model is sent or told,
and what the paths that read text only get. The web app's calls are tested in
tests/test_api_app.py ("pictures").

The model is scripted (tests/fake_model_server.py); every test has its own database.
"""

import base64
import json

import httpx
import pytest
from fake_model_server import reply

from assistant.agent import engine, security
from assistant.context import builder
from assistant.conversations import attachments as files
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.models import gateway

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 24
WEBP = b"RIFF\x1c\x00\x00\x00WEBPVP8 " + b"\x00" * 16
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
SEES = "qwen3.5:9b-q4_K_M"
SPARK = gateway.default_model()
CAPABILITIES = {
    SPARK: ["tools", "thinking", "completion"],
    SEES: ["completion", "vision", "tools", "thinking"],
}


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def thread(db):
    return conversations.create_thread(db_path=db)


def picture(thread, db, data=PNG):
    """A file kept for the chat, as its message's record holds it."""
    saved = files.save(thread, data, db_path=db)
    return {k: saved[k] for k in ("id", "kind", "media_type")}


# ---------- what a file is, and where it is kept ----------


@pytest.mark.parametrize(
    ("data", "media_type"),
    [
        (PNG, "image/png"),
        (JPEG, "image/jpeg"),
        (WEBP, "image/webp"),
        (SVG, None),
        (b"just words", None),
        (b"RIFF\x1c\x00\x00\x00WAVEfmt ", None),  # a sound, not a picture
        (b"", None),
    ],
)
def test_a_file_is_what_its_first_bytes_say(data, media_type):
    assert files.media_type(data) == media_type


def test_a_file_is_kept_under_a_random_id_and_read_back(thread, db):
    saved = files.save(thread, JPEG, db_path=db)
    assert saved == {
        "id": saved["id"],
        "kind": "image",
        "media_type": "image/jpeg",
        "bytes": len(JPEG),
    }
    assert files.is_id(saved["id"])
    path = db.parent / files.FOLDER / thread / saved["id"]
    assert path.read_bytes() == JPEG
    assert sorted(p.name for p in path.parent.iterdir()) == [saved["id"]]  # no temp
    assert files.read(thread, saved["id"], db_path=db) == (JPEG, "image/jpeg")
    assert files.encoded(thread, saved["id"], db_path=db) == (
        base64.b64encode(JPEG).decode()
    )


def test_what_is_not_a_picture_is_not_kept(thread, db):
    with pytest.raises(ValueError, match="not a file"):
        files.save(thread, SVG, db_path=db)
    assert not (db.parent / files.FOLDER).exists()


@pytest.mark.parametrize("thread_id", ["../up", "a/b", "", "x" * 65])
def test_a_thread_id_that_is_no_plain_token_is_never_a_path(db, thread_id):
    with pytest.raises(ValueError):
        files.save(thread_id, PNG, db_path=db)
    with pytest.raises(LookupError):
        files.read(thread_id, "0" * 32, db_path=db)
    files.remove(thread_id, db_path=db)  # nothing to remove
    assert not (db.parent / files.FOLDER).exists()


@pytest.mark.parametrize(
    "attachment_id", ["0" * 32, "../" + "0" * 29, "A" * 32, "0" * 31, "0" * 33, ""]
)
def test_an_unknown_file_is_not_found(thread, db, attachment_id):
    files.save(thread, PNG, db_path=db)
    with pytest.raises(LookupError):
        files.read(thread, attachment_id, db_path=db)


def test_described_names_only_files_of_that_chat(thread, db):
    mine = picture(thread, db)
    other = conversations.create_thread(db_path=db)
    theirs = picture(other, db)
    assert files.described(thread, [mine["id"]], db_path=db) == [mine]
    assert files.described(thread, [], db_path=db) == []
    assert files.described(thread, [theirs["id"]], db_path=db) is None
    assert files.described(thread, [mine["id"], "0" * 32], db_path=db) is None


def test_plain_text_marks_each_picture():
    one = {"id": "0" * 32, "kind": "image", "media_type": "image/png"}
    assert files.plain("look", [one]) == "look [picture]"
    assert files.plain("", [one, one]) == "[picture] [picture]"
    assert files.plain("look", []) == "look"


# ---------- what a model takes ----------


@pytest.mark.parametrize(
    ("capabilities", "takes"),
    [
        (["tools", "thinking", "completion"], []),
        (["completion", "vision", "tools", "thinking"], ["image"]),
        (["completion", "vision", "audio", "tools", "thinking"], ["image", "audio"]),
        (["audio", "completion", "vision"], ["image", "audio"]),  # in one order
    ],
)
def test_what_a_model_takes_comes_from_its_capabilities(
    model_server, capabilities, takes
):
    def route(request):
        if request.url.path == "/api/tags":
            listed = [{"name": "m", "size": 1, "capabilities": capabilities}]
            return httpx.Response(200, json={"models": listed})
        assert request.url.path == "/api/show"
        assert json.loads(request.content) == {"model": "m"}
        return httpx.Response(200, json={"capabilities": capabilities})

    gateway.use_transport(httpx.MockTransport(route))
    assert gateway.takes("m", purpose="takes") == takes
    [described] = gateway.describe_models(purpose="list_models")
    assert described["takes"] == takes


# ---------- the record ----------


def test_a_message_without_files_has_no_attachments_key(thread, db):
    turn = record.new_turn_id()
    entry = record.append_user(thread, turn, "hi", surface="web", db_path=db)
    assert entry.payload == {"text": "hi", "surface": "web"}
    reply_entry = record.append_assistant(
        thread, turn, "hello", stop_reason="stop", db_path=db
    )
    assert "attachments" not in reply_entry.payload


def test_both_sides_can_carry_files(thread, db):
    attached = [picture(thread, db)]
    turn = record.new_turn_id()
    said = record.append_user(
        thread, turn, "", surface="web", attachments=attached, db_path=db
    )
    answered = record.append_assistant(
        thread, turn, "", stop_reason="stop", attachments=attached, db_path=db
    )
    assert said.payload == {"text": "", "surface": "web", "attachments": attached}
    assert answered.payload["attachments"] == attached
    # what the memory writer and the naming call read: text, with a marker
    assert [m.content for m in record.messages(thread, db_path=db)] == [
        "[picture]",
        "[picture]",
    ]
    # the chat list's preview of a message with a picture and no text
    assert conversations.get_thread(thread, db_path=db).title == "[picture]"


def test_a_message_with_text_and_a_picture_is_named_by_its_text(thread, db):
    turn = record.new_turn_id()
    record.append_user(
        thread,
        turn,
        "my cat",
        surface="web",
        attachments=[picture(thread, db)],
        db_path=db,
    )
    assert conversations.get_thread(thread, db_path=db).title == "my cat"
    [said] = record.messages(thread, db_path=db)
    assert said.content == "my cat [picture]"


GOOD = {"id": "0" * 32, "kind": "image", "media_type": "image/png"}


@pytest.mark.parametrize(
    "attached",
    [
        "not a list",
        [{"id": "0" * 32, "kind": "image"}],
        [{**GOOD, "bytes": 3}],
        [{**GOOD, "id": "../etc"}],
        [{**GOOD, "kind": "document"}],
        [{**GOOD, "media_type": ""}],
        [GOOD, GOOD],  # one file twice
    ],
)
@pytest.mark.parametrize("kind", ["user", "assistant"])
def test_malformed_attachments_are_refused(thread, db, attached, kind):
    turn = record.new_turn_id()
    with pytest.raises(record.RecordError):
        if kind == "user":
            record.append_user(
                thread, turn, "hi", surface="web", attachments=attached, db_path=db
            )
        else:
            record.append_assistant(
                thread, turn, "hi", stop_reason="stop", attachments=attached, db_path=db
            )
    assert record.entries(thread, db_path=db) == []


def test_an_empty_list_of_attachments_is_left_out_not_stored():
    with pytest.raises(record.RecordError, match="left out"):
        record.validate_payload(
            "user", {"text": "hi", "surface": "web", "attachments": []}
        )


def test_every_kind_of_file_has_a_place_in_the_record(thread, db):
    turn = record.new_turn_id()
    attached = [
        {"id": "1" * 32, "kind": "audio", "media_type": "audio/wav"},
        {"id": "2" * 32, "kind": "video", "media_type": "video/mp4"},
    ]
    entry = record.append_user(
        thread, turn, "listen", surface="web", attachments=attached, db_path=db
    )
    assert entry.payload["attachments"] == attached
    assert record.messages(thread, db_path=db)[0].content == "listen"  # no picture


def test_deleting_a_chat_removes_its_files_and_keeping_it_keeps_them(thread, db):
    folder = db.parent / files.FOLDER / thread
    turn = record.new_turn_id()
    record.append_user(thread, turn, "hi", surface="web", db_path=db)
    files.save(thread, PNG, db_path=db)
    assert conversations.delete_chat(thread, discard=False, db_path=db) == "not_saved"
    assert folder.exists()
    assert conversations.delete_chat(thread, discard=True, db_path=db) == "deleted"
    assert not folder.exists()


def test_a_delete_stands_when_its_files_can_not_be_removed(
    thread, db, monkeypatch, caplog
):
    record.append_user(thread, record.new_turn_id(), "hi", surface="web", db_path=db)
    files.save(thread, PNG, db_path=db)
    folder = db.parent / files.FOLDER / thread
    real = files.remove

    def stuck(thread_id, *, db_path):
        raise PermissionError("in use")

    monkeypatch.setattr(files, "remove", stuck)
    assert conversations.delete_chat(thread, discard=True, db_path=db) == "leftovers"
    assert conversations.get_thread(thread, db_path=db) is None  # deleted all the same
    assert record.entries(thread, db_path=db) == []
    assert folder.exists()
    [failed] = [r for r in caplog.records if "could not be erased" in r.getMessage()]
    assert failed.levelname == "ERROR" and "the files" in failed.getMessage()

    monkeypatch.setattr(files, "remove", real)  # deleting it again erases what is left
    assert conversations.delete_chat(thread, discard=True, db_path=db) == "missing"
    assert not folder.exists()


# ---------- what the model is sent ----------

ROOMY = builder.Settings(window=200_000)


def entries_with(thread, db, text, attached):
    turn = record.new_turn_id()
    record.append_user(
        thread, turn, text, surface="web", attachments=attached, db_path=db
    )
    return record.entries(thread, db_path=db)


def test_a_model_that_sees_gets_the_pictures_in_order(thread, db):
    attached = [picture(thread, db, PNG), picture(thread, db, JPEG)]
    built = builder.build(
        entries_with(thread, db, "which is nicer?", attached),
        instructions="Be brief.",
        tools=None,
        settings=ROOMY,
        pictures=lambda found: f"<{found}>",
    )
    assert built.messages[-1] == {
        "role": "user",
        "content": "which is nicer?",
        "images": [f"<{a['id']}>" for a in attached],
    }


@pytest.mark.parametrize(
    ("text", "count", "content"),
    [
        ("what is this?", 1, f"what is this?\n{builder.CANNOT_SEE}"),
        ("", 1, builder.CANNOT_SEE),
        (
            "and these?",
            3,
            "and these?\n[The user attached 3 pictures here. You cannot see pictures.]",
        ),
    ],
)
def test_a_model_that_does_not_see_is_told_in_one_line(
    thread, db, text, count, content
):
    attached = [picture(thread, db) for _ in range(count)]
    built = builder.build(
        entries_with(thread, db, text, attached),
        instructions="Be brief.",
        tools=None,
        settings=ROOMY,
    )
    assert built.messages[-1] == {"role": "user", "content": content}


def test_a_spoken_message_with_a_picture_keeps_its_hint_last(thread, db):
    turn = record.new_turn_id()
    record.append_user(
        thread,
        turn,
        "what is it",
        surface="voice",
        attachments=[picture(thread, db)],
        db_path=db,
    )
    built = builder.build(
        record.entries(thread, db_path=db),
        instructions="Be brief.",
        tools=None,
        settings=ROOMY,
    )
    assert built.messages[-1]["content"] == (
        f"what is it\n{builder.CANNOT_SEE}\n\n{builder.SURFACE_HINTS['voice']}"
    )


def seen(thread, db, entries):
    """How the engine reads a chat's pictures for one request to a model that sees."""
    return engine._pictures(thread, db, entries, lambda: ["image"])


def test_a_picture_whose_file_is_gone_is_left_out_and_said(thread, db, caplog):
    kept, lost, also = (picture(thread, db, data) for data in (PNG, JPEG, WEBP))
    (db.parent / files.FOLDER / thread / lost["id"]).unlink()
    entries = entries_with(thread, db, "which is nicer?", [kept, lost, also])

    with caplog.at_level("WARNING", logger=engine.__name__):
        built = builder.build(
            entries,
            instructions="Be brief.",
            tools=None,
            settings=ROOMY,
            pictures=seen(thread, db, entries),
        )

    assert built.messages[-1] == {
        "role": "user",
        "content": f"which is nicer?\n{builder.PICTURE_GONE}",
        "images": [base64.b64encode(data).decode() for data in (PNG, WEBP)],
    }
    assert builder.PICTURE_GONE == (
        "[A picture the user attached here is no longer available.]"
    )
    assert len(caplog.records) == 1


def test_lost_files_across_a_chat_are_warned_of_once(thread, db, caplog):
    first, second = picture(thread, db), picture(thread, db)
    entries_with(thread, db, "this one?", [first])
    for each in (first, second):
        (db.parent / files.FOLDER / thread / each["id"]).unlink()
    entries = entries_with(thread, db, "", [second])

    with caplog.at_level("WARNING", logger=engine.__name__):
        built = builder.build(
            entries,
            instructions="Be brief.",
            tools=None,
            settings=ROOMY,
            pictures=seen(thread, db, entries),
        )

    said = [m for m in built.messages if m["role"] == "user"]
    assert said == [
        {"role": "user", "content": f"this one?\n{builder.PICTURE_GONE}"},
        {"role": "user", "content": builder.PICTURE_GONE},
    ]
    assert len(caplog.records) == 1


def test_a_file_that_can_not_be_read_is_not_there(thread, db):
    gone = picture(thread, db)
    path = db.parent / files.FOLDER / thread / gone["id"]
    path.unlink()
    path.mkdir()  # something is there, but it is no file
    with pytest.raises(LookupError):
        files.encoded(thread, gone["id"], db_path=db)


@pytest.fixture
def sight(model_server, monkeypatch):
    """The model server with `CAPABILITIES`; nobody is a contact."""
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset())

    def route(request):
        if request.url.path == "/api/show":
            model = json.loads(request.content)["model"]
            return httpx.Response(200, json={"capabilities": CAPABILITIES[model]})
        return model_server.handle(request)

    gateway.use_transport(httpx.MockTransport(route))
    return model_server


def turn(thread, db, text, attached=()):
    return list(
        engine.run_turn(
            thread,
            text,
            surface="web",
            attachments=attached,
            settings=engine.Settings(),
            db_path=db,
        )
    )


def test_a_read_ahead_sends_the_pictures_as_the_turn_does(sight, thread, db):
    gateway.set_primary_model(SEES)
    attached = [picture(thread, db)]
    sight.script(reply("A cat."), reply("ok"))
    turn(thread, db, "what is this?", attached)

    assert engine.read_ahead(thread, settings=engine.Settings(), db_path=db)

    answered, read = sight.chats
    assert read.purpose == "read_ahead"
    assert (
        read.json["messages"][: len(answered.json["messages"])]
        == (answered.json["messages"])
    )
    assert answered.json["messages"][-1]["images"] == [base64.b64encode(PNG).decode()]


def test_a_chat_whose_picture_file_is_gone_goes_on(sight, thread, db):
    gateway.set_primary_model(SEES)
    kept, lost = picture(thread, db, PNG), picture(thread, db, JPEG)
    sight.script(reply("A cat."), reply("Still a cat."))
    turn(thread, db, "what are these?", [kept, lost])
    (db.parent / files.FOLDER / thread / lost["id"]).unlink()

    events = turn(thread, db, "and now?")

    [done] = [e for e in events if e.kind == "done"]
    assert done.data.get("stopped") is None
    _, later = sight.chats
    [earlier] = [m for m in later.json["messages"] if m.get("images")]
    assert earlier == {
        "role": "user",
        "content": f"what are these?\n{builder.PICTURE_GONE}",
        "images": [base64.b64encode(PNG).decode()],
    }


def test_no_model_server_is_asked_what_a_model_takes_for_a_chat_without_pictures(
    sight, thread, db
):
    sight.script(reply("Hello."))
    turn(thread, db, "hi")
    assert engine.read_ahead(thread, settings=engine.Settings(), db_path=db)
    assert [r.path for r in sight.requests if r.path == "/api/show"] == []


def test_when_the_model_server_can_not_say_the_turn_is_a_model_error(
    model_server, thread, db, monkeypatch
):
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset())
    gateway.set_primary_model(SEES)

    def down(model, *, purpose):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(gateway, "takes", down)
    events = turn(thread, db, "what is this?", [picture(thread, db)])
    [done] = [e for e in events if e.kind == "done"]
    assert done.data["stopped"] == "model_error"
    assert model_server.chats == []
    said = [e for e in record.entries(thread, db_path=db) if e.kind == "user"]
    assert said[0].payload["attachments"]


def test_a_summary_reads_a_picture_as_a_marker(thread, db):
    attached = [picture(thread, db)]
    [entry] = [
        e for e in entries_with(thread, db, "my cat", attached) if e.kind == "user"
    ]
    assert engine._lines(entry) == ["User: my cat [picture]"]
    assert engine.history(thread, db_path=db) == [
        {"role": "user", "content": "my cat [picture]"}
    ]
