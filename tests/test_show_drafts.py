"""Splash shows instead of tells: in a chat turn `list_drafts` shows Mail's Drafts tab
and tells the model how many, as `find_emails` and `list_events` show their lists;
`draft_email` and `update_draft` open the draft they wrote, their result holding its
text once; `screen` goes to the Drafts tab and opens an item by its number on the
list on the screen; and Knowledge has words, so `screen` opens it, its tabs and its
items. Outside a turn `list_drafts` gives its text as before.

The drafts are the real store in this test's own database; Knowledge's provider reads
its own test database; the model is scripted. No model server, no network, no mailbox.
"""

from datetime import UTC, datetime

import numpy as np
import pytest
import test_snapshot
from fake_model_server import final, reply, tool_call
from test_drafts_by_hand import DRAFTS, seed, tables  # noqa: F401 (a fixture)
from test_screen_context import results
from test_snapshot import THREAD, turn

from assistant import app_view, apps, knowledge_view, mail_view
from assistant.agent import engine, security, snapshot
from assistant.app_view import Item, Ref, What
from assistant.memory import store as memory_store
from assistant.people import store as people
from assistant.tools import mail, registry, store
from assistant.tools import screen as screen_tool
from assistant.tools.tool import Failure

db = test_snapshot.db


def shows(events):
    return [e.data for e in events if e.kind == "show"]


def said(events) -> str:
    return "".join(e.text for e in events if e.kind == "delta")


def calls(name, **arguments):
    return final(tool_calls=[tool_call(name, arguments)])


def drafts_on_screen(*dids, open_id=None) -> dict:
    """What the page sends with the Drafts tab open."""
    return {
        "app": "mail",
        "what": {"tab": "drafts"},
        "rows": [
            {"ref": {"kind": "draft", "id": f"draft-{d}"}, "pos": n}
            for n, d in enumerate(dids, 1)
        ],
        **({"open": {"kind": "draft", "id": f"draft-{open_id}"}} if open_id else {}),
    }


def last_request(model_server) -> str:
    return str(model_server.chats[-1].json["messages"])


# ---------- list_drafts ----------


def test_list_drafts_in_a_turn_shows_the_drafts_tab_and_tells_how_many(
    model_server, db
):
    first, second = seed({}, {})
    model_server.script(calls("list_drafts"), reply("Two are waiting."))

    events = turn(db, "show me my drafts")

    [show] = shows(events)
    assert show["app"] == "mail"
    assert show["what"] == {"tab": "drafts", "q": None, "label": "drafts"}
    assert [(row["ref"]["id"], row["pos"]) for row in show["rows"]] == [
        (f"draft-{second}", 1),
        (f"draft-{first}", 2),
    ]
    assert results(db)[-1]["result"] == (
        "Mail is now open on the screen, showing 2 drafts (drafts). The user can see "
        "them. If they asked you to read them out, say all of them from here; else do "
        "not."
    )
    assert said(events) == "Two are waiting."
    assert "Body 0" not in str(model_server.chats[0].json["messages"])


def test_list_drafts_says_one_a_cut_list_and_none():
    [did] = seed({})
    with registry_turn():
        one = registry.run("list_drafts", {})
    assert one.data["answer"] == "Here is your draft."
    assert one.data["shown"]["rows"] == [(Ref("draft", f"draft-{did}"), 1)]

    seed(*({} for _ in range(mail_view.BATCH)))
    with registry_turn():
        cut = registry.run("list_drafts", {})
    total = mail_view.BATCH + 1
    assert str(cut) == (
        f"Mail is now open on the screen, showing the first {mail_view.BATCH} of "
        f"{total} drafts (drafts). The user can see them. If they asked you to read "
        f"them out, say all of them from here; else do not."
    )
    assert cut.data["answer"] == (
        f"You have {total} drafts. Showing the first {mail_view.BATCH}."
    )
    assert len(cut.data["shown"]["rows"]) == mail_view.BATCH


def test_no_drafts_in_a_turn_shows_the_tab_empty():
    with registry_turn():
        none = registry.run("list_drafts", {})
    assert str(none) == "No drafts."
    assert none.data == {
        "shown": {"app": "mail", "what": DRAFTS, "rows": [], "open": None}
    }


def test_outside_a_turn_list_drafts_gives_its_text():
    [did] = seed({})
    out = registry.run("list_drafts", {})
    assert str(out) == mail.block(mail.drafts()[0])
    assert f"#{did}" in str(out)


# ---------- a draft written or changed ----------


def test_a_draft_written_in_a_turn_is_opened_and_read_once(model_server, db):
    model_server.script(
        calls("draft_email", to="sam@example.org", subject="Sunday", body="9 works."),
        reply("Drafted."),
    )

    pause = turn(db, "write to sam that 9 works")[-1]
    assert pause.kind == "approval_request" and not mail.drafts()
    events = list(
        engine.resolve_approval(THREAD, pause.data["request_id"], True, db_path=db)
    )

    [did] = [row["id"] for row in mail.drafts()]
    [show] = shows(events)
    assert show["what"] == {"tab": "drafts", "q": None, "label": "drafts"}
    assert show["open"]["ref"] == {"kind": "draft", "id": f"draft-{did}"}
    assert show["open"]["body"] == "9 works."
    assert "text" not in show["open"]
    assert results(db)[-1]["result"] == (
        f"Draft #{did} saved, not sent. To: sam@example.org · Subject: Sunday\n\n"
        "9 works.\n\nThis draft is open on the screen."
    )
    # the result holds the draft: the snapshot beside it adds nothing
    read = [
        m["content"]
        for m in model_server.chats[-1].json["messages"]
        if m["role"] != "assistant"
    ]
    assert str(read).count("9 works.") == 1
    kept = snapshot.last(THREAD, db_path=db)
    assert (kept.what, kept.rows, kept.open) == (
        DRAFTS,
        (),
        Ref("draft", f"draft-{did}"),
    )


def test_a_draft_changed_in_a_turn_is_opened_and_outside_a_turn_is_text():
    [did] = seed({})
    with registry_turn():
        changed = registry.run("update_draft", {"draft_id": did, "body": "New."})
    assert str(changed) == (
        f"Draft #{did} changed (text changed), not sent. To: person0@example.org · "
        "Subject: Subject 0\n\nNew.\n\nThis draft is open on the screen."
    )
    assert changed.data == {
        "shown": {
            "app": "mail",
            "what": DRAFTS,
            "rows": [],
            "open": Ref("draft", f"draft-{did}"),
        },
        "changed": [Ref("draft", f"draft-{did}")],
    }
    assert "answer" not in changed.data  # the fact line after a yes is the card's

    again = registry.run("update_draft", {"draft_id": did, "body": "Newer."})
    assert again.data is None or "shown" not in (again.data or {})
    assert str(again).endswith("Newer.")


# ---------- screen ----------


def test_screen_goes_to_the_drafts_tab(model_server, db):
    seed({}, {})
    model_server.script(
        calls("screen", action="tab", tab="drafts"), reply("Two drafts.")
    )

    events = turn(db, "go to my drafts", mail_open_on_drafts_less_screen())

    [show] = shows(events)
    assert show["what"] == {"tab": "drafts", "q": None, "label": "drafts"}
    assert said(events) == "Two drafts."
    assert results(db)[-1]["result"] == mail_view.DRAFTS_WORDS.shown(2, "drafts")


def mail_open_on_drafts_less_screen() -> dict:
    """Mail open on a draft with no rows sent: the screen a tab is switched from."""
    return {
        "app": "mail",
        "what": {"tab": "drafts"},
        "rows": [],
        "open": {"kind": "draft", "id": "draft-1"},
    }


def test_screen_opens_a_draft_by_its_number(model_server, db):
    first, second = seed({}, {})
    model_server.script(calls("screen", action="open", number=2), reply("Here it is."))

    events = turn(db, "open the second one", drafts_on_screen(second, first))

    [show] = shows(events)
    assert show["open"]["ref"] == {"kind": "draft", "id": f"draft-{first}"}
    assert [row["pos"] for row in show["rows"]] == [1, 2]
    assert results(db)[-1]["result"] == "Draft 2 is open on the screen."
    assert said(events) == "Here it is."
    # the model read the draft's text beside the result, as the screen shows it
    assert f"#{first} · To: person0@example.org" in last_request(model_server)


def test_screen_open_by_a_number_that_names_nothing_says_so():
    first, second = seed({}, {})
    rows = ((Ref("draft", f"draft-{second}"), 1), (Ref("draft", f"draft-{first}"), 2))
    seen = snapshot.Snapshot("s_1", "screen", None, "mail", DRAFTS, rows, None)
    with snapshot.settling(seen), pytest.raises(Failure) as refused:
        screen_tool._numbered(3, None)
    assert str(refused.value) == (
        "There is no draft 3 on the list the user was looking at. It has 2 drafts."
    )
    with pytest.raises(Failure) as nothing:
        screen_tool._numbered(1, None)
    assert str(nothing.value) == (
        "There is no list of items on the screen, so 1 names nothing. Ask the user "
        "which one they mean."
    )
    for bad in (0, "two", True, 1.5):
        with pytest.raises(Failure) as wrong:
            screen_tool.move("open", number=bad)
        assert str(wrong.value) == screen_tool.NOT_A_NUMBER

    mail_view.PROVIDER.act(f"draft-{first}", "delete")
    with snapshot.settling(seen):
        gone = screen_tool._numbered(2, "draft")
    assert gone.failed
    assert str(gone) == "Draft 2 is no longer there: it could not be opened."


# ---------- Knowledge ----------


@pytest.fixture
def knowledge(db, monkeypatch):
    """Knowledge's provider on the test's database; the embedder a fake."""
    monkeypatch.setattr(
        memory_store,
        "embed",
        lambda texts, prefix, **_: np.ones((len(texts), 4), dtype="float32"),
    )
    store.ensure_ready()  # the people's tables
    provider = knowledge_view.Knowledge(db)
    monkeypatch.setitem(apps.PROVIDERS, "knowledge", provider)
    return provider


def test_knowledge_has_words_like_the_other_apps():
    words = apps.APPS["knowledge"]
    assert words is knowledge_view.APP
    assert (words.title, words.noun, words.nouns) == ("Knowledge", "item", "items")
    assert words.tabs == {
        "all": "All",
        "spaces": "Spaces",
        "memories": "Memories",
        "people": "People",
        "files": "Files",
    }
    assert list(apps.APPS) == list(apps.PROVIDERS)  # every app is told, in order
    assert "file" in app_view.OUTSIDE_KINDS
    assert {"memory", "person"}.isdisjoint(app_view.OUTSIDE_KINDS)


def test_screen_opens_knowledge_its_tabs_and_an_item(db, knowledge):
    mid = memory_store.add_entry(
        "The user dislikes olives",
        observed_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        source_trace_id="thread:none",
        path=db,
    )
    pid = people.create_person("Dana")

    opened = screen_tool.move("open", app="my knowledge")
    assert str(opened) == (
        "Knowledge is now open on the screen, showing 2 items (all). The user can see "
        "them. If they asked you to read them out, say all of them from here; else do "
        "not."
    )
    assert opened.data["answer"] == "Opened Knowledge."

    seen = snapshot.Snapshot(
        "s_1", "screen", None, "knowledge", What("all", None, "all"), (), None
    )
    switched = screen_tool._switch(seen, "people")
    assert switched.data["answer"] == "Switched to People."
    assert switched.data["shown"]["rows"] == [(Ref("person", f"person-{pid}"), 1)]
    assert str(switched) == (
        "Knowledge is now open on the screen, showing 1 item (people). The user can "
        "see them. If they asked you to read them out, say all of them from here; else "
        "do not."
    )

    on_all = snapshot.from_tool("r1", opened.data["shown"])
    position = next(
        pos for ref, pos in on_all.rows if ref == Ref("memory", f"memory-{mid}")
    )
    with snapshot.settling(on_all):
        item = screen_tool._numbered(position, None)
    assert str(item) == f"Item {position} is open on the screen."
    assert item.data["answer"] == f"Opened item {position}."
    assert item.data["shown"]["open"] == Ref("memory", f"memory-{mid}")
    rendered = snapshot.render(snapshot.from_tool("r2", item.data["shown"]))
    assert rendered.text.endswith(
        "This item is open on the screen. The user is reading it. Its full text:\n"
        "memory | The user dislikes olives\n"
        f"{knowledge_view.SAVED.format(day=rendered_day(db, mid))}\n"
        "Came from:\n"
        "- From a chat that was deleted\n"
        "The user can see this item. Answer questions about it from this text."
    )
    assert rendered.outside_text == ()


def rendered_day(db, mid) -> str:
    [record] = [r for r in memory_store.list_memories(path=db) if r.id == mid]
    return knowledge_view._day(knowledge_view._utc(record.observed_at.isoformat()))


# ---------- helpers ----------


def registry_turn():
    """A chat turn for the tools run inside it (`tools.tool.in_turn`)."""
    from assistant.tools.tool import in_turn

    return in_turn(THREAD, "turn-1")


def test_an_item_of_an_app_that_opens_none_is_read_whole_and_the_screen_stays(
    db, monkeypatch
):
    shelf = test_snapshot.reminders()
    whole = Item(Ref("reminder", "r2"), {}, "Pay rent", more="\n   note: flat 4")
    monkeypatch.setattr(shelf, "whole", {"r2": whole}.get, raising=False)
    monkeypatch.setitem(apps.PROVIDERS, "reminders", shelf)
    rows = ((Ref("reminder", "r1"), 1), (Ref("reminder", "r2"), 2))
    today = What("today", None, "today")
    seen = snapshot.Snapshot("s_1", "screen", None, "reminders", today, rows, None)

    with snapshot.settling(seen):
        told = screen_tool._numbered(2, None)

    assert not told.failed
    assert str(told) == "Reminder 2:\nPay rent\n   note: flat 4"
    assert told.data is None
    with snapshot.settling(seen):
        gone = screen_tool._numbered(1, None)
    assert gone.failed and gone.data is None
    assert str(gone) == screen_tool.GONE.format(Noun="Reminder", n=1)


def test_a_knowledge_screen_warns_about_the_file_name():
    warned = security.taint_warning(
        registry.get("delete_draft"), read=[("knowledge", None)]
    )
    assert warned == security.TAINT_WARNINGS["file name"]
