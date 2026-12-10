"""The calls of the page that owns the screen, through the real app: the gate that
turns away what another website sends (`LocalOnly`'s ``Sec-Fetch-Site``), a message's
screen, the apps and their items, a change by hand, the questions waiting across
chats; and the picture tool that always asks.

The apps' providers are fakes (`test_snapshot.Shelf`), the model is scripted, the tools
are stubbed; no model server, no network, every test on a database of its own.
"""

import pytest
import test_api_app
from fake_model_server import final, reply, tool_call
from test_api_app import new_thread, read_thread, until, whole_turn
from test_snapshot import mail, reminders, rows

from assistant import apps, machine
from assistant.agent import snapshot
from assistant.app_view import Ref
from assistant.conversations import record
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
    shelves = {"reminders": reminders(), "mail": mail()}
    for name, shelf in shelves.items():
        monkeypatch.setitem(apps.PROVIDERS, name, shelf)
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


# ---------- the apps ----------


def test_the_apps_and_their_items_with_their_positions(client, shelves):
    listed = client.get("/v0/apps").json()["apps"]
    assert [app["app"] for app in listed] == ["reminders", "mail"]
    assert listed[0] == {
        "app": "reminders",
        "title": "Reminders",
        "kind": "reminder",
        "tabs": [{"id": "today", "label": "Today"}, {"id": "week", "label": "Week"}],
        "search": False,
        "actions": ["done", "undone"],
        "opens": False,
    }
    shelves["reminders"].texts["r3"] = "Buy milk"

    first = client.get("/v0/apps/reminders/items").json()
    assert first["what"] == {"tab": "today", "q": None, "label": "today"}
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
    assert act("r2", action="done", thread_id="nope").json() == {"error": "thread_id"}
    assert client.post("/v0/apps/notes/items/x/act", json={}).status_code == 404

    done = act("r2", action="done", thread_id=thread_id)
    assert done.json() == {
        "changed": [{"kind": "reminder", "id": "r2"}],
        "line": 'You marked "Pay rent" done.',
    }
    assert shelves["reminders"].acted == [("r2", "done")]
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
    [tool] = pictures.tools(jobs.Worker(engine, db_path=db))
    assert tool.asks is True
    assert tool.asks_once_tainted is False
    assert tool.card is not None
