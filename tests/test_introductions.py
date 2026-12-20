"""Clarification stays grounded in this chat and never consents to an action."""

import pytest

from assistant.agent import introductions


@pytest.mark.parametrize(
    "question",
    [
        "I still don’t get it.",
        "I still do not understand.",
        "I’m still confused.",
        "Can you explain it further?",
        "What do you mean?",
        "What did you mean by that?",
        "Explain the latter in detail.",
        "Could you break it down?",
        "Okay, so please give me another example.",
    ],
)
def test_an_explanation_does_not_need_an_offer(question):
    assert introductions.explain(
        question, "The first option is cheaper. The second is faster."
    )
    assert "concrete example" in introductions.EXPLANATION
    assert "concrete example" in introductions.SPOKEN


@pytest.mark.parametrize(
    "reply", ["Yeah, sure!", "Let's go ahead.", "Yeah sure", "Yes please."]
)
@pytest.mark.parametrize(
    "previous",
    [
        "The two prices differ. Want a concrete example?",
        "Would you like me to explain what that means?",
        "I can walk you through the difference.",
        "I’ll restate it: the deal is about software.",
        "Want me to break down the deal?",
        "I'll explain what that means.",
        "Sure, let’s break it down into small, clear steps for you.",
        "Yes, let’s start with the core goals of the deal now.",
    ],
)
def test_assent_to_an_explanation_starts_it_now(reply, previous):
    assert introductions.explain(reply, previous)


@pytest.mark.parametrize(
    "previous",
    [
        "",
        "Sure.",
        "I'd like to explain.",
        "Would you like me to send this email?",
        "Want a more detailed example or should I book a room?",
        "I can explain that. Should I add the reminder?",
        "Want me to explain after I look up the headlines?",
        "I can explain why. How was your morning?",
    ],
)
def test_a_bare_yes_is_never_a_general_command(previous):
    assert not introductions.explain("Yeah, sure.", previous)


@pytest.mark.parametrize(
    "question",
    [
        "Can you explain it and send the email?",
        "Explain today's news in detail.",
        "Search the web for an example.",
        "Anything interesting today in tech world?",
        "Is there anything new in the tech world today?",
        "What's happening in science right now?",
    ],
)
def test_web_requests_and_actions_keep_their_tools(question):
    assert not introductions.social(question)
    assert not introductions.explain(question, "Want an example?")


@pytest.mark.parametrize(
    "answer",
    [
        "Sure!",
        "Sure, let’s break it down into small, clear steps for you.",
        "Yes, let’s start with the core goals of the deal now.",
        "I’ll restate it: the buyer wants the seller’s technology.",
        "Would you like me to explain what that means?",
    ],
)
def test_a_promise_or_a_short_restatement_can_be_retried(answer):
    assert introductions.stall(answer)


@pytest.mark.parametrize(
    "answer",
    [
        "Sure. The owner gets cash in exchange for the company.",
        "Let’s break it down. Imagine two shops merging.",
        "Let’s start with the basics: a discount means you pay less.",
        "I’ll restate it: a 10% discount saves $1 on $10.",
        "An hour is sixty minutes.",
        "The buyer gains access to the team. Want a concrete example?",
    ],
)
def test_substantive_answers_are_kept_even_when_short(answer):
    assert not introductions.stall(answer)


def test_an_accepted_explanation_never_speaks_or_records_an_empty_promise(
    tmp_path, model_server
):
    from fake_model_server import reply

    from assistant import voice
    from assistant.agent import engine
    from assistant.conversations import record, store

    path = tmp_path / "app.db"
    thread = store.create_thread(db_path=path)
    settings = engine.Settings(personal=True, reply_hint=voice.speech_instruction())

    def ask(text):
        events = engine.run_turn(
            thread, text, surface="web", settings=settings, db_path=path
        )
        return "".join(event.text for event in events if event.kind == "delta")

    offer = "Want a simple example?"
    stall = "Sure, let’s break it down into small, clear steps for you."
    answer = "If your train arrives five minutes late, a ten-minute transfer leaves five minutes."
    model_server.script(reply(offer), reply(stall), reply(answer))
    assert ask("Why is a transfer risky?") == offer
    assert ask("Yeah, sure.") == answer
    assert len(model_server.chats) == 3
    assert not any(chat.json.get("tools") for chat in model_server.chats[1:])
    texts = [message.content for message in record.messages(thread, db_path=path)]
    assert texts[-1] == answer and stall not in texts


def test_a_new_subject_keeps_access_to_research():
    assert not introductions.explain(
        "Can you explain how a heat pump works?", "We were talking about art."
    )
    assert not introductions.explain(
        "Explain how it works and book a consultation.", "Sure."
    )
