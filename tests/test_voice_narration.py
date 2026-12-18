"""Speech-only rendering and grounding independent of the microphone/model."""

import asyncio
import time

import numpy as np
import pytest

from assistant.api.speech import Speech
from assistant.voice import tts


def render(events, *, request="", expressive=True):
    events = list(events)
    spoken = Speech(
        time.monotonic(), tts.TTSConfig(expressive=expressive), request=request
    )
    for index, (event, data) in enumerate(events):
        spoken.hear(event, data, index + 1)
    spoken.hear("done", {}, len(events) + 1)
    return list(spoken.speaker._queue)


def delta(text):
    return "delta", {"text": text}


@pytest.mark.parametrize(
    "question, cue",
    [
        ("Laugh.", "laugh"),
        ("Hey Splash, can you laugh a little?", "laugh"),
        ("Give a little chuckle", "chuckle"),
        ("Please give me a giggle.", "giggle"),
        ("Can you sigh for me?", "sigh"),
        ("Say that with a laugh.", "laugh"),
    ],
)
def test_direct_requests_for_an_expression_get_one_local_cue(question, cue):
    text = "That was a good one. You got me."
    items = render(map(delta, text), request=question)
    assert items == [f"<{cue}> That was a good one.", "You got me."]


def test_one_automatic_chuckle_after_the_punchline():
    line = "Where do cows go on Friday? The moo-vies. That's my best one."
    assert render([delta(line)], request="Tell a joke.") == [
        "Where do cows go on Friday?",
        "The moo-vies. <chuckle>",
        "That's my best one.",
    ]


@pytest.mark.parametrize(
    "question",
    [
        "Please don't laugh.",
        "My sister died yesterday.",
        "Don't joke about this.",
        "I'm upset.",
        "How do I make a baby laugh?",
    ],
)
def test_sensitive_subjects_or_casual_mentions_do_not_request_a_laugh(question):
    assert render([delta("Right. I'm listening.")], request=question) == [
        "Right.",
        "I'm listening.",
    ]


def test_quoted_tags_never_control_the_speaker_or_leak_to_the_caption(monkeypatch):
    made = []

    def synthesize(text, config, tail):
        made.append(text)
        yield 24000, np.full(200, 300, dtype=np.int16)

    monkeypatch.setattr(tts, "available", lambda: True)
    monkeypatch.setattr(tts, "_stream_one", synthesize)
    speech = Speech(time.monotonic(), tts.DEFAULT_TTS, request="Can you laugh?")
    speech.hear("delta", {"text": "Ha ha! <shout> You got me."}, 1)
    speech.hear("done", {}, 2)

    async def drain():
        return [item["text"] async for item in speech.read()]

    captions = asyncio.run(drain())
    assert made == ["<laugh>", "You got me."]
    assert all("<" not in item for item in captions)


def test_cues_can_be_disabled_without_altering_the_reply():
    assert render(
        [delta("That's funny.")], request="Please laugh.", expressive=False
    ) == ["That's funny."]
    assert render([delta("Ha ha! Good one.")], request="Hi!", expressive=False) == [
        "Ha ha!",
        "Good one.",
    ]


def test_no_chuckle_from_a_tool_result():
    assert render(
        [("tool_call", {"name": "list_events"}), delta("Haha! A birthday lunch.")],
        request="Look up a joke.",
    ) == ["Haha!", "A birthday lunch."]


def test_long_list_and_links_remain_on_the_screen():
    raw = "Try [this](https://example.org/one/two).\n- Apples\n- Pears\n- Bananas\n- Oranges\n- Mangoes"
    short = " ".join(render(map(delta, raw)))
    assert "example" not in short and "Try this." in short
    assert "Apples" in short and "Bananas" in short
    assert "Oranges" not in short and "Mangoes" not in short
    assert short.count("The rest is in the chat.") == 1
    full = " ".join(render(map(delta, raw), request="Read that whole list to me."))
    assert "Mangoes" in full and "example" not in full


def test_an_open_markdown_fence_is_silent_until_after_its_close():
    text = "This is the command.\n```\nword one. word two.\n```\nHere's why."
    items = render(map(delta, text))
    assert all("word" not in item for item in items)
    assert any("Here's why" in item for item in items)


def test_silence_until_a_verified_receipt_then_no_duplicate():
    speech = Speech(time.monotonic(), tts.DEFAULT_TTS, request="Set a reminder")
    speech.hear("delta", {"text": "Done. I've added the reminder."}, 2)
    speech.hear("tool_call", {"name": "add_reminder"}, 3)
    assert not speech.speaker._queue
    speech.hear("outcome", {"outcome": "done"}, 4)
    speech.hear("done", {"spoken": "Reminder added: cat food, 17:00."}, 5)
    speech.hear("done", {"spoken": "Reminder added: cat food, 17:00."}, 5)
    assert list(speech.speaker._queue) == ["Reminder added: cat food, 5 p.m."]


def test_an_unsupported_claim_doesnt_play_before_a_pending_decision():
    items = render(
        [
            delta("The appointment has been scheduled."),
            ("decision", {"title": "Add this event?"}),
        ],
        request="Schedule a call tomorrow.",
    )
    assert items == ["Add this event?"]


@pytest.mark.parametrize(
    "outcome,expected",
    [("failed", "I couldn't make that change."), ("declined", "I left it as it was.")],
)
@pytest.mark.parametrize(
    "claim",
    [
        "Done.",
        "Your appointment has been cancelled.",
        "Your message has been sent.",
        "Your reminder is scheduled for noon.",
        "That's all set.",
    ],
)
def test_a_failed_or_declined_change_never_speaks_a_success_receipt(
    outcome, expected, claim
):
    items = render(
        [
            ("outcome", {"outcome": outcome}),
            delta(claim),
            ("done", {"spoken": "Reminder added."}),
        ]
    )
    assert items == [expected]


def test_cancelling_a_continuation_drops_an_unheard_outcome():
    assert not render(
        [
            ("outcome", {"outcome": "done"}),
            ("done", {"stopped": "cancelled", "spoken": "Added."}),
        ]
    )


@pytest.mark.parametrize(
    "question,style",
    [
        ("Whisper this to me.", "whispering"),
        ("Can you sound excited?", "excited"),
        ("Please read this in a calm voice.", "calm"),
        ("They asked for a whisper.", "warm"),
    ],
)
def test_explicit_delivery_is_per_turn(question, style):
    config = tts.DEFAULT_TTS
    speech = Speech(time.monotonic(), config, request=question)
    assert speech.speaker._config.style == style
    assert config.style == "warm"


def test_a_user_declining_extra_expression_keeps_their_style():
    config = tts.TTSConfig(style="serious", expressive=False)
    speech = Speech(time.monotonic(), config, request="Sound excited!")
    assert speech.speaker._config == config


def test_only_the_start_of_the_first_chunk_is_trimmed(monkeypatch):
    import base64

    def synthesize(text, config, tail):
        # A quiet decoder startup, then a soft onset and speech.
        yield 24000, np.repeat(np.array([15, 225, 3000], np.int16), [6000, 480, 5040])
        yield 24000, np.full(11520, 12, np.int16)

    monkeypatch.setattr(tts, "available", lambda: True)
    monkeypatch.setattr(tts, "_stream_one", synthesize)
    spoken = Speech(time.monotonic(), tts.DEFAULT_TTS, request="Hi")
    spoken.hear("delta", {"text": "Hi!"}, 1)
    spoken.hear("done", {}, 2)

    async def drain():
        return [item async for item in spoken.read()]

    first, second = asyncio.run(drain())
    assert first["audio_ms"] == 340
    samples = np.frombuffer(base64.b64decode(first["pcm"]), dtype="<i2")
    assert (samples == 225).sum() == 480
    assert second["audio_ms"] == 480
