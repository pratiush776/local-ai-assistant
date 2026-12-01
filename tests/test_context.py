from fake_model_server import reply

from assistant.context.budget import estimate_tokens, messages_to_text
from assistant.context.summary import summarize_history
from assistant.models import gateway


def test_estimate_tokens():
    assert estimate_tokens("abcdefgh") == 2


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
    from assistant.context import budget

    assert budget.PACKING_WINDOW == 8192 and budget.SUMMARY_TOKEN_RESERVE == 256
    assert budget.PACKING_WINDOW < gateway.DEFAULT_WINDOW
