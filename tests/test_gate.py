"""The calls of the page that owns the screen, through the real app: the gate that
turns away what another website sends (`LocalOnly`'s ``Sec-Fetch-Site``), a message's
screen, the apps and their items, a change by hand, the questions waiting across
chats; and the picture tool that always asks.

The apps' providers are fakes (`test_snapshot.Shelf`), the model is scripted, the tools
are stubbed; no model server, no network, every test on a database of its own.
"""

import logging
import sqlite3

import pytest
import test_api_app
from fake_model_server import final, reply, tool_call
from test_api_app import new_thread, read_thread, until, whole_turn
from test_snapshot import mail, reminders, rows

from assistant import apps, machine
from assistant.agent import engine, snapshot
from assistant.app_view import Ref
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.media import jobs
from assistant.tools import pictures, registry
from assistant.tools.tool import Card, Row, Tool

SOURCE = "test-gate"

# the app served as `test_api_app` serves it: its own database, the start-up's
# read-ahead recorded, the tools stubbed, the chats' names scripted apart
db = test_api_app.db
start = test_api_app.start
ran = test_api_app.ran
names = test_api_app.names
client = test_api_app.client


@pytest.fixture
def shelves(monkeypatch):
    """The apps' providers: Reminders and Mail, fakes, and no other app."""
    shelves = {"reminders": reminders(), "mail": mail()}
    monkeypatch.setattr(apps, "PROVIDERS", dict(shelves))
    return shelves


# ---------- the gate ----------


def test_the_gate_takes_this_page_and_the_person_and_refuses_other_sites(client):
    def status(site):
        headers = {} if site is None else {"Sec-Fetch-Site": site}
        return client.get("/v0/status", headers=headers)

    for site in ("cross-site", "same-site"):
        refused = status(site)
        assert (refused.status_code, refused.json()) == (403, {"error": "forbidden"})
    for site in ("same-origin", "none", None):
        assert status(site).status_code == 200


# ---------- a message's screen ----------


def test_a_message_screen_is_kept_and_one_it_can_not_read_is_a_422(
    client, db, shelves, model_server
):
    thread_id = new_thread(client)

    def sent(on_screen):
        return client.post(
            f"/v0/threads/{thread_id}/messages",
            json={"text": "hi", "client_id": "c1", "screen": on_screen},
        )

    many = rows("reminder", *(f"r{n}" for n in range(21)))
    for bad in (
        {"app": "reminders", "what": {"tab": "today"}, "rows": many},
        {"app": "reminders", "what": {"tab": "today"}, "rows": rows("mail", "m1")},
        {"app": "notes", "what": {"tab": None}, "rows": []},
    ):
        refused = sent(bad)
        assert (refused.status_code, refused.json()) == (422, {"error": "screen"})
    assert record.entries(thread_id, db_path=db) == []  # nothing started

    model_server.script(reply("Two."))
    good = {
        "app": "reminders",
        "what": {"tab": "today"},
        "rows": rows("reminder", "r1"),
    }
    with client.stream(
        "POST",
        f"/v0/threads/{thread_id}/messages",
        json={"text": "how many?", "client_id": "c2", "screen": good},
    ) as response:
        assert response.status_code == 200
        response.read()
    kept = record.latest_note(thread_id, snapshot.NOTE, db_path=db)
    assert kept.payload["data"]["rows"] == rows("reminder", "r1")
    assert "view" not in read_thread(client, thread_id)


def test_a_null_screen_is_nothing_open_and_no_screen_at_all_keeps_the_last_list(
    client, db, shelves, model_server
):
    thread_id = new_thread(client)
    model_server.script(reply("Two."), reply("Sure."), reply("Sure."))
    on_screen = {
        "app": "reminders",
        "what": {"tab": "today"},
        "rows": rows("reminder", "r1"),
    }

    def sent(client_id, **screen):
        with client.stream(
            "POST",
            f"/v0/threads/{thread_id}/messages",
            json={"text": "and?", "client_id": client_id, **screen},
        ) as response:
            assert response.status_code == 200
            response.read()
        return [
            e.payload["data"]
            for e in record.entries(thread_id, db_path=db)
            if e.kind == "note" and e.payload["what"] == snapshot.NOTE
        ]

    assert len(sent("c1", screen=on_screen)) == 1
    assert len(sent("c2", screen=None)) == 1  # a page with nothing open: none kept
    kept = sent("c3")  # a surface with no screen: the chat's last list is its screen
    assert len(kept) == 2
    assert kept[-1]["source"] == "screen"
    assert kept[-1]["rows"] == kept[0]["rows"]
    assert kept[-1]["id"] != kept[0]["id"]


# ---------- the copy of the mail ----------


def test_the_copy_of_the_mail_is_synced_at_start_on_a_timer_and_never_while_away(
    client, behind, monkeypatch
):
    from assistant import mail_copy
    from assistant.api import app as api
    from assistant.media.keeper import Keeper

    synced: list[str] = []
    monkeypatch.setattr(mail_copy, "sync", lambda: synced.append("sync"))

    behind.run()  # what the start-up left behind, never waited on

    assert synced == ["sync"]
    job = client.app.state.sweeps.get_job("mail-sync")
    assert job.trigger.interval.total_seconds() == api.MAIL_SYNC_MINUTES * 60
    keeper = Keeper(running=lambda: False, warm=lambda: None)
    monkeypatch.setattr(keeper, "away", lambda: {"job": "a video"})
    api._sync_mail(keeper)
    assert synced == ["sync"]


# ---------- the apps ----------


def test_the_apps_and_their_items_with_their_positions(client, shelves):
    listed = client.get("/v0/apps").json()["apps"]
    assert [app["app"] for app in listed] == ["reminders", "mail"]
    assert listed[0] == {
        "app": "reminders",
        "title": "Reminders",
        "kind": "reminder",
        "kinds": ["reminder"],
        "search": False,
        "open": False,
        "actions": ["done", "undone"],
        "tabs": [{"id": "today", "label": "Today"}, {"id": "week", "label": "Week"}],
    }
    shelves["reminders"].texts["r3"] = "Buy milk"

    first = client.get("/v0/apps/reminders/items").json()
    assert set(first) == {"rows", "next", "what"}
    assert first["what"] == "today"
    assert first["rows"][0] == {
        "ref": {"kind": "reminder", "id": "r1"},
        "pos": 1,
        "text": "Call the bank",
    }
    assert [(r["ref"]["id"], r["pos"]) for r in first["rows"]] == [("r1", 1), ("r2", 2)]
    then = client.get(
        "/v0/apps/reminders/items", params={"tab": "today", "cursor": first["next"]}
    ).json()
    assert [(r["ref"]["id"], r["pos"]) for r in then["rows"]] == [("r3", 3)]
    assert then["next"] is None

    assert client.get("/v0/apps/notes/items").status_code == 404
    assert client.get("/v0/apps/reminders/items", params={"tab": "x"}).json() == {
        "error": "tab"
    }
    assert client.get("/v0/apps/reminders/items", params={"q": "milk"}).json() == {
        "error": "query"
    }
    opened = client.get("/v0/apps/mail/items/m1")
    assert opened.json() == {"ref": {"kind": "mail", "id": "m1"}, "body": "shown"}
    assert client.get("/v0/apps/mail/items/m9").status_code == 404
    assert client.get("/v0/apps/reminders/items/r1").status_code == 404  # opens none


# ---------- a change by hand, and the questions waiting ----------


@pytest.fixture
def deleting():
    """A tool that asks before it deletes the reminder r1 (its card's ``refs``)."""

    def card(args):
        return Card(
            "reminder",
            "Delete this reminder?",
            "Delete",
            (Row("Reminder", "Call the bank"),),
            None,
            "Deleted.",
            "Not deleted.",
            "Not deleted.",
            refs=(Ref("reminder", "r1"),),
        )

    registry.install(
        SOURCE,
        [
            Tool(
                "delete_it",
                "Delete a reminder.",
                {"type": "object", "properties": {}, "required": []},
                lambda: "deleted",
                card=card,
                source=SOURCE,
            )
        ],
    )
    yield
    registry.remove(SOURCE)


def test_a_change_by_hand_is_refused_while_a_question_waits_on_its_item(
    client, db, shelves, model_server, deleting
):
    thread_id = new_thread(client)
    model_server.script(final(tool_calls=[tool_call("delete_it", {})]))
    messages = whole_turn(client, thread_id, "delete the bank one")
    assert messages[-1]["data"] == {"stopped": "needs_decision"}

    waiting = client.get("/v0/waiting").json()["waiting"]
    [asked] = waiting
    assert asked["thread_id"] == thread_id
    assert asked["title"] == "Delete this reminder?"
    assert asked["thread_title"] == read_thread(client, thread_id)["title"]
    assert asked["refs"] == [{"kind": "reminder", "id": "r1"}]

    def act(item, **body):
        return client.post(f"/v0/apps/reminders/items/{item}/act", json=body)

    held = act("r1", action="done", thread_id=thread_id)
    assert (held.status_code, held.json()) == (409, {"error": "waiting"})
    assert act("r2", action="explode").json() == {"error": "action"}
    assert act("r2", action="done", thread_id=7).json() == {"error": "thread_id"}
    assert client.post("/v0/apps/notes/items/x/act", json={}).status_code == 404
    # a chat that is not there gets no line; the change is made all the same
    elsewhere = act("r2", action="undone", thread_id="nope")
    assert (elsewhere.status_code, elsewhere.json()) == (
        200,
        {"changed": [{"kind": "reminder", "id": "r2"}], "line": None},
    )

    done = act("r2", action="done", thread_id=thread_id)
    assert done.json() == {
        "changed": [{"kind": "reminder", "id": "r2"}],
        "line": 'You marked "Pay rent" done.',
    }
    assert shelves["reminders"].acted == [("r2", "undone"), ("r2", "done")]
    parts = read_thread(client, thread_id)["turns"][-1]["parts"]
    assert parts[-1]["type"] == "hand"
    # the quiet line leaves the question waiting, and it can still be answered
    assert client.get("/v0/waiting").json()["waiting"] == waiting
    with client.stream(
        "POST",
        f"/v0/threads/{thread_id}/decisions/{asked['request_id']}",
        json={"answer": "no"},
    ) as answered:
        assert answered.status_code == 200
        answered.read()
    until(lambda: not read_thread(client, thread_id)["running"], "the answer's turn")
    assert client.get("/v0/waiting").json()["waiting"] == []


def test_a_question_kept_before_cards_named_items_names_none(
    client, db, shelves, model_server, deleting
):
    thread_id = new_thread(client)
    model_server.script(final(tool_calls=[tool_call("delete_it", {})]))
    whole_turn(client, thread_id, "delete the bank one")
    with sqlite3.connect(db) as conn:  # as an older version kept it: no refs
        conn.execute("DROP TRIGGER thread_entries_append_only")  # made again at open
        conn.execute(
            "UPDATE thread_entries SET payload = "
            "json_remove(payload, '$.data.decision.refs') "
            "WHERE json_extract(payload, '$.what') = 'approval_requested'"
        )

    waiting = client.get("/v0/waiting")

    assert waiting.status_code == 200
    [asked] = waiting.json()["waiting"]
    assert asked["refs"] == []
    # the card the page draws again names none either: the contract's field is there
    pending = engine.pending_approval(thread_id, db_path=db)
    assert pending["decision"]["refs"] == []


def test_the_app_starts_when_the_one_time_clean_up_fails(
    db, start, model_server, names, ran, monkeypatch, caplog
):
    def broken(*, db_path):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(conversations, "drop_screen_state", broken)
    with caplog.at_level(logging.ERROR, logger="assistant.api.app"):
        with test_api_app.serving(db) as started:
            assert started.get("/v0/status").status_code == 200

    assert any("was not dropped" in r.getMessage() for r in caplog.records)


def test_an_item_id_written_another_way_than_its_stores_is_not_found(
    client, db, shelves, model_server, deleting
):
    shelf = shelves["reminders"]

    def loose(ids, what=None, *, fetch=True):  # reads "r01" as r1, as SQLite "042"
        named = {i: "r" + i[1:].lstrip("0") for i in ids}
        return {i: shelf._item(n) for i, n in named.items() if n in shelf.texts}

    shelf.get = loose
    thread_id = new_thread(client)
    model_server.script(final(tool_calls=[tool_call("delete_it", {})]))
    whole_turn(client, thread_id, "delete the bank one")  # a question waits on r1

    other = client.post(
        "/v0/apps/reminders/items/r01/act",
        json={"action": "done", "thread_id": thread_id},
    )

    assert (other.status_code, other.json()) == (404, {"error": "not_found"})
    assert shelf.acted == []  # r1 is not changed while its question waits


# ---------- a picture always asks ----------


def test_a_picture_always_asks_first(db, monkeypatch):
    monkeypatch.setattr(pictures, "_qualities", pictures._qualities)
    engine = machine.Pictures(
        command=db.parent / "draw",
        model=db.parent / "model",
        base_model="qwen-image-2.1",
        schedule="plain_shift.PlainShift",
        addon_flags=(),
        flags=(),
        qualities={
            "quick": machine.Quality(steps=4, addon="four.safetensors"),
            "normal": machine.Quality(steps=8, addon="eight.safetensors"),
        },
        sizes={"small": 512, "medium": 768, "large": 1024},
    )
    tools = pictures.tools(jobs.Worker(engine, db_path=db))
    assert {tool.name for tool in tools} == {"make_picture", "edit_picture"}
    for tool in tools:
        assert tool.asks is True
        assert tool.card is not None
