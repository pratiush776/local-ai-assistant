"""How far off a day is, in what Splash says: the calendar's word, not the model's
(`assistant.agent.days`). That a turn shows, records and goes on from the text put right
is in test_turn_engine.py, where the turn-driving helpers live."""

import re
from datetime import date

import pytest

from assistant.agent import days
from assistant.models.gateway import Chunk

MONDAY = date(2026, 12, 21)

WRONG = {
    "Wednesday at noon — that's tomorrow.": (
        "Wednesday at noon — that's the day after tomorrow."
    ),
    "By Wednesday noon. That’s tomorrow, so be quick.": (
        "By Wednesday noon. That’s the day after tomorrow, so be quick."
    ),
    "Wednesday at 4:30 PM, which is tomorrow afternoon.": (
        "Wednesday at 4:30 PM, which is the day after tomorrow."
    ),
    "The talk's on Wednesday noon — tomorrow.": (
        "The talk's on Wednesday noon — the day after tomorrow."
    ),
    "He needs it by Wednesday noon [S1] — that's tomorrow, by the way.": (
        "He needs it by Wednesday noon [S1] — that's the day after tomorrow, by the way."
    ),
    "**Wednesday noon** — that's tomorrow so decide soon.": (
        "**Wednesday noon** — that's the day after tomorrow so decide soon."
    ),
    "Friday is in two days.": "Friday is in four days.",
    "Your exam is Friday, so that's only 3 days away!": (
        "Your exam is Friday, so that's only in four days!"
    ),
    "It's Tuesday at nine, that's in two days.": (
        "It's Tuesday at nine, that's tomorrow."
    ),
    "Tomorrow is Wednesday, so there's time.": "Tomorrow is Tuesday, so there's time.",
    'He wrote "by Wednesday noon". Tomorrow is Friday.': (
        'He wrote "by Wednesday noon". Tomorrow is Tuesday.'
    ),
    "It's late. Today's Sunday.": "It's late. Today's Monday.",
}

LEFT = [
    # right as it stands
    "Tuesday at ten — that's tomorrow.",
    "Wednesday at noon — that's two days from now.",
    "Wednesday at noon — so you've got tomorrow, Tuesday, and Wednesday morning.",
    "Tomorrow is Tuesday.",
    # what is tomorrow is something else
    "The dentist is on Wednesday, and the call with Ines, that's tomorrow.",
    "Wednesday — that's tomorrow's problem.",
    "The dentist is on Wednesday. It's tomorrow that looks busy.",
    "You were off from Friday, that's three days off work.",
    "The call you moved from tomorrow is Wednesday at four.",
    "The day after tomorrow is Wednesday.",
    # which day is meant is not certain
    "Monday at nine — that's tomorrow.",
    "Tuesday or Wednesday — that's tomorrow or the day after.",
    "Decide before Wednesday — that's tomorrow.",
    "Next Wednesday — that's in two days.",
    "Wednesday the 30th — that's in nine days.",
    "Wednesday — that's in 9 days.",
    "Thursday at three, that's seven days from now.",
    # somebody else's words, of another day
    'Ines wrote: "See you Wednesday, that\'s tomorrow!"',
    "The note says “Tomorrow is Friday.”",
    # nothing about how far off it is
    "Friday — that's two days of work.",
    "I'd do it Wednesday. That's a good day for it.",
    "Wednesday — that's when the review with Ines is, right?",
]


@pytest.fixture(autouse=True)
def _monday(monkeypatch):
    monkeypatch.setenv("ASSISTANT_TODAY", MONDAY.isoformat())


@pytest.mark.parametrize(("wrong", "true"), WRONG.items())
def test_a_wrong_distance_is_put_right(wrong, true):
    assert days.right(wrong, MONDAY) == true
    assert days.right(true, MONDAY) == true


@pytest.mark.parametrize("text", LEFT)
def test_what_is_right_or_not_certain_stays_as_it_was_said(text):
    assert days.right(text, MONDAY) == text


def _over(pieces):
    saying = days.Saying()
    out = [chunk.content for chunk in saying.over(Chunk(piece) for piece in pieces)]
    assert "".join(out) == saying.text
    return out


@pytest.mark.parametrize("text", [*WRONG, *LEFT])
@pytest.mark.parametrize("piece", [r"[\s\S]", r" ?[\w'’]+|[^\w\s]|\s", r"\s*\S+"])
def test_it_comes_out_the_same_however_it_is_cut_into_pieces(text, piece):
    assert "".join(_over(re.findall(piece, text))) == days.right(text, MONDAY)


def test_only_the_words_that_can_still_turn_out_wrong_wait():
    pieces = ["Wednesday", " at", " noon", " —", " that", "'s", " tomorrow", ",", " so"]

    out = _over([*pieces, " be", " quick", "."])

    assert out[:6] == pieces[:6]
    assert out[6:9] == [" ", "the day after tomorrow,", " so"]


def test_a_piece_without_words_goes_on_as_it_came():
    call = Chunk(tool_calls=[{"function": {"name": "day", "arguments": {}}}])

    assert list(days.Saying().over([Chunk(thinking="hm"), call])) == [
        Chunk(thinking="hm"),
        call,
    ]
