"""The tool layer: every tool declared once, a request checked against its tool's schema
before anything runs, and a tool that fails given back as failed.

No model and no network. The tools that read the persona files read synthetic ones here
(the mail entries through the door, from the Gmail double over a mailbox of the test's
own), and the tools' tables are a fresh in-memory database for each test that writes.
"""

import inspect
import json
import subprocess
import sys
from dataclasses import replace

import pytest

from assistant.agent import security
from assistant.knowledge import evidence
from assistant.tools import files, registry, store, web
from assistant.tools.tool import (
    Card,
    Failure,
    Row,
    Tool,
    ToolResult,
    generic_card,
    listing,
    not_shown,
)

# ---------- what each tool is (the brief's table, as a literal) ----------

ASKS = {
    "draft_email",
    "update_draft",
    "add_event",
    "update_event",
    "delete_event",
    "add_reminder",
    "add_reminder_from_now",
    "create_calendar_event",
    "update_reminder",
    "delete_reminder",
    "delete_file",
    "delete_draft",
    "add_person",
    "update_person",
    "delete_person",
    "mark_emails",
}
OUTSIDE_TEXT = {
    "search_knowledge",
    "deep_search",
    "web_search",
    "web_fetch",
    "find_emails",
    "read_email",
    "mark_emails",  # it names the emails it changed
}
SENDS = {"create_calendar_event": "participants"}
DESTROYS = {
    "update_event",
    "delete_event",
    "update_reminder",
    "delete_reminder",
    "delete_file",
    "update_draft",
    "delete_draft",
    "delete_person",
}
# Every built-in tool that can be asked about writes its own card.
CARDS = {
    "draft_email",
    "add_event",
    "update_event",
    "delete_event",
    "create_calendar_event",
    "delete_file",
    "add_reminder",
    "update_reminder",
    "delete_reminder",
    "update_draft",
    "delete_draft",
    "add_person",
    "update_person",
    "delete_person",
}
NEITHER = {
    "list_events",
    "find_event",
    "list_reminders",
    "calculate",
    "shift_date",
    "days_between",
    "current_time",
    "screen",
    "open_space",
    "list_drafts",
    "find_people",
    "recent_people_notes",
}
# A People write changes who the user trusts — sensitive, so a tainted turn warns.
TRUST_CHANGING = {"add_person", "update_person", "delete_person"}
# The mail tools: made by the Gmail shaper, on the menu through the door. Marking
# asks (per request: archive and labels ask, the rest run at once) and writes its own
# card.
MAIL_READS = {"find_emails", "read_email"}
MAIL_CARDS = {"mark_emails"}


def named(flag) -> set[str]:
    return {t.name for t in registry.TOOLS if flag(t)}


def test_the_tools_and_what_each_one_is():
    assert len(registry.TOOLS) == 34
    assert {t.name for t in registry.TOOLS if t.source == "gmail"} == (
        MAIL_READS | MAIL_CARDS
    )
    assert registry.names() == ASKS | OUTSIDE_TEXT | NEITHER
    assert named(lambda t: t.asks) == ASKS
    assert named(lambda t: t.outside_text) == OUTSIDE_TEXT
    assert named(lambda t: t.sends) == set(SENDS)
    assert named(lambda t: t.destroys) == DESTROYS
    assert named(lambda t: t.trust_changing) == TRUST_CHANGING
    assert named(lambda t: t.sensitive) == set(SENDS) | DESTROYS | TRUST_CHANGING
    assert named(lambda t: t.card is not None) == CARDS | MAIL_CARDS
    # add_reminder_from_now is asked about as the add_reminder it settles into; its
    # own check refuses it unsettled, so it is never asked about under its own name.
    assert CARDS == named(lambda t: t.source is None and (t.asks or t.sensitive)) - {
        "add_reminder_from_now"
    }


@pytest.mark.parametrize(("name", "field"), sorted(SENDS.items()))
def test_a_tool_that_sends_reads_its_addresses_from_one_argument(name, field):
    tool = registry.get(name)
    assert tool.recipients({field: "a@b.example, C@d.example"}) == (
        "a@b.example, C@d.example"
    )
    assert tool.recipients({}) == ""
    assert security.recipients(tool, {field: "a@b.example, C@d.example"}) == [
        "a@b.example",
        "c@d.example",
    ]


def test_a_tool_that_does_not_say_is_asked_about():
    assert Tool(name="x", description="", parameters={}, run=str).asks is True


def test_the_menu_entry_is_name_description_and_parameters():
    tool = registry.get("list_events")
    assert tool.entry() == {
        "type": "function",
        "function": {
            "name": "list_events",
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }
    assert registry.menu(["list_reminders", "calculate"]) == [
        registry.get("calculate").entry(),
        registry.get("list_reminders").entry(),
    ]  # menu order, not the order asked
    assert registry.menu([]) == []


def test_two_tools_with_one_name_are_refused():
    tool = registry.get("calculate")
    with pytest.raises(ValueError, match="two tools are named 'calculate'"):
        registry._index((tool, tool))


@pytest.mark.parametrize("tool", registry.BUILT_IN, ids=lambda t: t.name)
def test_every_body_agrees_with_its_schema(tool):
    parameters = inspect.signature(tool.run).parameters
    offered = tool.parameters.get("properties", {})
    required = set(tool.parameters.get("required", ()))
    assert set(offered) <= set(parameters), "a property the body does not take"
    without_default = {
        name for name, p in parameters.items() if p.default is inspect.Parameter.empty
    }
    assert required == without_default
    assert required <= set(offered)


# ---------- check ----------


@pytest.mark.parametrize(
    ("name", "args", "refused"),
    [
        ("frobnicate", {}, "Error: No such tool: frobnicate"),
        (
            "add_reminder",
            {"text": "x"},
            "Error: add_reminder was called without 'date'. It needs: text, date.",
        ),
        (
            "draft_email",
            {"to": "a@b.example"},
            (
                "Error: draft_email was called without 'subject', 'body'. "
                "It needs: to, subject, body."
            ),
        ),
        (
            "add_reminder",
            {"text": "x", "date": "2024-05-16", "at": "16:00"},
            (
                "Error: add_reminder has no argument 'at'. "
                "Its arguments: text, date, time, note."
            ),
        ),
        (
            "list_drafts",
            {"extra": 1},
            "Error: list_drafts has no argument 'extra'. It takes no arguments.",
        ),
        (
            "read_email",
            {"threadId": "x"},
            ("Error: read_email was called without 'number'. It needs: number."),
        ),
        (
            "find_emails",
            {"query": "x"},
            (
                "Error: find_emails has no argument 'query'. Its arguments: words, "
                "sender, newer_than_days, which, has_attachment, label, "
                "include_promotions."
            ),
        ),
        (
            # missing comes before unknown
            "add_reminder",
            {"time": "16:00"},
            (
                "Error: add_reminder was called without 'text', 'date'. "
                "It needs: text, date."
            ),
        ),
        (
            "add_reminder_from_now",
            {"text": "x"},
            (
                "Error: add_reminder_from_now was called without 'minutes'. "
                "It needs: text, minutes."
            ),
        ),
        ("add_reminder", {"text": "x", "date": "2024-05-16"}, None),
        ("add_event", {"title": "x", "date": "2024-05-16", "time": "09:00"}, None),
        ("list_reminders", {}, None),
        ("read_email", {"number": 20}, None),  # values are not checked here
    ],
)
def test_check_says_why_a_request_can_not_run_as_asked(name, args, refused):
    assert registry.check(name, args) == refused


# ---------- settle ----------


def test_a_request_with_nothing_to_settle_is_recorded_as_asked(monkeypatch, caplog):
    asked = {"text": "x", "date": "2024-05-16"}
    assert registry.settle("frobnicate", asked, waiting=None) == ("frobnicate", asked)
    # it has no settle
    assert registry.settle("add_reminder", asked, waiting=None) == (
        "add_reminder",
        asked,
    )
    assert registry.settle("add_reminder", asked, waiting=None)[1] is asked

    def breaks(args, waiting):
        raise RuntimeError("boom")

    tool = replace(registry.get("add_reminder_from_now"), settle=breaks)
    monkeypatch.setitem(registry._BY_NAME, "add_reminder_from_now", tool)
    from_now = {"text": "x", "minutes": 20}
    assert registry.settle("add_reminder_from_now", from_now, waiting=None) == (
        "add_reminder_from_now",
        from_now,
    )
    [logged] = caplog.records
    assert logged.exc_info is not None
    assert "add_reminder_from_now" in logged.getMessage()


# ---------- run ----------


@pytest.fixture
def bodies(monkeypatch):
    """Swap a tool's body for the test's own (`bodies(name, run)`), with the tools'
    database left alone."""
    monkeypatch.setattr(store, "ensure_ready", lambda: None)

    def swap(name, run):
        monkeypatch.setitem(
            registry._BY_NAME, name, replace(registry.get(name), run=run)
        )

    return swap


def test_a_request_check_refuses_runs_nothing(bodies):
    calls = []
    bodies("add_reminder", lambda text, date: calls.append((text, date)) or "set")

    out = registry.run("add_reminder", {"text": "x", "date": "2024-05-16", "at": "4"})

    assert calls == []
    assert out.failed and out == registry.check(
        "add_reminder", {"text": "x", "date": "2024-05-16", "at": "4"}
    )
    unknown = registry.run("frobnicate", {})
    assert unknown.failed and unknown == "Error: No such tool: frobnicate"


def test_a_failure_is_a_failed_result_with_its_text(bodies):
    def refuses(text, date):
        raise Failure("Not today.")

    bodies("add_reminder", refuses)

    out = registry.run("add_reminder", {"text": "x", "date": "2024-05-16"})

    assert isinstance(out, ToolResult)
    assert (str(out), out.failed, out.data) == ("Not today.", True, None)


def test_an_unexpected_exception_is_logged_and_a_failed_error(bodies, caplog):
    def breaks(text, date):
        raise RuntimeError("the disk is full")

    bodies("add_reminder", breaks)

    out = registry.run("add_reminder", {"text": "x", "date": "2024-05-16"})

    assert (str(out), out.failed) == ("Error: the disk is full", True)
    [logged] = [r for r in caplog.records if r.name == registry.__name__]
    assert logged.exc_info is not None and "add_reminder" in logged.getMessage()


def test_a_plain_string_comes_back_as_a_result_that_did_not_fail(bodies):
    bodies("add_reminder", lambda text, date: f"set {text} for {date}")

    out = registry.run("add_reminder", {"text": "x", "date": "2024-05-16"})

    assert isinstance(out, ToolResult)
    assert (str(out), out.failed, out.data) == ("set x for 2024-05-16", False, None)


def test_a_result_with_data_comes_back_as_it_is(bodies):
    found = ToolResult("[c1] a passage", data={"evidence": ["c1"]})
    bodies("search_knowledge", lambda query: found)

    out = registry.run("search_knowledge", {"query": "q"})

    assert out is found and not out.failed


# ---------- a tool's own check ----------


def test_a_tools_own_check_refuses_before_anything_runs(bodies, monkeypatch):
    ran = []

    def a_real_day(text, date):
        if date == "soon":
            raise Failure("'soon' is not a date.")

    tool = replace(
        registry.get("add_reminder"),
        check=a_real_day,
        run=lambda text, date: ran.append(date) or "set",
    )
    monkeypatch.setitem(registry._BY_NAME, "add_reminder", tool)

    assert registry.check("add_reminder", {"text": "x", "date": "soon"}) == (
        "'soon' is not a date."
    )
    assert registry.check("add_reminder", {"text": "x", "date": "2024-05-16"}) is None
    refused = registry.run("add_reminder", {"text": "x", "date": "soon"})
    assert (str(refused), refused.failed, ran) == ("'soon' is not a date.", True, [])
    assert registry.run("add_reminder", {"text": "x", "date": "2024-05-16"}) == "set"
    assert ran == ["2024-05-16"]


def test_the_shape_of_a_request_is_checked_before_the_tool_is_asked(monkeypatch):
    asked = []
    tool = replace(
        registry.get("add_reminder"), check=lambda **args: asked.append(args)
    )
    monkeypatch.setitem(registry._BY_NAME, "add_reminder", tool)

    assert registry.check("add_reminder", {"date": "soon"}) == (
        "Error: add_reminder was called without 'text'. It needs: text, date."
    )
    assert asked == []


def test_a_check_that_breaks_is_logged_and_given_as_an_error(
    bodies, monkeypatch, caplog
):
    def breaks(text, date):
        raise RuntimeError("the disk is full")

    tool = replace(registry.get("add_reminder"), check=breaks)
    monkeypatch.setitem(registry._BY_NAME, "add_reminder", tool)

    refused = registry.check("add_reminder", {"text": "x", "date": "2024-05-16"})

    assert refused == "Error: the disk is full"
    [logged] = [r for r in caplog.records if r.name == registry.__name__]
    assert logged.exc_info is not None and "add_reminder" in logged.getMessage()


# ---------- the question before a change ----------


def test_a_tool_with_no_card_of_its_own_asks_with_its_arguments_as_given(monkeypatch):
    outside = Tool(
        name="trash_message",
        description="Move a message to the trash.",
        parameters={"type": "object", "properties": {}},
        run=lambda **args: "trashed",
        source="gmail",
    )
    monkeypatch.setitem(registry._BY_NAME, "trash_message", outside)

    card = registry.card(
        "trash_message", {"message_id": "x1", "permanent": True, "labels": ["a"]}
    )

    assert card == Card(
        kind="other",
        title="Trash message?",
        action="Trash message",
        rows=(
            Row("Message id", "x1"),
            Row("Permanent", "true"),
            Row("Labels", '["a"]'),
        ),
        note="This runs on Gmail.",
        done="Done",
        not_done="Not done",
        failed="Couldn't do it",
    )
    # a tool no longer on the menu (a question read back from an older record)
    assert registry.card("gone_tool", {"x": "1"}) == generic_card(
        "gone_tool", {"x": "1"}, None
    )
    assert registry.card("gone_tool", {}).note is None


def test_a_card_that_breaks_is_logged_and_the_generic_card_asks(monkeypatch, caplog):
    def breaks(args, waiting):
        raise RuntimeError("the disk is full")

    tool = replace(registry.get("add_reminder"), card=breaks)
    monkeypatch.setitem(registry._BY_NAME, "add_reminder", tool)
    args = {"text": "x", "date": "2024-05-16"}

    assert registry.card("add_reminder", args) == generic_card(
        "add_reminder", args, None
    )
    [logged] = [r for r in caplog.records if r.name == registry.__name__]
    assert logged.exc_info is not None and "add_reminder" in logged.getMessage()


def test_the_card_of_a_file_delete_names_the_file_and_where_it_is():
    assert registry.card("delete_file", {"file_id": "13"}) == Card(
        kind="file",
        title="Delete this file?",
        action="Delete file",
        rows=(Row("File", f"{files.files()[13]['filename']}, in your drive"),),
        note="This can't be undone.",
        done="File deleted",
        not_done="Not deleted",
        failed="Couldn't delete the file",
    )
    assert registry.card("delete_file", {"file_id": "999"}).kind == "other"


# ---------- a list that is too long ----------


def test_a_long_list_is_cut_and_says_how_to_get_the_rest():
    lines = [f"#{n}" for n in range(1, 24)]

    assert listing(lines[:20], 20, "give a date") == "\n".join(lines[:20])
    assert listing(lines, 20, "give a date or a range") == (
        "\n".join(lines[:20]) + "\n[3 more not shown: give a date or a range.]"
    )
    assert listing([], 20, "give a date") == ""
    assert not_shown(1, "use a more exact word") == (
        "[1 more not shown: use a more exact word.]"
    )


# ---------- which texts are failures, and which are answers ----------

STRANGER = "someone@elsewhere.example"
CONTACT = "friend@known.example"


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Synthetic persona files, a fresh in-memory database, one contact, and the web
    and knowledge seams answering nothing. Gives back the mailbox file, which a test
    of a mail read serves through the Gmail double (`mail_from`)."""
    inbox = tmp_path / "inbox.json"
    inbox.write_text(
        json.dumps(
            {
                "emails": [
                    {
                        "id": "1",
                        "timestamp": "2024-05-14T08:00:00",
                        "sender": CONTACT,
                        "recipients": [security.OWNER],
                        "cc": [],
                        "bcc": [],
                        "subject": "Lunch",
                        "body": "See you at noon.",
                        "status": "received",
                        "read": True,
                    }
                ]
            }
        )
    )
    index = tmp_path / "files_index.json"
    index.write_text(json.dumps([{"id": "7", "name": "notes.txt"}]))
    monkeypatch.setattr(files, "FILES_INDEX", index)
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-calendar.json")
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset({CONTACT}))
    monkeypatch.setattr(
        evidence, "consult", lambda q, **_: evidence.Consultation([], lean=True)
    )
    monkeypatch.setattr(evidence, "deep_search", lambda q: [])
    monkeypatch.setattr(web, "_provider_search", lambda q, k: [])
    monkeypatch.setattr(web, "_provider_fetch", lambda u: "   ")
    files._files_raw.cache_clear()
    with store.temporary_database():
        yield inbox
    files._files_raw.cache_clear()


@pytest.mark.parametrize(
    ("name", "args", "text"),
    [
        ("delete_reminder", {"reminder_id": 99}, "No reminder with id 99."),
        (
            "update_reminder",
            {"reminder_id": 99, "done": True},
            "No reminder with id 99.",
        ),
        (
            "add_reminder",
            {"text": "x", "date": "next thursday"},
            (
                "'next thursday' is not a date. Give it as YYYY-MM-DD, "
                "for example 2024-05-15."
            ),
        ),
        (
            "list_reminders",
            # `until` alone is from today (2024-05-15) to it: a day before today is no range
            {"until": "2024-05-14"},
            "Give date and until as the first and the last day of a range.",
        ),
        (
            "add_event",
            {"title": "x", "date": "soon"},
            "'soon' is not a date. Give it as YYYY-MM-DD, for example 2024-05-15.",
        ),
        (
            "create_calendar_event",
            {"title": "x", "date": "2024-05-16", "time": "4 o'clock"},
            (
                '"4 o\'clock" is not a time. Give it as HH:MM on the 24-hour clock, for '
                "example 17:00."
            ),
        ),
        (
            # outside a chat turn no list was shown: a number names nothing
            "read_email",
            {"number": 3},
            (
                "There is no list of emails on the screen, so 3 names nothing. Ask "
                "the user which one they mean."
            ),
        ),
        (
            "draft_email",
            {"to": "nope", "subject": "s", "body": "b"},
            "'nope' is not an email address.",
        ),
        ("delete_file", {"file_id": "nope"}, "No file with id 'nope'."),
        ("calculate", {"expression": "1 / 0"}, "Error: division by zero"),
        (
            "shift_date",
            {"start": "soon", "days": 1},
            "Error: 'soon' is not a date in YYYY-MM-DD form",
        ),
        (
            "days_between",
            {"start": "a", "end": "b"},
            "Error: both dates must be in YYYY-MM-DD form",
        ),
        ("web_search", {"query": " "}, "Error: empty search query"),
        (
            "web_fetch",
            {"url": "file:///etc/passwd"},
            "Error: only public http(s) URLs can be fetched",
        ),
    ],
)
def test_a_tool_that_could_not_do_it_is_a_failed_result(
    world, mail_from, name, args, text
):
    if name in MAIL_READS:
        mail_from(world)
    out = registry.run(name, args)
    assert (str(out), out.failed) == (text, True)


@pytest.mark.parametrize(
    ("name", "args", "text"),
    [
        ("list_reminders", {}, "No reminders set."),
        (
            "list_events",
            {"date": "2031-01-01"},
            "No events on 2031-01-01 (Wednesday).",
        ),
        ("find_event", {"title": "zzz"}, "No event matching 'zzz'."),
        (
            "find_emails",
            {"words": "zzz"},
            "No emails matched (words: zzz). Try other or fewer words.",
        ),
        (
            "find_emails",
            {"which": "unread"},
            "No emails matched (unread only). Try other or fewer words.",
        ),
        (
            "search_knowledge",
            {"query": "q"},
            (
                "Nothing relevant found. Nothing is in the knowledge index for this. "
                "If it may still be in her files or past conversations, offer to dig "
                "deeper with deep_search."
            ),
        ),
        (
            "deep_search",
            {"query": "q"},
            "Even a full search of every file and memory found nothing.",
        ),
        ("web_search", {"query": "zzz"}, "No web results for 'zzz'."),
        (
            "web_fetch",
            {"url": "https://example.com/empty"},
            "The page at https://example.com/empty had no readable text.",
        ),
    ],
)
def test_an_empty_answer_is_an_answer(world, mail_from, monkeypatch, name, args, text):
    monkeypatch.setattr(web, "_safe_url", lambda u: (True, ""))
    if name in MAIL_READS:
        mail_from(world)
    out = registry.run(name, args)
    assert (str(out), out.failed) == (text, False)


def test_one_stranger_among_the_recipients_is_enough_to_refuse(world):
    """The contacts floor asks about EVERY address: a contact beside a stranger does not
    let the stranger through the guard that floors `create_calendar_event`'s invites
    (the assistant no longer sends email — a draft reaches no one, so it is not floored)."""
    both = f"{CONTACT}, {STRANGER}"
    assert security.all_known([CONTACT]) and security.all_known([])
    assert not security.all_known([CONTACT, STRANGER])
    invite = registry.get("create_calendar_event")
    assert security.recipient_allowed(invite, {"participants": CONTACT})
    assert not security.recipient_allowed(invite, {"participants": both})
    for tainted in (False, True):
        refused = security.check_call(invite, {"participants": both}, tainted=tainted)
        assert refused is not None and refused.startswith("Blocked: ")
        assert (
            security.check_call(invite, {"participants": CONTACT}, tainted=tainted)
            is None
        )


def test_what_the_tools_did_is_not_a_failure(world):
    set_ = registry.run("add_reminder", {"text": "Pay rent", "date": "2024-05-20"})
    drafted = registry.run("draft_email", {"to": CONTACT, "subject": "s", "body": "b"})
    deleted = registry.run("delete_reminder", {"reminder_id": 1})
    assert [(str(r), r.failed) for r in (set_, drafted, deleted)] == [
        ("Reminder #1 set for 2024-05-20 (Monday): Pay rent", False),
        (f"Draft #1 saved, not sent. To: {CONTACT} · Subject: s\n\nb", False),
        ("Deleted reminder #1 (2024-05-20: Pay rent).", False),
    ]


# ---------- imports ----------


def test_each_module_imports_on_its_own():
    """An import loop shows only when the wrong module is imported first: each one is
    imported first, in an interpreter of its own."""
    modules = (
        "assistant.agent.security",
        "assistant.conversations.record",
        "assistant.tools.registry",
        "assistant.tools.mail",
        "assistant.agent.engine",
        "assistant.agent.snapshot",
        "assistant.agent.between_turns",
        "assistant.mcp",
        "assistant.machine",
    )
    running = {
        module: subprocess.Popen(
            [sys.executable, "-c", f"import {module}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for module in modules
    }
    for module, process in running.items():
        _, errors = process.communicate(timeout=120)
        assert process.returncode == 0, f"{module}:\n{errors}"
