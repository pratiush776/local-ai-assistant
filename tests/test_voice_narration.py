"""Speech-only rendering and grounding independent of the microphone/model."""

import asyncio
import random
import time

import numpy as np
import pytest

from assistant.api.narration import performance
from assistant.api.speech import Speech
from assistant.voice import pocket, tts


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


@pytest.mark.parametrize(
    "question,cue",
    [
        ("Can you gasp?", "gasp"),
        ("Please take a breath.", "breath"),
        ("Can you take a deep breath?", "heavy breath"),
        ("Please exhale.", "exhales"),
        ("Clear your throat for me.", "throat-clearing"),
        ("Can you sneeze?", "sneeze"),
        ("Give me a little snicker.", "snicker"),
        ("Can you groan?", "groan"),
    ],
)
def test_gestures_reach_libra_as_one_supported_event(question, cue):
    text = performance(question, tts.DEFAULT_TTS)
    assert text and "<" not in text
    assert f"<{cue}>" in tts.KNOWN_TAGS
    delivery = {
        "throat-clearing": "<cough>",
        "gasp": "<gasp> Oh!",
        "sneeze": "<sneeze> Achoo!",
    }
    assert render(map(delta, text), request=question) == [delivery.get(cue, f"<{cue}>")]


def test_a_request_for_humour_isnt_a_request_to_play_a_sound():
    question = "Can you make me laugh?"
    assert performance(question, tts.DEFAULT_TTS) is None
    assert render(
        [delta("Why don't skeletons fight? They lack the guts.")], request=question
    ) == ["Why don't skeletons fight?", "They lack the guts. <chuckle>"]


@pytest.mark.parametrize(
    "question,answer,cue",
    [
        ("I got the job!", "Congratulations!", "gasp"),
        ("I’m so relieved!", "Me too.", "phew"),
        ("Haha, you got me!", "You nearly had me.", "laugh"),
        ("That cracked me up!", "I thought so too.", "chuckle"),
    ],
)
def test_conversational_cues_keep_the_chosen_speaker_style_and_pace(
    question, answer, cue
):
    config = tts.TTSConfig(voice="omar", style="calm", pace="fast")
    speech = Speech(time.monotonic(), config, request=question)
    for i, ch in enumerate(answer + " Tell me more."):
        speech.hear(*delta(ch), i + 1)
    speech.hear("done", {}, i + 2)
    assert list(speech.speaker._queue) == [f"<{cue}> {answer}", "Tell me more."]
    assert speech.speaker._config == config
    assert render([delta(answer)], request=question, expressive=False) == [answer]


@pytest.mark.parametrize(
    "question",
    [
        "Haha, please don't laugh.",
        "I got the job, but I'm upset.",
        "My email says I got the job!",
        "What's the word for <gasp>?",
        "Haha, send a reminder to Pat.",
        "My friend said to clear your throat.",
    ],
)
def test_neither_context_nor_quoted_text_can_request_a_performance(question):
    assert performance(question, tts.DEFAULT_TTS) is None
    assert render([delta("I'm listening.")], request=question) == ["I'm listening."]


def test_a_tool_or_a_sensitive_answer_cancels_even_a_strong_reaction():
    answer = "Your message says <laugh> hello."
    items = render(
        [("tool_call", {"name": "list_mail"}), delta(answer)], request="I got the job!"
    )
    assert items == ["Your message says hello."]
    assert render([delta("I'm sorry.")], request="Haha.") == ["I'm sorry."]


def test_spontaneous_interjections_are_voiced_once_without_stage_directions():
    for answer, event in [("Haha, good one.", "chuckle"), ("Phew, good one.", "phew")]:
        assert render(map(delta, answer), request="I beat you by a point.") == [
            f"<{event}> good one."
        ]
    assert render(
        [delta("Why can't you trust stairs? They’re up to something.")],
        request="Tell a joke.",
    ) == ["Why can't you trust stairs?", "They’re up to something. <chuckle>"]
    assert render([delta("I can't tell that joke.")], request="Tell a joke.") == [
        "I can't tell that joke."
    ]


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
    assert made == ["<laugh> Ha ha!", "You got me."]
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


@pytest.mark.parametrize(
    "request_text", ["Which fruit?", "Read that whole list to me."]
)
def test_read_all_list_items_and_the_following_sentence(request_text):
    raw = "Try [this](https://example.org/one/two).\n- Apples\n- Pears\n- Bananas\n- Oranges\n- Mangoes\nEnjoy!"
    expected = [
        "Try this.",
        "Apples.",
        "Pears.",
        "Bananas.",
        "Oranges.",
        "Mangoes.",
        "Enjoy!",
    ]
    assert render(map(delta, raw), request=request_text) == expected
    assert render([delta(raw)], request=request_text) == expected


def test_ordinary_replies_keep_every_sentence_and_long_passages():
    long = "Here are " + "some words without a pause " * 25 + "and the last word."
    raw = long + " Two. Three. Four. Five. Six. Seven. " + long
    assert " ".join(render(map(delta, raw), request="Explain it.")) == raw


def items(count, mark="-"):
    return [f"{mark.replace('1', str(n))} Item{n}" for n in range(1, count + 1)]


def in_pieces(raw, seed):
    rng = random.Random(seed)
    at = 0
    while at < len(raw):
        size = rng.randint(1, 5)
        yield delta(raw[at : at + size])
        at += size


THREE = "Item1. Item2. Item3."
FIVE = f"{THREE} Item4. Item5."
SIX = f"{THREE} And three more, on your screen."
TWENTY = f"{THREE} And 17 more, on your screen."


@pytest.mark.parametrize(
    "raw, heard",
    [
        (items(3), THREE[:-1]),
        (items(4), f"{THREE} Item4"),
        (items(5), FIVE[:-1]),
        (items(6), SIX),
        (items(20), TWENTY),
        (items(30), f"{THREE} And 27 more, on your screen."),
        (["Here you go.", *items(6), "Enjoy!"], f"Here you go. {SIX} Enjoy!"),
        (["Here you go.", *items(5), "", "Enjoy!"], f"Here you go. {FIVE} Enjoy!"),
        ([*items(6), "Then:", *items(3), "Bye."], f"{SIX} Then: {THREE} Bye."),
        (["# Monday", *items(6), "## Tuesday", *items(3)], f"{SIX} {THREE[:-1]}"),
        # an item's own lines are read with it, and are no items
        (
            ["- Item1", "  - half", "  - whole", *items(6)[1:]],
            f"Item1. half. whole. {SIX.removeprefix('Item1. ')}",
        ),
        ([*items(6)[:5], "", items(6)[5], "", "Enjoy!"], f"{SIX} Enjoy!"),
        (
            [
                "| Name | Time |",
                "|---|---|",
                *(f"| Item{n} | {n} PM |" for n in range(1, 8)),
            ],
            "Item1, 1 PM. Item2, 2 PM. Item3, 3 PM. And four more, on your screen.",
        ),
        (["| Item1 |", "| Item2 |", "Bye."], "Item1. Item2. Bye."),
        (
            ["5 people came.", "2026 was good.", "1.5 liters."],
            "5 people came. 2026 was good. 1.5 liters.",
        ),
        (["**Bold** words.", "- one", "---", "Bye."], "Bold words. one. Bye."),
    ],
)
def test_of_a_long_list_the_voice_says_the_start_and_how_many_are_left(raw, heard):
    raw = "\n".join(raw)
    assert " ".join(render([delta(raw)])) == heard
    for seed in range(40):
        assert " ".join(render(in_pieces(raw, seed))) == heard, seed


@pytest.mark.parametrize("count", [3, 5, 6, 20])
def test_a_numbered_list_is_shortened_as_a_bulleted_one_is(count):
    raw = "\n".join([*items(count, "1."), "Enjoy!"])
    heard = render([delta(raw)])
    said = [f"{n}, Item{n}." for n in range(1, (count if count < 6 else 3) + 1)]
    left = {
        6: ["And three more, on your screen."],
        20: ["And 17 more, on your screen."],
    }
    assert heard == [*said, *left.get(count, []), "Enjoy!"]
    for seed in range(20):
        assert render(in_pieces(raw, seed)) == heard, seed


def test_an_item_is_said_once_the_next_line_has_begun():
    speech = Speech(time.monotonic(), tts.DEFAULT_TTS, request="My list, please.")

    def heard(text):
        speech.hear("delta", {"text": text}, 1)
        return list(speech.speaker._queue)

    assert heard("- Item1\n- Item2\n- Item3\n") == ["Item1.", "Item2."]
    assert heard("- ") == ["Item1.", "Item2.", "Item3."]
    # past the third nothing is said until the list has ended
    assert heard("Item4\n- Item5\n- Item6\n") == ["Item1.", "Item2.", "Item3."]
    assert heard("En")[3:] == ["And three more, on your screen."]


def test_a_list_cut_by_a_step_of_the_turn_says_what_there_was():
    events = [delta("\n".join(items(6))), ("tool_call", {"name": "find"}), delta("So.")]
    assert " ".join(render(events)) == f"{SIX} So."


def test_streamed_table_keeps_all_cells_and_following_text():
    raw = "First.\n| Item | Time |\n|---|---|\n| Test? Yes | 2 PM |\n| Docs | 4 PM |\nLast."
    expected = "First. Test? Yes, 2 PM. Docs, 4 PM. Last."
    assert " ".join(render([delta(raw)])) == expected
    assert " ".join(render(map(delta, raw))) == expected


def test_alba_splits_long_phrases_without_losing_words():
    text = " ".join(f"word{i}" for i in range(151))
    pieces = list(pocket._phrases(text, lambda s: [s.split()]))
    assert all(len(piece.split()) <= 46 for piece in pieces)
    assert " ".join(pieces) == text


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
    receipt = "Reminder added: cat food, 17:00."
    speech.hear("outcome", {"outcome": "done", "spoken": receipt}, 4)
    assert list(speech.speaker._queue) == ["Reminder added."]
    speech.hear("done", {}, 5)
    speech.hear("done", {}, 5)
    assert list(speech.speaker._queue) == ["Reminder added."]


def test_a_sentence_that_repeats_the_receipt_is_left_out_to_its_end():
    text = "Saved — Nora's birthday, March 3rd. Want me to remind you the week before?"
    items = render(
        [
            ("outcome", {"outcome": "done", "spoken": "Added to People."}),
            *map(delta, text),
        ],
        request="My friend Nora's birthday is on March 3rd, remember that.",
    )
    assert items == ["Added to People.", "Want me to remind you the week before?"]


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
        ]
    )
    assert items == [expected]


def test_cancelling_a_continuation_drops_an_unheard_outcome():
    assert not render(
        [
            ("outcome", {"outcome": "done", "spoken": "Added."}),
            ("done", {"stopped": "cancelled"}),
        ]
    )


@pytest.mark.parametrize(
    "question,style",
    [
        ("Whisper this to me.", "whispering"),
        ("Can you sound excited?", "excited"),
        ("Please read this in a calm voice.", "calm"),
        ("They asked for a whisper.", "warm"),
        ("Please read it in a wry voice.", "wry"),
        ("Read this in a tender tone.", "tender"),
    ],
)
def test_explicit_delivery_is_per_turn(question, style):
    config = tts.DEFAULT_TTS
    speech = Speech(time.monotonic(), config, request=question)
    assert speech.speaker._config.style == style
    assert config.style == "warm"


@pytest.mark.parametrize(
    "question,style",
    [
        ("I got the job!", "excited"),
        ("Guess what? We won!", "excited"),
        ("I feel really anxious about tomorrow.", "calm"),
        ("That's hilarious!", "cheerful"),
        ("Could you tell me a short joke?", "cheerful"),
        ("Hey, Splash, tell me a knock-knock joke.", "cheerful"),
        ("Tell me if this joke is offensive.", "warm"),
        ("My friend said to tell a joke.", "warm"),
        ("Explain the joke in this poem.", "warm"),
        ("Please don't joke about this.", "warm"),
        ("What is on my calendar?", "warm"),
        ("I got the job but feel sad.", "warm"),
    ],
)
def test_nina_varies_delivery_for_this_request_only(question, style):
    speech = Speech(time.monotonic(), tts.DEFAULT_TTS, request=question)
    assert speech.speaker._config.style == style
    assert tts.DEFAULT_TTS.style == "warm"


def test_one_line_humour_and_shared_laughter_get_a_cue_only_in_voice():
    line = "A pizza joke would be too cheesy."
    assert render([delta(line)], request="Tell me a pun.") == [line, "<chuckle> Heh!"]
    assert render([delta("I thought so too.")], request="That is hilarious!") == [
        "<chuckle> I thought so too."
    ]
    for request in ["Explain the joke.", "That's funny but I'm upset.", "Don’t laugh."]:
        assert render([delta(line)], request=request) == [line]
    assert render([delta(line)], request="Tell me a joke.", expressive=False) == [line]


def test_automatic_tone_leaves_alba_and_custom_styles_alone():
    for config in [tts.TTSConfig(voice="pocket-alba"), tts.TTSConfig(style="calm")]:
        speech = Speech(time.monotonic(), config, request="We won!")
        assert speech.speaker._config == config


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
