"""The speech-out CORE contract: `synthesize(text, config)` speaks text VERBATIM, is driven by
its config, and returns (sample_rate, int16 pcm). The engine is faked — no model loads."""

import sys
import types

import numpy as np
import pytest

from assistant import voice


class _FakeEngine:
    sample_rate = 24000

    def __init__(self):
        self.calls: list[dict] = []

    def synthesize(self, text, voice=None, lang="auto", style=None, pace=None, seed=0):
        self.calls.append(
            {
                "text": text,
                "voice": voice,
                "lang": lang,
                "style": style,
                "pace": pace,
                "seed": seed,
            }
        )
        return np.zeros(240, dtype="float32")


@pytest.fixture
def fake_engine(monkeypatch):
    """The engine, faked, as the warm-up leaves it: loaded."""
    eng = _FakeEngine()
    monkeypatch.setattr(voice.tts, "_tts", eng)
    return eng


def test_synthesize_returns_sample_rate_and_int16_pcm(fake_engine):
    sr, pcm = voice.synthesize("Hello there.")
    assert sr == 24000
    assert pcm.dtype == np.dtype("<i2")
    assert len(pcm) == 240


def test_synthesize_speaks_text_verbatim(fake_engine):
    # Markdown, an ISO date and a stray tag must reach the engine UNCHANGED: shaping text for
    # speech is the caller's opt-in (clean_for_speech), never forced inside the core.
    raw = "**Set** it for 2026-12-03 <blink> okay"
    voice.synthesize(raw)
    assert fake_engine.calls[-1]["text"] == raw


def test_synthesize_passes_config_through(fake_engine):
    voice.synthesize(
        "hi", voice.TTSConfig(voice="amy", style="calm", pace="slow", seed=7)
    )
    c = fake_engine.calls[-1]
    assert (c["voice"], c["style"], c["pace"], c["seed"]) == ("amy", "calm", "slow", 7)


def test_default_config_is_nina_warm(fake_engine):
    voice.synthesize("hi")
    c = fake_engine.calls[-1]
    assert (c["voice"], c["style"]) == ("nina", "warm")
    assert voice.TTSConfig().voice == "nina"
    assert voice.TTSConfig().style == "warm"


def test_empty_or_none_text_returns_empty_audio(fake_engine):
    # Nothing to say -> empty audio, never an error (mirrors recognize's "" for "nothing said").
    for empty in ("", None):
        sr, pcm = voice.synthesize(empty)
        assert sr == 24000
        assert len(pcm) == 0
    assert fake_engine.calls == []  # the engine is never asked to synthesize nothing


# ---------- the streamed path: `_stream_one` ----------


@pytest.fixture
def fake_stream(monkeypatch, fake_engine):
    """`libra_stream.stream`, faked (the real one needs MLX): two float pieces, and the
    calls it was given."""
    calls = []

    def stream(tts, text, **kwargs):
        calls.append({"tts": tts, "text": text, **kwargs})
        yield np.array([0.5, -0.5, 2.0], dtype="float32")
        yield np.zeros(0, dtype="float32")  # held silence

    module = types.SimpleNamespace(stream=stream)
    monkeypatch.setitem(sys.modules, "assistant.voice.libra_stream", module)
    monkeypatch.setattr(voice, "libra_stream", module, raising=False)
    return calls


def test_stream_one_yields_int16_pieces_at_the_engines_rate(fake_stream, fake_engine):
    pieces = list(voice.tts._stream_one("Hello there."))

    assert [sr for sr, _ in pieces] == [24000, 24000]
    first, held = (pcm for _, pcm in pieces)
    assert first.dtype == np.dtype("<i2")
    assert first.tolist() == [16383, -16383, 32767]  # as `_synth_one` converts, clipped
    assert len(held) == 0
    assert fake_engine.calls == []  # the one-shot synthesis is not used


def test_stream_one_speaks_verbatim_with_the_config(fake_stream, fake_engine):
    raw = "**Set** it for 2026-12-03 <blink> okay"
    config = voice.TTSConfig(voice="amy", style="calm", pace="slow", seed=7)

    list(voice.tts._stream_one(raw, config))

    [call] = fake_stream
    assert call["tts"] is fake_engine
    assert call["text"] == raw
    assert (call["voice"], call["style"], call["pace"], call["seed"]) == (
        "amy",
        "calm",
        "slow",
        7,
    )
    assert call["lang"] == "en"


def test_stream_one_of_nothing_yields_nothing(fake_stream):
    for empty in ("", None):
        assert list(voice.tts._stream_one(empty)) == []
    assert fake_stream == []


def test_warm_up_runs_the_streamed_path_too(monkeypatch, fake_engine):
    streamed = []

    def stream(text, config=voice.tts.DEFAULT_TTS):
        streamed.append(text)
        yield 24000, np.zeros(1, dtype="<i2")

    monkeypatch.setattr(voice.tts, "_stream_one", stream)

    voice.tts._warm_blocking()

    assert [c["text"] for c in fake_engine.calls] == ["Warming up."]
    assert streamed == [voice.tts.WARM_STREAM]


def test_an_engine_at_another_rate_is_warned_of(monkeypatch, caplog):
    class Engine:
        sample_rate = 22050

        def __init__(self, **kwargs):
            pass

    monkeypatch.setitem(
        sys.modules, "libra_tts", types.SimpleNamespace(LibraTTS=Engine)
    )
    monkeypatch.setattr(voice.tts, "_tts", None)

    with caplog.at_level("WARNING", logger="assistant.voice.tts"):
        voice.tts._load()

    assert voice.tts.SAMPLE_RATE == 24000
    assert "22050 Hz" in caplog.text


# ---------- lists read aloud: `clean_for_speech` ----------


@pytest.mark.parametrize(
    ("text", "spoken"),
    [
        # an item's number stays with its item and is read on
        ("1. Otters swim.", "1, Otters swim."),
        ("2) They hold hands.", "2, They hold hands."),
        ("Facts.\n  3. They chatter.", "Facts.. 3, They chatter."),
        # a bullet is dropped
        ("- They chatter.", "They chatter."),
        ("* They chatter.", "They chatter."),
        ("• They chatter.", "They chatter."),
        ("Facts.\n  - They chatter.", "Facts.. They chatter."),
        # a line ending in ":" runs on into the next
        ("Otter facts:\nThey chatter.", "Otter facts: They chatter."),
        ("Otter facts: \n\nThey chatter.", "Otter facts: They chatter."),
        # not a list: a decimal, a year, a hyphen inside a line, a time
        ("3.5 million otters.", "3.5 million otters."),
        ("2024. A good year.", "2024. A good year."),
        ("Well - maybe.", "Well - maybe."),
        ("Meet at 17:00 today.", "Meet at 5 p.m. today."),
    ],
)
def test_a_list_is_shaped_to_be_read_on(text, spoken):
    assert voice.clean_for_speech(text) == spoken
    assert voice.clean_for_speech(spoken) == spoken  # idempotent


@pytest.mark.parametrize(
    ("display", "spoken"),
    [
        ("2:10 PM.", "2:10 PM."),
        ("9:45 AM to 10:25 AM.", "9:45 AM to 10:25 AM."),
        ("2:15 to 3:20 PM.", "2:15 to 3:20 PM."),
        ("9:45–10:25 AM.", "9:45 to 10:25 AM."),
        ("11:35 AM — 1:05 PM.", "11:35 AM to one oh five PM."),
        ("02:15–03:20 PM.", "2:15 to 03:20 PM."),
        ("14:45-16:10.", "2:45 p.m. to 4:10 p.m."),
        ("3–4 PM.", "3 to 4 PM."),
        ("Walk 10–15 miles.", "Walk 10–15 miles."),
        ("11:30 to 1:00 p.m.", "11:30 to 1:00 p.m."),
        ("02:10 PM.", "02:10 PM."),
        ("08:20 a.m.", "08:20 a.m."),
        ("12:05 p.m.", "twelve oh five p.m."),
        ("1:01PM.", "one oh one PM."),
        ("09:04 AM.", "nine oh four AM."),
        ("17:06.", "five oh six p.m."),
        ("00:09.", "twelve oh nine a.m."),
        ("The clip lasts 2:05.", "The clip lasts 2:05."),
        ("00:00.", "12 a.m."),
        ("08:20.", "8:20 a.m."),
        ("17:00.", "5 p.m."),
        ("21:15 today.", "9:15 p.m. today."),
    ],
)
def test_speaking_a_time_keeps_one_correct_period(display, spoken):
    assert voice.clean_for_speech(display) == spoken
    assert voice.clean_for_speech(spoken) == spoken


def test_a_numbered_list_has_no_number_as_a_sentence():
    text = "1. Otters are the only aquatic mammal.\n2. They hold hands."
    said = voice.sentences(voice.clean_for_speech(text))
    assert [s.rstrip(".") for s in said] == [
        "1, Otters are the only aquatic mammal",
        "2, They hold hands",
    ]


def test_a_bulleted_list_after_a_colon_reads_as_its_items():
    text = "Otter facts:\n- Packing power: they carry stones.\n- They chatter."
    said = voice.sentences(voice.clean_for_speech(text))
    assert [s.rstrip(".") for s in said] == [
        "Otter facts: Packing power: they carry stones",
        "They chatter",
    ]


def test_a_line_ending_in_a_colon_runs_into_the_list():
    text = "Here are three short facts about otters:\n1. First."
    assert voice.sentences(voice.clean_for_speech(text)) == [
        "Here are three short facts about otters: 1, First."
    ]


def test_stream_one_caps_the_closing_silence_only_when_asked(fake_stream):
    list(voice.tts._stream_one("Otters, mostly."))
    list(voice.tts._stream_one("Otters,", voice.tts.DEFAULT_TTS, 0.08))
    assert [call["tail_s"] for call in fake_stream] == [None, 0.08]
