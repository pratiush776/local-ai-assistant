"""The speech-out CORE contract: `synthesize(text, config)` speaks text VERBATIM, is driven by
its config, and returns (sample_rate, int16 pcm). The engine is faked — no model loads."""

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
    eng = _FakeEngine()
    monkeypatch.setattr(voice.tts, "_load", lambda: eng)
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
