"""Synthetic Knowledge records. No real files, accounts or inference."""

import sqlite3

import pytest
import test_knowledge_view as view

from assistant.agent import engine, snapshot
from assistant.app_view import Ref, What
from assistant.memory import store
from assistant.tools import memory_actions as actions
from assistant.tools import registry

db = view.db
embedded = view.embedded
knowledge = view.knowledge
start = view.start
PERSONAL = engine.Settings(personal=True)


@pytest.fixture
def installed(db, knowledge, start):
    registry.install(actions.SOURCE, [actions.tool(db)])
    try:
        yield
    finally:
        registry.remove(actions.SOURCE)


def shown(mid=None):
    ref = Ref("memory", f"memory-{mid}") if mid else None
    return snapshot.Snapshot(
        snapshot.new_id(),
        "screen",
        None,
        "knowledge",
        What("memories", None, "memories"),
        (),
        ref,
    )


def send(db, text, screen=None, **options):
    return list(
        engine.run_turn(
            "t",
            text,
            surface="web",
            settings=PERSONAL,
            db_path=db,
            screen=screen,
            **options,
        )
    )


def answer(events):
    return "".join(e.text for e in events if e.kind == "delta")


@pytest.mark.parametrize("mode", ["yes", "no", "changed"])
def test_erase_needs_selection_approval_and_the_same_row(db, installed, mode):
    mid = view.memory(db, "The user likes tea", source="owner:one")
    other = view.memory(db, "The user hikes")
    args = {"memory_id": f"memory-{mid}"}
    assert registry.get("delete_file") is None
    assert actions.NAME not in [s["function"]["name"] for s in engine._model_menu(None)]
    assert registry.run(actions.NAME, args).failed
    pause = send(db, "Could you please delete it?", shown(mid))[-1]
    assert (pause.kind, pause.text) == ("approval_request", actions.NAME)
    assert "likes tea" not in str(pause.data)
    assert "target_version" not in str(pause.data)
    if mode == "changed":
        with sqlite3.connect(db) as conn:
            conn.execute(
                "UPDATE memories SET essence = 'I like coffee' WHERE id=?", (mid,)
            )
    events = list(
        engine.resolve_approval(
            "t", pause.data["request_id"], mode != "no", settings=PERSONAL, db_path=db
        )
    )
    expected = {"yes": actions.REMOVED, "no": actions.KEPT, "changed": actions.CHANGED}[
        mode
    ]
    assert answer(events) == expected
    assert {r.id for r in store.list_memories(path=db)} == (
        {other} if mode == "yes" else {mid, other}
    )
    assert any(e.kind == "changed" for e in events) == (mode == "yes")
    if mode == "yes":
        assert "after you approved" in answer(send(db, "Who removed the memory?"))


def test_lists_and_manual_change_are_truthful_after_reopening(db, installed, knowledge):
    mid = view.memory(db, "The user likes tea", source="owner:one")
    assert "From your introduction" in str(knowledge.open(f"memory-{mid}"))
    assert "any Spaces" in answer(send(db, "Show me my Spaces."))
    assert "one saved memory" in answer(send(db, "What about memories?"))
    assert actions.SELECT == answer(send(db, "Please delete it", shown()))
    assert store.erase_memory(mid, path=db)
    snapshot.hand_line(
        "t", "knowledge", "erase", [Ref("memory", f"memory-{mid}")], db_path=db
    )
    assert "You removed" in answer(send(db, "Who deleted that memory?"))


@pytest.mark.parametrize(
    "name,args",
    [
        ("delete_draft", {"draft_id": 1}),
        ("delete_reminder", {"reminder_id": 1}),
        ("delete_person", {"person_id": 1}),
    ],
)
def test_wrong_type_cannot_ask_even_from_an_explicit_step(
    db, installed, name, args, monkeypatch
):
    # Even when a target of the WRONG type really does pass its own existence check.
    monkeypatch.setattr(registry, "check", lambda name, args: None)
    mid = view.memory(db, "The user likes tea")
    events = send(
        db, "Delete that.", shown(mid), requests=[{"name": name, "arguments": args}]
    )
    assert not any(e.kind == "approval_request" for e in events)
    assert answer(events) == actions.SELECT


names = view.names


def test_desktop_approval_reopens_without_the_memory_text(db, start, knowledge, names):
    webapp = view.test_api_app
    mid = view.memory(db, "The user likes tea", source="owner:one")
    ref = Ref("memory", f"memory-{mid}").page()
    screen = {
        "app": "knowledge",
        "what": {"tab": "memories"},
        "rows": [{"ref": ref, "pos": 1}],
        "open": ref,
    }
    with webapp.serving(db, desktop=True) as client:
        thread = webapp.new_thread(client)
        with client.stream(
            "POST",
            f"/v0/threads/{thread}/messages",
            json={"text": "Forget this memory", "client_id": "c1", "screen": screen},
        ) as response:
            assert response.status_code == 200
            events = list(webapp.parse(response))
        webapp.idle(client, thread)
        assert events[-1]["data"] == {"stopped": "needs_decision"}
        card = events[-2]["data"]
        assert card["kind"] == "memory" and card["refs"] == [ref]
        assert "likes tea" not in str(events)
    assert registry.get(actions.NAME) is None
    with webapp.serving(db, desktop=True) as client:
        response = webapp.answered(client, thread, card["request_id"], "yes")
        assert webapp.glued(response) == actions.REMOVED
        assert not store.list_memories(path=db)
        webapp.idle(client, thread)
        receipt = webapp.whole_turn(client, thread, "Did you erase that memory?", "c2")
        assert "after you approved" in webapp.glued(receipt)


def test_search_miss_never_reports_empty_inventory(db, installed, monkeypatch):
    from types import SimpleNamespace

    from assistant.knowledge import evidence

    view.memory(db, "The user likes tea")
    monkeypatch.setattr(
        evidence, "consult", lambda query: SimpleNamespace(evidence=[], lean=True)
    )
    result = registry.run("search_knowledge", {"query": "coffee"})
    assert not result.failed and "No matching passages" in result
    assert "one saved memory" in answer(send(db, "What memories do I have?"))


def test_no_generated_claim_accepted_without_receipt(db, installed, model_server):
    from fake_model_server import reply

    mid = view.memory(db, "The user likes tea")
    model_server.script(reply("I deleted that memory for you."))
    events = send(db, "Tell me about this memory", shown(mid))
    assert "I deleted" not in answer(events)
    assert "confirmed memory deletion" in answer(events)
    assert len(store.list_memories(path=db)) == 1


def test_selection_supports_safe_edit_guidance_and_attribution():
    assert actions.plan("Can you please delete the memory?", shown(7), list) == {
        "name": actions.NAME,
        "arguments": {"memory_id": "memory-7"},
    }
    assert (
        actions.plan("Could you correct that memory?", shown(7), list)
        == actions.CORRECT
    )
    assert "confirmed memory deletion" in actions.verified(
        "I deleted the memory. The chat stays.", list
    )
    assert (
        actions.plan("Don't delete this memory.", shown(7), list)
        == "I haven’t changed anything."
    )


def test_direct_knowledge_detour_emits_screen_and_receipt_without_search(
    db, installed, model_server
):
    opened = send(db, "Open Knowledge.")
    assert answer(opened) == "Opened Knowledge."
    assert [e.data["app"] for e in opened if e.kind == "show"] == ["knowledge"]
    assert snapshot.last("t", db_path=db).what.tab == "all"
    closed = send(db, "Close it.", snapshot.NO_SCREEN)
    assert answer(closed) == "Closed Knowledge."
    assert [e.data["app"] for e in closed if e.kind == "show"] == [None]
    assert [e.text for e in opened + closed if e.kind == "tool_call"] == [
        "screen",
        "screen",
    ]
    assert not model_server.chats
    assert answer(send(db, "Close Knowledge.")) == "Knowledge isn’t open."
