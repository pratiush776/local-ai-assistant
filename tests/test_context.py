from importlib import import_module

import pytest
from fake_model_server import overflow, reply

from assistant.context import compact, estimate_tokens, messages_to_text, trim_history
from assistant.context.summary import summarize_history
from assistant.models import gateway


# helper: builds a valid message with n_tokens long
def make_msg(role: str, n_tokens: int) -> dict:
    return {"role": role, "content": "x" * (n_tokens * 4)}


def test_estimate_tokens():
    assert estimate_tokens("abcdefgh") == 2


def test_trim_under_budget_keeps_everything():
    # build messages: user, assistant pairs
    messages = [make_msg("user", 10), make_msg("assistant", 10)] * 2

    # have context < budget -> expected messages and context is unchanged
    trimmed, context = trim_history(messages, context=40, budget=100)

    assert trimmed == messages
    assert context == 40


def test_trim_drops_oldest_pair_first():
    old = [make_msg("user", 10), make_msg("assistant", 10)]
    new = [make_msg("user", 5), make_msg("assistant", 5)]

    # call trim_history with both old + new, context = 10+10+5+5, budget < old_context
    trimmed, context = trim_history(old + new, context=30, budget=15)

    assert trimmed == new
    assert context == 10


def test_trim_doesnot_change_callers_list():
    messages = [make_msg("user", 10), make_msg("assistant", 10)] * 2

    trim_history(messages, 40, 15)

    assert len(messages) == 4


def test_trim_atleast_keeps_last_pair_even_over_budget():
    messages = [make_msg("user", 10), make_msg("assistant", 10)] * 2

    trimmed, _context = trim_history(messages, 40, 5)

    assert len(trimmed) == 2


def test_context_to_text_empty():
    text = messages_to_text([])

    assert text == ""


def test_context_to_text_formats_turns():
    messages = [
        {"role": "user", "content": "My name is Sam."},
        {"role": "assistant", "content": "Hi Sam, how can I help you today?"},
    ]
    text = messages_to_text(messages)
    expected = """user: My name is Sam.\nassistant: Hi Sam, how can I help you today?"""
    assert text == expected


@pytest.mark.parametrize(
    "messages", [[], [make_msg("user", 10), make_msg("assistant", 10)]]
)
def test_compact_preserves_history_under_budget(messages):
    def unexpected_summary(_):
        pytest.fail("History that fits should skip summarization")

    assert compact(messages, unexpected_summary) is messages


def test_compact_passes_only_the_older_prefix_to_the_summarizer():
    older = [
        {"role": "assistant", "content": "Earlier conversation summary: old facts"},
        make_msg("user", 150),
        make_msg("assistant", 150),
    ]
    recent = [make_msg("user", 10), make_msg("assistant", 10)]
    history = older + recent

    def summarize(text):
        assert text == messages_to_text(older)
        return "Updated recap."

    result = compact(history, summarize, budget=300)

    assert result[0] == {
        "role": "assistant",
        "content": "Earlier conversation summary:\nUpdated recap.",
    }
    assert result[1:] == recent
    assert history == older + recent


def test_compact_rejects_a_summary_that_overflows_the_budget():
    older = [make_msg("user", 150), make_msg("assistant", 150)]
    recent = [make_msg("user", 10), make_msg("assistant", 10)]

    with pytest.raises(ValueError, match="exceeds its token budget"):
        compact(older + recent, lambda _: "x" * 1200, budget=300)


def test_respond_routes_and_answers_with_the_same_compacted_history(monkeypatch):
    module = import_module("assistant.respond")
    from assistant.agent import loop as agent_loop
    from assistant.router.decide import Decision

    older = [make_msg("user", 3300), make_msg("assistant", 3300)]
    recent = [make_msg("user", 10), make_msg("assistant", 10)]
    history = older + recent
    recap = {"role": "assistant", "content": "Earlier conversation summary:\nRecap."}

    def summarize(text, model, **_):
        assert text == messages_to_text(older)
        return "Recap."

    def decide(user_msg, context, **_):
        assert context == messages_to_text([recap, *recent])
        return Decision(route="local", label="chat", confidence=1)

    def fake_chat(messages, tool_schemas, think=False, **_):
        # chat runs through the agent loop; the compacted history reaches the model (after
        # the system prompt at messages[0]) — the same history decide() saw.
        yield from ()  # scripted reply streams no deltas
        assert messages[1:] == [
            recap,
            *recent,
            {"role": "user", "content": "Continue."},
        ]
        return {"role": "assistant", "content": "Continuing.", "tool_calls": None}

    monkeypatch.setattr(module, "summarize_history", summarize)
    monkeypatch.setattr(module, "decide", decide)
    monkeypatch.setattr(agent_loop, "_chat", fake_chat)
    events = list(module.respond("Continue.", history))

    assert next(ev for ev in events if ev.kind == "compaction").data["history"] == [
        recap,
        *recent,
    ]
    assert events[-1].text == "Continuing."
    assert history == older + recent


def test_failed_compaction_falls_back_without_replacing_history(monkeypatch):
    module = import_module("assistant.respond")
    older = [make_msg("user", 3300), make_msg("assistant", 3300)]
    recent = [make_msg("user", 10), make_msg("assistant", 10)]

    def reject_summary(text, model, **_):
        raise ValueError("recap exceeded available space")

    monkeypatch.setattr(module, "summarize_history", reject_summary)
    prepared, event = module._prepare_history(older + recent)

    assert prepared == recent
    assert event.data["error"] == "ValueError"
    assert "history" not in event.data


# ---------- the summariser's model call, as it goes on the wire ----------


def test_summarize_history_goes_through_the_gateway(model_server):
    model_server.script(reply("A short recap."))
    recap = summarize_history(
        "user: hi\nassistant: hello", "some-model:1b", turn_id="turn-4"
    )

    assert recap == "A short recap."
    sent = model_server.chats[-1]
    assert (sent.purpose, sent.lane, sent.turn) == ("summary", "foreground", "turn-4")
    assert sent.json["model"] == "some-model:1b"
    assert sent.json["options"] == {
        "temperature": 0,
        "num_predict": 192,
        "num_ctx": gateway.DEFAULT_WINDOW,
    }
    assert "user: hi\nassistant: hello" in sent.json["messages"][1]["content"]


def test_the_packing_budget_did_not_grow_with_the_server_window():
    # The server now allocates 16k for every call, but how much history the app PACKS is
    # unchanged — so what is packed always fits what is allocated.
    from assistant.context import LOCAL_HISTORY_BUDGET, budget

    assert budget.PACKING_WINDOW == 8192 and LOCAL_HISTORY_BUDGET == 6144
    assert budget.PACKING_WINDOW < gateway.DEFAULT_WINDOW


def test_a_transcript_the_model_cannot_read_falls_back_like_any_failed_summary(
    model_server,
):
    # The character estimate said the older turns would fit; the model server says they
    # do not. That used to be a silent trim inside the summary call. Now it is an error,
    # and the turn carries on with recent history exactly as for any other failed recap.
    module = import_module("assistant.respond")
    older = [make_msg("user", 3300), make_msg("assistant", 3300)]
    recent = [make_msg("user", 10), make_msg("assistant", 10)]
    model_server.script(overflow(20000, 16384))

    prepared, event = module._prepare_history(older + recent, "turn-8")

    assert prepared == recent
    assert event.data["error"] == "ContextOverflow"
    assert "history" not in event.data
    assert model_server.chats[-1].turn == "turn-8"
