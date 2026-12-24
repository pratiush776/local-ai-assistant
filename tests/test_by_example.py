"""What kind of thing a message says, told by examples (`assistant.by_example`). The
vectors are the test's: a text's first number is its nearness to the message."""

import threading

import numpy as np
import pytest

from assistant import by_example, meeting, still_open

SAID = "I am off."


@pytest.fixture
def kind():
    return by_example.Kind("whether they leave", ("a", "b", "c"), ("x", "y", "z"), 0.05)


@pytest.fixture
def near(monkeypatch):
    """`near(a=0.9, …)`: how near these examples are, all others far. The calls."""
    calls = []

    def set_to(**given):
        near = {**dict.fromkeys("abcxyz", -1.0), SAID: 1.0, **given}

        def embed(texts, prefix):
            calls.append((prefix, texts))
            return np.array(
                [[5 * near[t], 5 * (1 - near[t] ** 2) ** 0.5] for t in texts]
            )

        monkeypatch.setattr(by_example.rag, "embed", embed)
        return calls

    return set_to


def test_the_lead_is_of_the_two_nearest_on_each_side(kind, near):
    near(a=0.7, c=0.9, x=0.6, z=0.4)
    assert kind._lead(SAID) == pytest.approx(0.8 - 0.5)


@pytest.mark.parametrize(("other", "has"), [(0.76, False), (0.74, True)])
def test_the_lead_has_to_be_above_the_mark(kind, near, other, has):
    near(a=0.8, b=0.8, x=other, y=other)
    assert kind.has(SAID) is has


def test_the_vectors_of_the_examples_are_made_once(kind, near):
    calls = near(a=0.8, b=0.8)
    assert kind.has(SAID) and kind.has(SAID)
    of_a_message = ("classification", [SAID])
    of_the_examples = ("classification", [*"abcxyz"])
    assert calls == [of_a_message, of_the_examples, of_a_message]


def test_when_it_can_not_be_told_it_is_not_so_and_that_is_logged(
    kind, near, monkeypatch, caplog
):
    monkeypatch.setattr(by_example.rag, "embed", lambda *_: 1 / 0)
    assert kind.has(SAID) is False
    assert "whether they leave could not be told" in caplog.text
    assert SAID not in caplog.text
    near(a=0.8, b=0.8)  # the failure is not kept
    assert kind.has(SAID) is True


def test_nobody_waits_for_a_model_that_hangs(kind, monkeypatch, caplog):
    late = threading.Event()
    monkeypatch.setattr(by_example, "WAIT_SECONDS", 0.05)
    monkeypatch.setattr(by_example.rag, "embed", lambda *_: late.wait(5) and 1 / 0)
    try:
        assert kind.has(SAID) is False
        assert not late.is_set() and "not told in time" in caplog.text
    finally:
        late.set()


def test_each_of_the_two_has_its_own_examples_and_number():
    free, goodbye = still_open._FREE, meeting._GOODBYE
    assert (free.examples, free.others, free.lead) == (
        still_open.ROOM,
        still_open.ELSE,
        0.06,
    )
    assert (goodbye.examples, goodbye.others) == (meeting.BYE, meeting.STAY)
    assert goodbye.lead == 0.05
