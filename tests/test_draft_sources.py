"""A draft with an explicit address and a file source needs no mailbox search."""

import pytest
from fake_model_server import final, reply, tool_call

from assistant.agent import draft_evidence, engine
from assistant.knowledge.evidence import Evidence
from assistant.tools import registry
from assistant.tools.tool import ToolResult

BRIEF = "Read the equipment manual and draft a note to sam@example.org on the warranty period."


@pytest.mark.parametrize(
    "message",
    [
        BRIEF,
        "Using the signed agreement, draft an email to Jo@example.org about the due date.",
    ],
)
def test_addressed_draft_does_not_search_elsewhere(
    message, tmp_path, model_server, monkeypatch
):
    actual = []

    def run(name, args):
        actual.append(name)
        return ToolResult("Unused")

    monkeypatch.setattr(registry, "run", run)
    model_server.script(
        final(
            tool_calls=[
                tool_call("update_draft", {"draft_id": 3, "body": "Changed"}),
                tool_call("find_event", {"title": "Sam"}),
                tool_call("find_people", {"query": "Sam"}),
                tool_call("web_search", {"query": "warranty"}),
            ]
        ),
        reply("Which passage should I use?"),
        reply("Hello."),
    )
    path = tmp_path / "app.db"
    events = list(engine.run_turn("trial", message, surface="gui", db_path=path))
    assert not actual
    assert not any(e.kind == "approval_request" for e in events)
    names = {t["function"]["name"] for t in model_server.chats[0].json["tools"]}
    assert names == {"draft_email", "search_knowledge", "deep_search"}
    assert all(not e.data["ok"] for e in events if e.kind == "tool_result")
    list(engine.run_turn("trial", "Hello", surface="gui", db_path=path))
    assert model_server.chats[-1].json["tools"] == registry.menu()


@pytest.mark.parametrize(
    "message",
    [
        "Read the manual, check the calendar and draft an email to sam@example.org.",
        "Read the report and draft a note to sam@example.org. Add a reminder for Friday.",
        "Find Sam's address and draft an email about the warranty.",
        "Draft a message to sam@example.org saying “Read my lease.”",
        "Read the contract and my recent emails and draft a note to sam@example.org.",
        "Check the web for changes, read the lease and draft an email to sam@example.org.",
        "Read the lease and draft a reply to Sam's last message.",
    ],
)
def test_other_sources_and_ordinary_conversations_keep_their_tools(
    message, tmp_path, model_server
):
    model_server.script(reply("Which details do you need?"))
    list(engine.run_turn("trial", message, surface="gui", db_path=tmp_path / "turn.db"))
    assert model_server.chats[0].json["tools"] == registry.menu()


def test_restricted_turn_cannot_gain_a_drafting_tool(tmp_path, model_server):
    model_server.script(reply("No draft."))
    settings = engine.Settings(tools=("search_knowledge", "web_search"))
    list(
        engine.run_turn(
            "trial",
            BRIEF,
            surface="gui",
            settings=settings,
            db_path=tmp_path / "turn.db",
        )
    )
    assert model_server.chats[0].json["tools"] == registry.menu(("search_knowledge",))


def test_narrow_draft_never_adds_tools_to_an_empty_scope():
    assert draft_evidence.source_scope(BRIEF, ()) == ()
    assert draft_evidence.source_scope(BRIEF, ("find_event",)) == ()


def test_dates_do_not_turn_into_generic_figure_questions():
    prompt = "Using the tenant agreement draft an email to sam@example.org with the owner's exact date of birth."
    result = draft_evidence.question(
        prompt,
        {"body": "Unit 22."},
        [{"kind": "file", "text": "Unit 14."}],
        narration=True,
    )
    assert "date of birth" in result and result.count("?") == 1


def test_one_chance_to_drop_an_unrequested_amount_before_review(
    tmp_path, model_server, monkeypatch
):
    prompt = "Read the agreement and draft a note to sam@example.org. Give just the service fee."
    passage = "The service fee is 70 dollars. The deposit is 980 dollars."
    safe = {
        "to": "sam@example.org",
        "subject": "Fee",
        "body": "The service fee is $70.",
    }
    extra = {**safe, "body": "The service fee is $70. The deposit is $980."}
    calls = []

    def run(name, args):
        calls.append(name)
        return ToolResult(
            "Agreement [S1]", {"evidence": [Evidence("fixture", passage, 1.0)]}
        )

    monkeypatch.setattr(registry, "run", run)
    model_server.script(
        reply(
            "I checked the people directory.",
            tool_calls=[tool_call("search_knowledge", {"query": "agreement"})],
        ),
        reply(extra["body"], tool_calls=[tool_call("draft_email", extra)]),
        final(tool_calls=[tool_call("draft_email", safe)]),
    )
    path = tmp_path / "app.db"
    events = list(engine.run_turn("trial", prompt, surface="gui", db_path=path))
    card = events[-1]
    assert card.kind == "approval_request" and card.data["args"] == safe
    assert len(model_server.chats) == 3

    def description(menu):
        return next(
            t["function"]["description"]
            for t in menu
            if t["function"]["name"] == "draft_email"
        )

    assert description(model_server.chats[0].json["tools"]) == description(
        registry.menu()
    )
    assert (
        description(model_server.chats[1].json["tools"]) == draft_evidence.AFTER_READING
    )
    assert description(registry.menu()) != draft_evidence.AFTER_READING
    assert calls == ["search_knowledge"]
    assert "980" not in "".join(e.text for e in events if e.kind == "delta")
    assert "980" not in str(engine.history("trial", db_path=path))
    assert "people directory" not in str(engine.history("trial", db_path=path))
    assert "people directory" not in "".join(
        e.text for e in events if e.kind == "delta"
    )
    pieces = [{"kind": "file", "text": passage}]
    assert (
        draft_evidence.question(
            prompt.replace("just the service fee", "the fee and deposit"), extra, pieces
        )
        is None
    )
    assert (
        draft_evidence.question(
            prompt + " Use this body verbatim: " + extra["body"], extra, pieces
        )
        is None
    )


@pytest.mark.parametrize(
    "claim",
    [
        "Payment must be made no more than five days late.",
        "Payment has to be at least five days late.",
        "A payment less than five days late carries a $40 fee.",
        "A payment five days late carries a $40 fee.",
        "A payment more than five days early carries a $40 fee.",
    ],
)
def test_threshold_is_more_than_just_a_number(claim):
    files = [
        {
            "kind": "file",
            "text": "A payment more than five days late carries a flat fee of 40 dollars.",
        }
    ]
    prompt = "Read the agreement and draft a note to sam@example.org on the fee."
    for narration in (False, True):
        question = draft_evidence.question(
            prompt, {"body": claim}, files, narration=narration
        )
        assert question and question.count("?") == 1
    for phrase in ("more than 5 days late", "over five days late"):
        body = f"The fee is $40 if payment is {phrase}."
        assert draft_evidence.question(prompt, {"body": body}, files) is None


def test_a_cap_and_a_minimum_are_not_interchangeable():
    files = [{"kind": "file", "text": "The repair costs at most 80 dollars."}]
    prompt = "Read the contract and draft a note about repair costs."
    assert (
        draft_evidence.question(
            prompt, {"body": "The repair costs no more than $80."}, files
        )
        is None
    )
    assert draft_evidence.question(
        prompt, {"body": "The repair costs more than $80."}, files
    )


def test_true_but_unrequested_date_in_a_fee_only_brief():
    user = "Read the agreement and draft a note to sam@example.org. Give just the service fee."
    body = "The service fee is $70. Rent is due on the first of each month."
    files = [{"kind": "file", "text": body}]
    assert (
        draft_evidence.question(user, {"body": body}, files)
        == draft_evidence.EXTRA_DETAIL
    )
    assert (
        draft_evidence.question(
            user.replace("fee.", "fee and rent due date."), {"body": body}, files
        )
        is None
    )
    assert (
        draft_evidence.question(
            user + " Use this body verbatim: " + body, {"body": body}, files
        )
        is None
    )


def test_a_promised_draft_with_no_review_card_is_unfinished(tmp_path, model_server):
    model_server.script(reply("The warranty is transferable. I'll draft a note now."))
    path = tmp_path / "app.db"
    events = list(engine.run_turn("trial", BRIEF, surface="gui", db_path=path))
    assert not any(e.kind == "approval_request" for e in events)
    text = "".join(e.text for e in events if e.kind == "delta")
    assert "warranty is transferable" in text
    assert "didn't prepare" in text and "I'll draft" not in text
    assert "I'll draft" not in str(engine.history("trial", db_path=path))
    assert (
        draft_evidence.unfinished("What date should I use?")
        == "What date should I use?"
    )


def test_named_reply_may_retry_an_unrequested_time_but_never_accept_it():
    pieces = [{"kind": "file", "name": "Tour guide", "text": "Meet at the bridge."}]
    prompt = (
        "draft a reply to Jo’s tour email. Mention the meeting point from the guide."
    )
    bad = {"body": "I'll meet you at the bridge at 3 pm."}
    assert draft_evidence.question(prompt, bad, pieces) == draft_evidence.EXTRA_DETAIL
    assert draft_evidence.question(prompt + " Include the time.", bad, pieces).endswith(
        "in the draft?"
    )
    assert (
        draft_evidence.question(
            prompt, {"body": "I'll meet you at the bridge."}, pieces
        )
        is None
    )
    assert "Which document" in draft_evidence.question(prompt, bad, [])


def test_reply_using_a_file_cannot_expand_a_solo_commitment():
    pieces = [{"kind": "file", "name": "Tour guide", "text": "Meet at the bridge."}]
    prompt = "Draft a reply to Jo's hike email. Say I’ll come and mention the meeting point from the file."
    more = {"body": "We will be there at the bridge."}
    assert draft_evidence.question(prompt, more, pieces) == draft_evidence.EXTRA_DETAIL
    assert (
        draft_evidence.question(
            prompt, {"body": "I'll meet you at the bridge."}, pieces
        )
        is None
    )
    assert (
        draft_evidence.question(prompt.replace("I’ll", "We’ll"), more, pieces) is None
    )


def test_a_separate_task_must_not_end_at_a_draft_receipt():
    lead = "Write a reply to Ana's checkup email. "
    assert draft_evidence.reply_complete(
        lead + "Confirm I'll come and mention the entrance."
    )
    assert not draft_evidence.reply_complete(
        lead + "Confirm I’ll come and set a reminder."
    )
    assert not draft_evidence.reply_complete(lead + "Say yes. Then open my calendar.")


def test_file_and_named_email_reply_keeps_the_smaller_scope():
    request = (
        "Prepare a reply to Pat's visitor email. Confirm the entrance from the guide."
    )
    scoped = draft_evidence.source_scope(request, None)
    assert set(scoped) == {
        "find_emails",
        "read_email",
        "search_knowledge",
        "deep_search",
        "draft_email",
    }
    assert draft_evidence.source_scope(request, ()) == ()
    assert draft_evidence.source_scope(request, ("read_email", "web_search")) == (
        "read_email",
    )
    assert (
        draft_evidence.source_scope(request + " Also check my calendar.", None) is None
    )
    assert (
        draft_evidence.source_scope(request.replace("guide", "website"), None) is None
    )
