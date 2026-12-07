"""The voice module's push-style speech-out contract (`Speaker` / `speak`), tested with the
synthesizer stubbed — no models load. Pins the behaviour the earlier `stream()` had plus the
new laziness and cancellation the live interrupt relies on."""

import numpy as np
import pytest

from assistant import voice

SR = 24000
LEAD = int(SR * voice.speaker.LEAD_SILENCE_S)
TAIL = int(SR * voice.speaker.TAIL_SILENCE_S)
BODY = 100  # fixed stub length per sentence


@pytest.fixture(autouse=True)
def engine_installed(monkeypatch):
    """`chunks` speaks only where the engine is installed. The synthesizer is stubbed
    here, so the tests run where it is not (the default install, CI)."""
    monkeypatch.setattr(voice.tts, "available", lambda: True)


@pytest.fixture
def synth_calls(monkeypatch):
    calls = []

    def fake_synth(sentence):
        calls.append(sentence)
        if "BOOM" in sentence:
            raise RuntimeError("synth failed")
        return SR, np.full(BODY, 1, dtype="<i2")

    monkeypatch.setattr(voice.tts, "_synth_one", fake_synth)
    return calls


def test_lead_on_first_tail_on_last_bare_middle(synth_calls):
    out = list(voice.speak("One here. Two here. Three ends it."))
    assert len(out) == 3
    assert (out[0].pcm[:LEAD] == 0).all() and out[0].pcm[LEAD] != 0  # lead then content
    assert out[1].pcm.shape[0] == BODY  # middle: no padding
    assert (out[-1].pcm[-TAIL:] == 0).all() and len(out[-1].pcm) == BODY + TAIL


def test_single_sentence_carries_both_lead_and_tail(synth_calls):
    (chunk,) = list(voice.speak("Only one sentence here."))
    assert len(chunk.pcm) == LEAD + BODY + TAIL


def test_empty_and_none_speak_nothing(synth_calls):
    assert list(voice.speak("")) == []
    assert list(voice.speak(None)) == []
    assert synth_calls == []


def test_a_failed_synth_ends_the_stream_after_prior_chunks(synth_calls):
    out = list(voice.speak("Good first one. BOOM this fails. Never reached here."))
    assert len(out) == 1 and out[0].text == "Good first one."


def test_chunk_carries_sentence_text_and_duration(synth_calls):
    (chunk,) = list(voice.speak("Hello there."))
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


def test_cancel_during_synth_drops_the_in_flight_sentence(monkeypatch):
    # A cancel that lands WHILE a sentence is being synthesized (another thread interrupts the
    # answer) must drop that sentence, not emit it — else the late chunk reaches the player
    # after it was cleared and restarts the stale answer.
    speaker = voice.Speaker()

    def synth_then_cancel(sentence):
        speaker.cancel()  # interrupted mid-synth
        return SR, np.full(BODY, 1, dtype="<i2")

    monkeypatch.setattr(voice.tts, "_synth_one", synth_then_cancel)
    speaker.feed("One here. Two here.")
    speaker.end()
    assert list(speaker.chunks()) == []  # the in-flight chunk is not yielded


def test_abbreviations_do_not_split_a_sentence(synth_calls):
    out = list(voice.speak("Meet at 5 p.m. with Dr. Lee today. Done."))
    assert [c.text for c in out] == ["Meet at 5 p.m. with Dr. Lee today.", "Done."]


# ---------- streaming feed (S4): sentences released as they arrive ----------

_STREAM_ANSWERS = [
    "Done! I set it for 2026-12-03 at 17:00 with Dr. Lee. Here's a note, see file.md for more. Ready, now.",
    "Your meeting is at 5 p.m. with Dr. Lee. The reunion is 2026-06-10 at 13:00. That's e.g. the third one. Done.",
    "Hello there. How are you doing today? I am fine, thanks for asking. Goodbye for now.",
    "A single sentence with no trailing period",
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
            got = [c.text for c in sp.chunks()]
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
    assert [c.text for c in sp.chunks()] == [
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
    out = [c.text for c in sp.chunks()]
    assert out[0] == "Let me check"  # spoken as its own segment
    assert "You have a review." in out  # the first post-tool sentence is NOT swallowed


def test_flush_with_no_separator_between_segments(synth_calls):
    # The lead-in and the post-tool text come from separate model calls, maybe no space.
    sp = voice.Speaker()
    sp.feed("Checking that.")
    sp.flush()
    sp.feed("You have a review.")  # no leading space, yet must not merge
    sp.end()
    assert [c.text for c in sp.chunks()] == ["Checking that.", "You have a review."]


def test_flush_after_end_is_a_noop(synth_calls):
    sp = voice.Speaker()
    sp.feed("Done.")
    sp.end()
    sp.flush()  # no crash, no change
    assert [c.text for c in sp.chunks()] == ["Done."]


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
        assert [c.text for c in sp.chunks()] == oracle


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
    assert [c.text for c in sp.chunks()] == ["Hi."]  # only the real sentence survives
