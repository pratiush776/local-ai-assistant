"""The voice's engines stay in place in memory while they are used
(`assistant.voice.runtime`). MLX is made up here, and says what was asked of it."""

import sys
import threading
import time
import types

import pytest
import test_api_app as web

from assistant.voice import runtime

MB = 2**20


class MadeUp(types.ModuleType):
    def __init__(self):
        super().__init__("mlx.core")
        self.held, self.limits, self.sums, self.threads = 1700 * MB, [], 0, set()
        self.refuses, self.tries = False, 0

    def get_active_memory(self):
        return self.held

    def set_wired_limit(self, limit):
        self.threads.add(threading.current_thread().name)
        self.tries += 1
        if self.refuses:
            raise ValueError("[set_wired_limit] not on this macOS")
        self.limits.append(limit)

    def array(self, value):
        return value

    def eval(self, value):
        self.threads.add(threading.current_thread().name)
        self.sums += 1


@pytest.fixture
def mlx(monkeypatch):
    made_up = MadeUp()
    monkeypatch.setitem(sys.modules, "mlx.core", made_up)
    monkeypatch.setattr(runtime, "_stay", runtime._Stay())
    monkeypatch.setattr(runtime, "STAY_SECONDS", 0.3)
    monkeypatch.setattr(runtime, "_BEAT_SECONDS", 0.01)
    yield made_up
    web.until(lambda: runtime._stay._clock is None, "the clock to stop")


def test_they_stay_while_they_are_used_and_are_let_go_after(mlx):
    assert runtime.run(lambda: "words") == "words"
    assert mlx.limits == [(1700 + 512) * MB]
    web.until(lambda: mlx.sums > 5, "the sums")

    web.until(lambda: mlx.limits[-1] == 0, "the end")
    sums = mlx.sums
    time.sleep(0.05)
    assert mlx.sums == sums

    runtime.wake()  # somebody is about to speak
    web.until(lambda: mlx.sums > sums, "the sums again")
    assert mlx.limits == [(1700 + 512) * MB, 0, (1700 + 512) * MB]
    assert len(mlx.threads) == 1  # all of it on the one thread that may


def test_a_second_engine_gets_its_room_too(mlx):
    runtime.run(int)
    mlx.held += 900 * MB
    runtime.run(int)
    runtime.run(int)
    assert mlx.limits == [(1700 + 512) * MB, (2600 + 512) * MB]


def test_no_sums_pile_up_behind_a_long_piece_of_work(mlx):
    runtime.run(int)
    sums = mlx.sums
    runtime.run(time.sleep, 0.2)
    runtime.run(int)
    assert mlx.sums <= sums + 3


def test_a_mac_that_refuses_goes_without(mlx):
    mlx.refuses = True
    assert [runtime.run(int, n) for n in range(3)] == [0, 1, 2]
    assert mlx.tries == 1 and mlx.sums == 0
    assert runtime._stay._clock is None


def test_nothing_is_kept_before_an_engine_is_there(mlx, monkeypatch):
    mlx.held = 0
    runtime.run(int)
    monkeypatch.delitem(sys.modules, "mlx.core")
    runtime.run(int)
    assert mlx.limits == [] and runtime._stay._clock is None
