"""The one owner of the speech engines' memory (`voice.lifecycle`): loaded in the
background, unloaded with every speaker stopped, a stale load discarded, a hold that
puts them away without changing what was asked for, and no use that loads them again.
The engines are faked: no model loads, and MLX is a stand-in."""

import gc
import sys
import threading
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest

from assistant import voice
from assistant.voice import lifecycle, runtime, stt, tts

LISTENER, SPEAKER = object(), object()


@pytest.fixture
def engines(monkeypatch):
    """Both engines installed and faked: a warm-up waits while `loading` is clear, notes
    itself (`warmed`) and puts a stand-in model in place, or raises when `fail` is set.
    MLX's cache clear is counted (`cleared`). Unloaded after the test."""
    state = SimpleNamespace(loading=threading.Event(), fail=False, warmed=[], cleared=0)
    state.loading.set()

    def warmer(name, module, attribute, model):
        def warm():
            assert state.loading.wait(5)
            if state.fail:
                raise RuntimeError(f"the {name} model is not there")
            state.warmed.append(name)
            setattr(module, attribute, model)

        return warm

    def clear_cache():
        state.cleared += 1

    mlx = ModuleType("mlx")
    mlx.core = SimpleNamespace(clear_cache=clear_cache)
    monkeypatch.setitem(sys.modules, "mlx", mlx)
    monkeypatch.setitem(sys.modules, "mlx.core", mlx.core)
    monkeypatch.setattr(lifecycle, "_state", lifecycle.UNLOADED)
    monkeypatch.setattr(lifecycle, "_wanted", False)
    monkeypatch.setattr(lifecycle, "_holds", set())
    monkeypatch.setattr(stt, "_model", None)
    monkeypatch.setattr(tts, "_tts", None)
    monkeypatch.setattr(stt, "available", lambda: True)
    monkeypatch.setattr(tts, "available", lambda: True)
    monkeypatch.setattr(stt, "_warm_blocking", warmer("stt", stt, "_model", LISTENER))
    monkeypatch.setattr(tts, "_warm_blocking", warmer("tts", tts, "_tts", SPEAKER))
    gc.collect()  # the speakers other tests left behind are gone
    yield state
    state.loading.set()
    voice.unload()
    drained()


def drained():
    """Wait until what was queued on the MLX thread has run."""
    runtime.run(lambda: None)


def loaded() -> bool:
    return stt._model is LISTENER and tts._tts is SPEAKER


def test_load_returns_at_once_and_the_engines_are_ready_once_warmed(engines):
    engines.loading.clear()

    voice.load()

    assert voice.state() == "loading"
    voice.load()  # loading already: nothing more is queued
    engines.loading.set()
    drained()
    assert voice.state() == "ready"
    assert engines.warmed == ["stt", "tts"]
    voice.load()  # loaded already
    drained()
    assert engines.warmed == ["stt", "tts"]


def test_an_engine_not_installed_is_not_loaded(engines, monkeypatch):
    monkeypatch.setattr(stt, "available", lambda: False)

    voice.load()
    drained()

    assert voice.state() == "ready"
    assert engines.warmed == ["tts"]
    assert stt._model is None


def test_unload_drops_both_engines_and_clears_mlxs_cache(engines):
    voice.load()
    drained()
    assert loaded()

    assert voice.unload() is True

    assert voice.state() == "unloaded"
    drained()
    assert stt._model is None and tts._tts is None
    assert engines.cleared == 1
    assert voice.unload() is False  # nothing loaded, nothing speaking


def test_unload_stops_every_live_speaker(engines, monkeypatch):
    def stream(sentence, config, tail_s):  # speaks whatever is loaded
        yield tts.SAMPLE_RATE, np.zeros(4, dtype="<i2")

    monkeypatch.setattr(tts, "_stream_one", stream)
    voice.load()
    drained()
    speaking = voice.Speaker()
    speaking.feed("One here. Two here.")
    speaking.end()

    assert voice.unload() is True

    assert list(speaking.chunks()) == []  # cancelled: nothing more is said
    assert voice.unload() is False  # a cancelled speaker is not live


def test_a_speaker_whose_chunks_were_all_read_is_not_live(engines, monkeypatch):
    def stream(sentence, config, tail_s):
        yield tts.SAMPLE_RATE, np.zeros(4, dtype="<i2")

    monkeypatch.setattr(tts, "_stream_one", stream)
    done = voice.Speaker()
    done.feed("One here.")
    done.end()
    assert len(list(done.chunks())) == 2  # the piece after its lead, then the tail

    assert voice.unload() is False


def test_a_load_that_ends_after_an_unload_leaves_nothing_loaded(engines):
    engines.loading.clear()
    voice.load()
    assert voice.state() == "loading"

    assert voice.unload() is True  # while the load runs
    assert voice.state() == "unloaded"
    engines.loading.set()
    drained()

    assert engines.warmed == ["stt", "tts"]  # it did load...
    assert voice.state() == "unloaded"  # ...and was discarded
    assert stt._model is None and tts._tts is None


def test_a_load_that_raises_is_failed_and_an_unload_drops_what_it_left(engines):
    engines.fail = True
    voice.load()
    drained()
    assert voice.state() == "failed"

    assert voice.unload() is True
    drained()
    assert voice.state() == "unloaded"
    engines.fail = False
    voice.load()  # asked again: loads
    drained()
    assert voice.state() == "ready"


def test_unload_from_the_mlx_thread_does_not_wait_on_it(engines):
    voice.load()
    drained()
    done = threading.Event()

    def from_the_mlx_thread():
        voice.unload()
        done.set()

    runtime.pool.submit(from_the_mlx_thread)

    assert done.wait(5)
    drained()
    assert stt._model is None and tts._tts is None


def test_a_hold_puts_the_engines_away_and_its_release_brings_them_back(engines):
    voice.load()
    drained()

    assert voice.hold("video") is True
    assert voice.held()
    assert voice.state() == "unloaded"
    drained()
    assert stt._model is None and tts._tts is None
    voice.load()  # asked for while held: nothing loads
    drained()
    assert voice.state() == "unloaded"
    assert engines.warmed == ["stt", "tts"]

    voice.release("video")

    assert not voice.held()
    drained()
    assert voice.state() == "ready"
    assert engines.warmed == ["stt", "tts"] * 2


def test_a_release_loads_nothing_once_the_engines_were_unloaded(engines):
    voice.load()
    drained()
    voice.hold("video")
    voice.unload()  # switched off while held

    voice.release("video")
    drained()

    assert voice.state() == "unloaded"
    assert engines.warmed == ["stt", "tts"]


def test_the_engines_stay_away_until_every_hold_is_released(engines):
    voice.load()
    drained()
    voice.hold("video")
    voice.hold("another")

    voice.release("video")
    drained()
    assert voice.held() and voice.state() == "unloaded"
    voice.release("video")  # released already: nothing
    voice.release("another")
    drained()
    assert voice.state() == "ready"


def test_a_use_after_an_unload_fails_and_never_loads(engines, monkeypatch):
    voice.load()
    drained()
    voice.unload()
    drained()

    def loads():
        raise AssertionError("an engine was loaded by a use")

    monkeypatch.setattr(stt, "_load", loads)
    monkeypatch.setattr(tts, "_load", loads)
    with pytest.raises(voice.NotLoaded):
        stt._transcribe("clip.wav")
    with pytest.raises(voice.NotLoaded):
        voice.recognize(b"RIFF" + bytes(100))  # not "nothing was said"
    with pytest.raises(voice.NotLoaded):
        voice.synthesize("Hello there.")
    with pytest.raises(voice.NotLoaded):
        next(tts._stream_one("Hello there."))
