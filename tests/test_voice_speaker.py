"""The voice module's push-style speech-out contract (`Speaker` / `speak`), tested with the
synthesizer stubbed — no models load. Pins the sentence split, the lead/tail silence, the
pieces of a sentence, and the laziness and cancellation the live interrupt relies on."""

import re

import numpy as np
import pytest

from assistant import voice

SR = 24000
LEAD = int(SR * voice.speaker.LEAD_SILENCE_S)
TAIL = int(SR * voice.speaker.TAIL_SILENCE_S)
BODY = 100  # fixed stub length per sentence (one piece)


@pytest.fixture(autouse=True)
def engine_installed(monkeypatch):
    """`chunks` speaks only where the engine is installed. The synthesizer is stubbed
    here, so the tests run where it is not (the default install, CI)."""
    monkeypatch.setattr(voice.tts, "available", lambda: True)


@pytest.fixture
def synth_calls(monkeypatch):
    """Each sentence is one piece of `BODY` samples of 1; the sentence is noted when its
    synthesis starts (the first pull)."""
    calls = []

    def fake_stream(sentence, config, tail_s):
        calls.append(sentence)
        if "BOOM" in sentence:
            raise RuntimeError("synth failed")
        yield SR, np.full(BODY, 1, dtype="<i2")

    monkeypatch.setattr(voice.tts, "_stream_one", fake_stream)
    return calls


def said(chunks):
    """The sentences spoken: the text of each sentence's first piece."""
    return [c.text for c in chunks if c.text]


class Pieces:
    """A sentence's synthesis, faked: yields `pieces` (sample values) one per pull, noting
    each pull and whether the stream was closed."""

    def __init__(self, monkeypatch, pieces=(1, 2, 3)):
        self.values = pieces
        self.pulled: list[tuple[str, int]] = []
        self.closed: list[str] = []
        monkeypatch.setattr(voice.tts, "_stream_one", self.stream)

    def stream(self, sentence, config, tail_s):
        try:
            for value in self.values:
                self.pulled.append((sentence, value))
                yield SR, np.full(BODY, value, dtype="<i2")
        finally:
            self.closed.append(sentence)


def test_lead_on_first_tail_after_last_bare_middle(synth_calls):
    out = list(voice.speak("One here. Two here. Three ends it."))
    assert [c.text for c in out] == ["One here.", "Two here.", "Three ends it.", ""]
    assert (out[0].pcm[:LEAD] == 0).all() and out[0].pcm[LEAD] != 0  # lead then content
    assert len(out[0].pcm) == LEAD + BODY
    assert out[1].pcm.shape[0] == BODY  # middle: no padding
    assert out[2].pcm.shape[0] == BODY
    assert (out[-1].pcm == 0).all() and len(out[-1].pcm) == TAIL  # the tail follows


def test_single_sentence_has_both_lead_and_tail(synth_calls):
    chunk, tail = list(voice.speak("Only one sentence here."))
    assert len(chunk.pcm) == LEAD + BODY
    assert len(tail.pcm) == TAIL and tail.text == ""


def test_a_sentence_is_spoken_as_its_pieces_in_order(monkeypatch):
    pieces = Pieces(monkeypatch)
    out = list(voice.speak("One here. Two here."))
    # the sentence rides its first piece; the lead only the very first, the tail its own
    assert [c.text for c in out] == ["One here.", "", "", "Two here.", "", "", ""]
    assert [int(c.pcm[-1]) for c in out[:-1]] == [1, 2, 3, 1, 2, 3]
    assert len(out[0].pcm) == LEAD + BODY
    assert [len(c.pcm) for c in out[1:-1]] == [BODY] * 5
    assert len(out[-1].pcm) == TAIL
    assert all(c.duration_s == pytest.approx(len(c.pcm) / SR) for c in out)
    assert pieces.closed == ["One here.", "Two here."]


def test_an_empty_piece_is_not_a_chunk(monkeypatch):
    def stream(sentence, config, tail_s):
        yield SR, np.zeros(0, dtype="<i2")  # silence held back
        yield SR, np.full(BODY, 4, dtype="<i2")

    monkeypatch.setattr(voice.tts, "_stream_one", stream)
    speaker = voice.Speaker(lead_silence_s=0, tail_silence_s=0)
    speaker.feed("Held then said.")
    speaker.end()
    (chunk,) = list(speaker.chunks())
    assert chunk.text == "Held then said." and chunk.pcm.tolist() == [4] * BODY


def test_cancel_between_pieces_closes_the_synthesis(monkeypatch):
    pieces = Pieces(monkeypatch)
    speaker = voice.Speaker()
    speaker.feed("One here. Two here.")
    speaker.end()
    chunks = speaker.chunks()

    first = next(chunks)
    speaker.cancel()  # the answer is interrupted between two pieces

    assert first.text == "One here."
    assert list(chunks) == []
    assert pieces.pulled == [("One here.", 1)]  # nothing more was made
    assert pieces.closed == ["One here."]


def test_a_consumer_that_goes_away_closes_the_synthesis(monkeypatch):
    pieces = Pieces(monkeypatch)
    speaker = voice.Speaker()
    speaker.feed("One here.")
    speaker.end()
    chunks = speaker.chunks()

    next(chunks)
    chunks.close()

    assert pieces.pulled == [("One here.", 1)]
    assert pieces.closed == ["One here."]


def test_each_piece_is_pulled_on_the_mlx_worker(monkeypatch):
    import threading

    threads = []

    def stream(sentence, config, tail_s):
        for _ in range(2):
            threads.append(threading.current_thread().name)
            yield SR, np.full(BODY, 1, dtype="<i2")

    monkeypatch.setattr(voice.tts, "_stream_one", stream)
    list(voice.speak("One here."))
    assert len(threads) == 2
    assert all(name.startswith("mlx") for name in threads)


def test_a_synth_that_fails_mid_sentence_ends_after_its_pieces(monkeypatch):
    def stream(sentence, config, tail_s):
        yield SR, np.full(BODY, 1, dtype="<i2")
        raise RuntimeError("synth failed")

    monkeypatch.setattr(voice.tts, "_stream_one", stream)
    out = list(voice.speak("One here. Two here."))
    assert [c.text for c in out] == ["One here."]  # no more, and no tail


def test_empty_and_none_speak_nothing(synth_calls):
    assert list(voice.speak("")) == []
    assert list(voice.speak(None)) == []
    assert synth_calls == []


def test_a_failed_synth_ends_the_stream_after_prior_chunks(synth_calls):
    out = list(voice.speak("Good first one. BOOM this fails. Never reached here."))
    assert len(out) == 1 and out[0].text == "Good first one."


def test_chunk_carries_sentence_text_and_duration(synth_calls):
    chunk, _tail = list(voice.speak("Hello there."))
    assert chunk.text == "Hello there."
    assert chunk.sample_rate == SR
    assert chunk.duration_s == pytest.approx(len(chunk.pcm) / SR)


def test_synthesis_is_lazy_one_per_pull(synth_calls):
    speaker = voice.Speaker()
    speaker.feed("One here. Two here. Three here.")
    speaker.end()
    gen = speaker.chunks()
    next(gen)  # pull exactly one
    gen.close()
    assert synth_calls == ["One here."]  # the others were never synthesized


def test_cancel_drops_the_queue(synth_calls):
    speaker = voice.Speaker()
    speaker.feed("A one. B two. C three.")
    speaker.end()
    speaker.cancel()
    assert list(speaker.chunks()) == []
    assert synth_calls == []


def test_cancel_during_synth_drops_the_in_flight_piece(monkeypatch):
    # A cancel that lands WHILE a piece is being synthesized (another thread interrupts the
    # answer) must drop that piece, not emit it — else the late chunk reaches the player
    # after it was cleared and restarts the stale answer.
    speaker = voice.Speaker()

    def synth_then_cancel(sentence, config, tail_s):
        speaker.cancel()  # interrupted mid-synth
        yield SR, np.full(BODY, 1, dtype="<i2")

    monkeypatch.setattr(voice.tts, "_stream_one", synth_then_cancel)
    speaker.feed("One here. Two here.")
    speaker.end()
    assert list(speaker.chunks()) == []  # the in-flight chunk is not yielded


def test_abbreviations_do_not_split_a_sentence(synth_calls):
    out = said(voice.speak("Meet at 5 p.m. with Dr. Lee today. Done."))
    assert out == ["Meet at 5 p.m. with Dr. Lee today.", "Done."]


# ---------- streaming feed (S4): sentences released as they arrive ----------

_STREAM_ANSWERS = [
    "Done! I set it for 2026-12-03 at 17:00 with Dr. Lee. Here's a note, see file.md for more. Ready, now.",
    "Your meeting is at 5 p.m. with Dr. Lee. The reunion is 2026-06-10 at 13:00. That's e.g. the third one. Done.",
    "Hello there. How are you doing today? I am fine, thanks for asking. Goodbye for now.",
    "A single sentence with no trailing period",
    "I moved it to 2:10 PM. The studio opens from 9:45 AM to 10:25 AM.",
    "I moved it to 12:05 p.m. The train leaves at 17:06.",
    "The class runs from 2:15 to 3:20 PM. The train leaves at 17:00.",
]


def test_feed_releases_complete_sentences_before_end(synth_calls):
    sp = voice.Speaker()
    sp.feed("One here. Two here.")  # "One here." is complete; "Two here." is held
    assert list(sp._queue) == ["One here."]
    sp.feed(" Three here.")  # now "Two here." is complete too
    assert list(sp._queue) == ["One here.", "Two here."]
    sp.end()  # the held final sentence is released
    assert list(sp._queue) == ["One here.", "Two here.", "Three here."]


def test_streamed_split_matches_the_one_shot_oracle_for_random_chunkings(synth_calls):
    import random

    rng = random.Random(0)
    for full in _STREAM_ANSWERS:
        oracle = voice.sentences(voice.clean_for_speech(full))
        for _ in range(25):
            sp = voice.Speaker()
            i = 0
            while i < len(full):
                step = rng.randint(1, 6)
                sp.feed(full[i : i + step])
                i += step
            sp.end()
            got = said(sp.chunks())
            assert got == oracle, f"{full!r}: {got} != {oracle}"


def test_clean_for_speech_is_idempotent():
    # The streamed path re-cleans the whole answer-so-far on each feed, so cleaning text
    # that is already shaped must not change it again.
    for s in _STREAM_ANSWERS + [
        "**Done!** <laugh> see `x.md` and https://x.com/y now."
    ]:
        once = voice.clean_for_speech(s)
        assert voice.clean_for_speech(once) == once


# ---------- flush: a segment boundary at a tool call (S5 #3) ----------


def test_flush_releases_the_held_sentence_and_starts_a_new_segment(synth_calls):
    sp = voice.Speaker()
    sp.feed("Let me check that.")  # one sentence, held as the ambiguous last
    assert list(sp._queue) == []
    sp.flush()  # a tool call: the lead-in is complete, release it now
    assert list(sp._queue) == ["Let me check that."]
    sp.feed("You have a review. It's at two.")  # a fresh segment after the result
    sp.end()
    assert said(sp.chunks()) == [
        "Let me check that.",
        "You have a review.",
        "It's at two.",
    ]


def test_flush_of_an_unpunctuated_lead_in_does_not_swallow_the_next(synth_calls):
    # The bug the advisor caught: releasing by index over the whole text would merge the
    # lead-in with the first post-tool sentence and drop it.
    sp = voice.Speaker()
    sp.feed("Let me check")  # no terminal punctuation
    sp.flush()
    sp.feed(" You have a review. It's at two.")
    sp.end()
    out = said(sp.chunks())
    assert out[0] == "Let me check"  # spoken as its own segment
    assert "You have a review." in out  # the first post-tool sentence is NOT swallowed


def test_flush_with_no_separator_between_segments(synth_calls):
    # The lead-in and the post-tool text come from separate model calls, maybe no space.
    sp = voice.Speaker()
    sp.feed("Checking that.")
    sp.flush()
    sp.feed("You have a review.")  # no leading space, yet must not merge
    sp.end()
    assert said(sp.chunks()) == ["Checking that.", "You have a review."]


def test_flush_after_end_is_a_noop(synth_calls):
    sp = voice.Speaker()
    sp.feed("Done.")
    sp.end()
    sp.flush()  # no crash, no change
    assert said(sp.chunks()) == ["Done."]


def test_streamed_split_with_a_flush_matches_the_oracle_per_segment(synth_calls):
    import random

    rng = random.Random(1)
    segments = [
        "Let me check that for you.",
        "You have a 2 p.m. review with Dr. Lee. Done.",
    ]
    oracle = [
        s for seg in segments for s in voice.sentences(voice.clean_for_speech(seg))
    ]
    for _ in range(25):
        sp = voice.Speaker()
        for seg_i, seg in enumerate(segments):
            i = 0
            while i < len(seg):
                step = rng.randint(1, 6)
                sp.feed(seg[i : i + step])
                i += step
            if seg_i < len(segments) - 1:
                sp.flush()  # a tool call between the segments
        sp.end()
        assert said(sp.chunks()) == oracle


def test_a_segment_that_cleans_to_nothing_never_raises(synth_calls):
    # After a flush the first post-tool delta is a whole segment, and it may be whitespace or
    # an emoji that cleans to nothing. `_sentences` must return [] there, never pass None on.
    sp = voice.Speaker()
    sp.feed("\n")  # cleans to nothing
    sp.flush()
    sp.feed("Hi.")
    sp.flush()
    sp.feed(" ")  # whitespace-only
    sp.feed("😀")  # emoji-only
    sp.flush()
    sp.end()
    assert said(sp.chunks()) == ["Hi."]  # only the real sentence survives


# ---------- the opening clause: released before its sentence ends ----------

LONG = "Otters are playful animals that live in rivers, and they hold hands."
CLAUSE = "Otters are playful animals that live in rivers,"


def released(text, steps=None):
    """The items a Speaker releases for `text`, fed whole or in chunks of `steps`."""
    sp = voice.Speaker()
    if steps is None:
        sp.feed(text)
    else:
        i = 0
        for step in steps:
            sp.feed(text[i : i + step])
            i += step
        sp.feed(text[i:])
    sp.end()
    return list(sp._queue)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "One event tomorrow morning: **Piano lesson**, 9:45–10:25 AM, Studio.",
            "One event tomorrow morning: Piano lesson, 9:45 to 10:25 AM, Studio.",
        ),
        (
            "The studio appointment runs from 11:35 AM – 1:05 PM.",
            "The studio appointment runs from 11:35 AM to one oh five PM.",
        ),
    ],
)
def test_speaker_keeps_both_ends_of_clock_ranges(text, expected):
    assert " ".join(released(text)) == expected
    assert " ".join(released(text, [1] * (len(text) - 1))) == expected


def test_a_long_sentence_releases_its_opening_clause_before_it_ends():
    sp = voice.Speaker()
    sp.feed("Otters are playful animals that live in rivers,")
    assert list(sp._queue) == []  # what follows the mark has not come yet
    sp.feed(" ")
    assert list(sp._queue) == []
    sp.feed("and they")
    assert list(sp._queue) == [CLAUSE]  # before the sentence is written
    sp.feed(" hold hands.")
    assert list(sp._queue) == [CLAUSE]  # the rest is held as any last sentence is
    sp.end()
    assert list(sp._queue) == [CLAUSE, "and they hold hands."]


@pytest.mark.parametrize(
    ("text", "mark"),
    [
        ("Here is what I found in your inbox; two emails are new.", ";"),
        ("There is one thing to know first: otters sleep holding hands.", ":"),
        ("Well, the thing about otters is — they are very cute.", ","),
        ("The thing about otters is that – they are very cute.", "–"),
        ("The thing about otters is that - they are very cute.", "-"),
    ],
)
def test_each_clause_mark_ends_an_opening(text, mark):
    first, rest = released(text)
    assert first.endswith(mark)  # the mark's own punctuation stays on the clause
    assert len(first) <= voice.speaker.OPENING_WITHIN
    assert f"{first} {rest}" == voice.clean_for_speech(text)


@pytest.mark.parametrize(
    "text",
    [
        "Sure, I can do that.",  # "Sure": under the characters and the words
        "Extraordinarily, it worked.",  # 15 characters, but one word
        "Oh yes, that one.",  # three words, but under the characters
    ],
)
def test_an_opening_under_the_minimum_is_not_cut(text):
    assert released(text) == [text]
    assert released(text + " Then we go.") == [text, "Then we go."]


def test_the_opening_is_15_characters_and_3_words_at_least():
    assert (
        voice.speaker.OPENING_MIN_CHARS == 15 and voice.speaker.OPENING_MIN_WORDS == 3
    )
    just = "Yes, the otters, they are fine."  # "Yes, the otters" is 15, 3 words
    assert released(just) == ["Yes, the otters,", "they are fine."]
    under = "Yes, the otter, it is fine."  # "Yes, the otter" is 14
    assert released(under) == [under]


# Its comma is the 94th character.
PAST_WINDOW = (
    "This sentence goes on and on for quite a long while without any pause at all"
    " until right here, where it finally ends."
)


def test_a_mark_past_the_window_is_not_cut():
    assert PAST_WINDOW.index(",") + 1 > voice.speaker.OPENING_WITHIN
    assert released(PAST_WINDOW) == [PAST_WINDOW]


def test_a_mark_at_the_90th_character_is_still_cut():
    head = "word " * 17 + "abcd"  # the mark after it is the 90th character
    assert released(head + ", and the rest.") == [head + ",", "and the rest."]
    longer = head + "e"
    assert released(longer + ", and the rest.") == [longer + ", and the rest."]


def test_a_comma_between_digits_is_not_a_mark():
    assert released("We counted 1,000 otters in the river today.") == [
        "We counted 1,000 otters in the river today."
    ]
    assert released("We counted 1,000 otters in the river, then we left.") == [
        "We counted 1,000 otters in the river,",
        "then we left.",
    ]


def test_a_mark_inside_a_tag_is_not_a_mark():
    text = "Here we go <note, nothing here> and on and on and on, really."
    assert released(text) == ["Here we go and on and on and on,", "really."]
    # fed a character at a time: no cut while the tag may still close
    assert released(text, [1] * (len(text) - 1)) == released(text)


def test_when_the_sentence_ends_first_it_is_released_whole():
    text = "Sure, I can do that. Then, after a long day, we rest."
    assert released(text) == [
        "Sure, I can do that.",
        "Then, after a long day, we rest.",
    ]


def test_only_the_first_release_of_a_turn_is_ever_a_clause():
    later = "When they sleep at night in the water, they float together."
    assert released(f"{LONG} {later}") == [CLAUSE, "and they hold hands.", later]
    first = "First one here."
    assert released(f"{first} {later}") == [first, later]


def test_after_a_flush_released_something_no_clause_is_cut():
    sp = voice.Speaker()
    sp.feed("Let me check that.")
    sp.flush()
    sp.feed(LONG)
    sp.end()
    assert list(sp._queue) == ["Let me check that.", LONG]


def test_a_flush_of_nothing_leaves_the_opening_to_the_next_segment():
    sp = voice.Speaker()
    sp.feed("\n")  # cleans to nothing: nothing released
    sp.flush()
    sp.feed(LONG)
    sp.end()
    assert list(sp._queue) == [CLAUSE, "and they hold hands."]


def test_flush_end_and_cancel_after_a_cut():
    sp = voice.Speaker()
    sp.feed("Otters are playful animals that live in rivers, and they")
    sp.flush()  # a tool call: the rest is released as it stands
    assert list(sp._queue) == [CLAUSE, "and they"]
    sp.feed("You have a review.")
    sp.end()
    assert list(sp._queue) == [CLAUSE, "and they", "You have a review."]

    sp = voice.Speaker()
    sp.feed("Otters are playful animals that live in rivers, and they")
    sp.cancel()
    assert list(sp._queue) == []
    sp.feed(" hold hands.")
    sp.end()
    assert list(sp._queue) == []


def test_the_rest_of_a_cut_sentence_does_not_open_on_whitespace(synth_calls):
    sp = voice.Speaker()
    sp.feed("Here are three short facts about otters:\n1. First.")
    sp.end()
    assert said(sp.chunks()) == [
        "Here are three short facts about otters:",
        "1, First.",
    ]


def test_the_clause_and_the_rest_are_spoken_as_items_of_their_own(synth_calls):
    out = list(voice.speak(LONG))
    assert [c.text for c in out] == [CLAUSE, "and they hold hands.", ""]
    assert synth_calls == [CLAUSE, "and they hold hands."]


_CUT_ANSWERS = [
    LONG + " When they sleep at night in the water, they float together.",
    "Sure, I can do that. Then, after a long day, we rest.",
    "We counted 1,000 otters in the river, then we left. Done.",
    "Here we go <note, nothing here> and on and on and on, really. <laugh> Yes.",
    "**Your meeting** on 2026-12-03 at 17:00 with Dr. Lee, the dentist, is set. Done.",
    "Here are three short facts about otters:\n1. First.\n2. Second, and last.",
    "Otter facts:\n- Packing power: they carry stones.\n- They chatter.",
    "Well — the thing about otters is that they hold hands; so cute.",
    PAST_WINDOW,
] + _STREAM_ANSWERS


def test_random_chunkings_release_the_same_items_as_one_feed():
    import random

    rng = random.Random(2)
    for full in _CUT_ANSWERS:
        whole = released(full)
        assert released(full, [1] * (len(full) - 1)) == whole, full
        for _ in range(25):
            steps = [rng.randint(1, 6) for _ in range(len(full))]
            assert released(full, steps) == whole, full


def test_what_is_released_says_the_same_words_as_sentence_by_sentence():
    for full in _CUT_ANSWERS:
        oracle = voice.sentences(voice.clean_for_speech(full))
        assert " ".join(released(full)).split() == " ".join(oracle).split(), full


# ---------- lists read aloud, through the speaker ----------


@pytest.mark.parametrize(
    "text",
    [
        "1. Otters are the only aquatic mammal.\n2. They hold hands.",
        "Otter facts:\n- Packing power: they carry stones.\n- They chatter.",
        "Here are three short facts about otters:\n1. First.",
    ],
)
def test_a_list_is_released_without_numbers_or_colons_of_their_own(text):
    import random

    rng = random.Random(3)
    items = released(text)
    for _ in range(25):
        steps = [rng.randint(1, 6) for _ in range(len(text))]
        assert released(text, steps) == items
    assert not any(re.fullmatch(r"\d+[.)]?", item) for item in items)
    assert not any(":." in item or item.startswith("-") for item in items)


# ---------- the voice it speaks in ----------


def test_each_item_is_spoken_in_the_speakers_config(monkeypatch):
    configs = []

    def stream(sentence, config, tail_s):
        configs.append(config)
        yield SR, np.full(BODY, 1, dtype="<i2")

    monkeypatch.setattr(voice.tts, "_stream_one", stream)
    chosen = voice.TTSConfig(voice="omar", style="calm", pace="slow")
    sp = voice.Speaker(config=chosen)
    sp.feed("One here. Two here.")
    sp.end()
    list(sp.chunks())
    assert configs == [chosen, chosen]

    configs.clear()
    list(voice.speak("One here."))
    assert configs == [voice.tts.DEFAULT_TTS]


# ---------- the opening clause ends without a sentence's pause ----------


@pytest.fixture
def tails(monkeypatch):
    """Each item spoken, with the cap on its closing silence (`tail_s`)."""
    spoken = []

    def stream(sentence, config, tail_s):
        spoken.append((sentence, tail_s))
        yield SR, np.full(BODY, 1, dtype="<i2")

    monkeypatch.setattr(voice.tts, "_stream_one", stream)
    return spoken


def test_only_the_opening_clause_has_its_closing_silence_capped(tails):
    later = "When they sleep at night in the water, they float together."
    list(voice.speak(f"{LONG} {later}"))
    assert tails == [
        (CLAUSE, voice.speaker.OPENING_TAIL_S),
        ("and they hold hands.", None),
        (later, None),
    ]
    assert voice.speaker.OPENING_TAIL_S == 0.08


@pytest.mark.parametrize(
    "text",
    [
        "Sure, I can do that. Then, after a long day, we rest.",
        "Hi, I'm Splash. This is how I sound, and this is how fast I talk.",
        "One here. Two here.",
    ],
)
def test_a_turn_with_no_opening_clause_caps_nothing(tails, text):
    list(voice.speak(text))
    assert tails and all(tail_s is None for _, tail_s in tails)


def test_a_sentence_released_by_a_flush_first_caps_nothing(tails):
    sp = voice.Speaker()
    sp.feed("Let me check that.")
    sp.flush()
    sp.feed(LONG)
    sp.end()
    list(sp.chunks())
    assert tails == [("Let me check that.", None), (LONG, None)]


def test_the_opening_clause_is_capped_after_an_item_an_adapter_queued(tails):
    sp = voice.Speaker()
    sp._queue.append("Let me look.")
    sp.feed(LONG)
    sp.end()
    list(sp.chunks())
    assert tails == [
        ("Let me look.", None),
        (CLAUSE, voice.speaker.OPENING_TAIL_S),
        ("and they hold hands.", None),
    ]


def test_the_tag_of_a_source_is_never_read_aloud():
    said = voice.clean_for_speech(
        "The lease ends January 31 [S2]. Notice is due first [S1, S3][S4], by mail "
        "[S5, 6]."
    )
    assert said == "The lease ends January 31. Notice is due first, by mail."
    # a bare number in brackets is not read either
    said = voice.clean_for_speech("Rent is due [2]. Keys go back [1, 3][4].")
    assert said == "Rent is due. Keys go back."
