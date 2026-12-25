"""What the voice says by itself while Splash works, and when: the line for a tool the
model named (`aloud`), the receipt of a change, and the silences before them (`Speech`).

A spoken turn is played on a pretend clock with a pretend synthesizer: a script says when
each message of the turn comes, and the reader's own waiting is what moves the clock on.
No thread sleeps, no engine loads.
"""

import asyncio
import json
import re
import threading
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from assistant import voice
from assistant.agent import engine
from assistant.api import aloud, speech
from assistant.models import gateway
from assistant.tools import menu

RATE = 1000
SOUNDS = 1.0  # how long every item sounds
CALENDAR = ("find", "events")
FIRST, SECOND = aloud.LINES["find events"]
MOMENT, STILL_ON_IT = aloud.LINES[aloud.STILL]
RECEIPT = "Reminder added."


class Stage:
    """The pretend clock of one turn, and its script: what comes, and when."""

    def __init__(self) -> None:
        self.now = 0.0
        self.script: list = []
        self.answering = True
        self.made: list[str] = []  # what the synthesizer was given
        self.spoken: speech.Speech | None = None

    def until(self, then: float | None) -> None:
        """Let time pass up to `then`, or up to the script's next moment if that is
        sooner; None waits for that moment, however long it takes."""
        if self.script and (then is None or self.script[0][0] <= then):
            at, told = self.script[0]
            self.now = max(self.now, at)
            while self.script and self.script[0][0] <= self.now:
                told = self.script.pop(0)[1]
                told(self.spoken)
            return
        assert then is not None, "the reader waits for something that never comes"
        self.now = then

    def play(self, *script, request="What is on today?", read_from=0.0):
        """The turn told by `script` ((when, `told`) each), read from `read_from` on:
        when each item begins to sound, its text and the id its piece carries."""
        self.spoken = speech.Speech(self.now, voice.tts.DEFAULT_TTS, request=request)
        self.spoken.speaker._cv = Waiting(self)
        self.script = sorted(script, key=lambda entry: entry[0])
        while self.now < read_from:
            self.until(read_from)

        async def read():
            return [audio async for audio in self.spoken.read()]

        heard, ends = [], 0.0
        for audio in asyncio.run(read()):
            begins = max(audio["since_start_ms"] / 1000, ends)
            ends = begins + audio["audio_ms"] / 1000
            heard.append((round(begins, 3), audio["text"], audio.get("event_id")))
        return heard


class Waiting(threading.Condition):
    """The speaker's lock, whose waits take pretend time."""

    def __init__(self, stage: Stage) -> None:
        super().__init__()
        self.stage = stage

    def wait(self, timeout=None):
        self.stage.until(None if timeout is None else self.stage.now + timeout)


@pytest.fixture
def stage(monkeypatch):
    stage = Stage()

    def synthesize(sentence, config, tail_s):
        stage.made.append(sentence)
        yield RATE, np.full(int(RATE * SOUNDS), 7, dtype="<i2")

    monkeypatch.setattr(speech, "time", SimpleNamespace(monotonic=lambda: stage.now))
    monkeypatch.setattr(voice.tts, "available", lambda: True)
    monkeypatch.setattr(voice.tts, "_stream_one", synthesize)
    monkeypatch.setattr(gateway, "answering", lambda: stage.answering)
    monkeypatch.setattr(aloud, "_last", {})
    monkeypatch.setattr(aloud, "random", SimpleNamespace(choice=lambda lines: lines[0]))
    return stage


def said(heard):
    return [(at, text) for at, text, _ in heard]


def named(at, tool, what=None):
    return at, lambda spoken: spoken.named(tool, what)


def message(at, event, data, message_id=9):
    return at, lambda spoken: spoken.hear(event, data, message_id)


def words(at, text, message_id=9):
    return message(at, "delta", {"text": text}, message_id)


def step(at, name="list_events"):
    return message(at, "tool_call", {"name": name})


def result(at, name, ok=True):
    return message(at, "tool_result", {"name": name, "ok": ok, "line": "…"})


def outcome(at, what="done", **receipt):
    return message(at, "outcome", {"outcome": what, **receipt})


def done(at, **data):
    return message(at, "done", {"stopped": None, **data})


# ---------- a tool is named ----------


def test_the_first_line_of_a_turn_is_said_at_once(stage):
    heard = stage.play(
        named(1.3, *CALENDAR),
        step(2),
        words(4, "You have one event.", 7),
        done(4.5),
    )
    # the answer's words carry their message's id, code's line none
    assert heard == [(1.3, FIRST, None), (4.5, "You have one event.", 7)]


def test_the_models_own_words_before_the_tool_are_the_line(stage):
    heard = stage.play(
        words(1, "I will have a look", 3),
        named(1.5, *CALENDAR),
        step(5),
        words(7, "Nothing is on."),
        done(7.1),
    )
    # said when the tool is named, though the sentence has no end yet
    assert heard[0] == (1.5, "I will have a look", 3)
    assert said(heard)[1:] == [(7.1, "Nothing is on.")]


def test_words_nobody_hears_are_no_line(stage):
    heard = stage.play(
        words(1, "Done."),  # a claim, held back by `Narration`
        named(1.5, *CALENDAR),
        done(2),
    )
    assert said(heard) == [(1.5, FIRST), (2.5, "I couldn't verify that change.")]


def test_a_later_line_waits_for_three_seconds_of_silence(stage):
    heard = stage.play(
        named(1, *CALENDAR),  # sounds from 1 to 2
        step(1.5),
        named(3, "web"),
        step(4),
        words(9, "It rains."),
        done(9),
    )
    assert said(heard) == [
        (1, FIRST),
        (5, aloud.LINES["web"][0]),
        (9, "It rains."),
    ]


def test_the_silence_begins_when_the_last_sound_has_been_played(stage):
    heard = stage.play(
        # three sentences, handed out at once: they sound from 1 to 4
        words(1, "One here. Two here. Three here. "),
        step(1.1),
        named(2, *CALENDAR),
        done(9),
    )
    assert said(heard)[-1] == (7, FIRST)


def test_a_line_that_comes_after_a_long_silence_does_not_wait(stage):
    heard = stage.play(
        words(1, "I start with the mail. "), step(1.1), named(9, *CALENDAR), done(12)
    )
    assert said(heard) == [(1.1, "I start with the mail."), (9, FIRST)]


def test_words_released_drop_the_line_that_waits(stage):
    heard = stage.play(
        named(1, *CALENDAR),
        step(1.5),
        named(3, "web"),
        step(3.5),
        words(4, "It rains. And"),
        words(20, " more."),
        done(20),
    )
    assert said(heard) == [(1, FIRST), (4, "It rains."), (20, "And more.")]


def test_a_newer_line_takes_the_place_of_the_one_that_waits(stage):
    heard = stage.play(
        named(1, *CALENDAR),
        step(1.5),
        named(2.5, "web"),
        step(3),
        named(4, "find", "emails"),
        done(9),
    )
    assert said(heard) == [(1, FIRST), (5, aloud.LINES["find emails"][0])]


def test_a_line_is_said_at_most_once_in_a_turn(stage):
    asked = [named(1 + 5 * n, *CALENDAR) for n in range(4)]
    steps = [step(2 + 5 * n) for n in range(4)]
    heard = stage.play(*asked, *steps, done(60))
    # the third and the fourth look-up have none left: the work just goes on
    assert said(heard) == [(1, FIRST), (6, SECOND), (12, MOMENT), (18, STILL_ON_IT)]


def test_a_tool_without_a_line_is_silent(stage):
    heard = stage.play(named(1, "open", "back"), step(1.1), done(4.9))
    assert heard == []


# ---------- the same work goes on ----------


def test_work_that_goes_on_after_its_line_is_said_twice_at_most(stage):
    heard = stage.play(
        named(1, "write_email"),  # its text takes the model half a minute
        step(30),
        words(31, "It is ready."),
        done(31),
    )
    assert said(heard) == [
        (1, aloud.LINES["write_email"][0]),
        (7, MOMENT),  # five seconds after the sound before it
        (13, STILL_ON_IT),
        (31, "It is ready."),
    ]


@pytest.mark.parametrize(
    "before", [words(1, "I will write that for you. "), named(1, "open", "back")]
)
def test_work_without_a_line_of_its_own_goes_on_too(stage, before):
    """After the model's own words for it, and for a tool that has no line."""
    heard = stage.play(before, named(1.5, "write_email"), step(20), done(20))
    assert said(heard)[1][1] == MOMENT


def test_the_answers_own_pause_is_not_filled(stage):
    heard = stage.play(
        named(1, *CALENDAR),
        step(1.5),
        words(4, "You have one event. It"),
        words(20, " is the dentist."),
        done(20),
    )
    assert said(heard) == [
        (1, FIRST),
        (4, "You have one event."),
        (20, "It is the dentist."),
    ]


def test_nothing_goes_on_after_a_receipt(stage):
    """The reply after a yes is mostly not shown: the turn may end without a word."""
    heard = stage.play(
        step(0.1, "add_reminder"),
        outcome(0.2, spoken="Reminder added: cat food, 17:00."),
        done(20),
        request="",
    )
    assert said(heard) == [(0.2, RECEIPT)]


def test_what_the_web_brought_takes_a_while_to_read(stage):
    heard = stage.play(
        named(1, "web"),
        step(1.5, "web_search"),
        result(3, "web_search"),
        words(9, "It rains."),
        done(9),
    )
    web, reading = aloud.LINES["web"][0], aloud.LINES[aloud.READING][0]
    assert said(heard) == [(1, web), (5, reading), (9, "It rains.")]


@pytest.mark.parametrize("name, ok", [("web_search", False), ("list_events", True)])
def test_nothing_is_read_of_a_failed_look_up_nor_announced_of_another(stage, name, ok):
    heard = stage.play(
        named(1, "web"), step(1.5, name), result(2, name, ok=ok), done(6.9)
    )
    assert said(heard) == [(1, aloud.LINES["web"][0])]


# ---------- no tool yet ----------


def test_three_seconds_without_a_word_or_a_tool_are_filled_once(stage):
    heard = stage.play(words(8, "Here it is."), done(8))
    assert said(heard) == [(3, "Let me think."), (8, "Here it is.")]


def test_a_first_sentence_that_is_being_written_gets_more_time(stage):
    """It is said once it is whole: a line would only hold it up."""
    heard = stage.play(
        words(2, "The longest of them"), words(4.5, " is at sea."), done(4.5)
    )
    assert said(heard) == [(4.5, "The longest of them is at sea.")]


def test_but_not_for_ever(stage):
    heard = stage.play(words(2, "The longest"), words(9, " is at sea."), done(9))
    assert said(heard) == [(5, "Let me think."), (9, "The longest is at sea.")]


def test_after_that_a_line_waits_its_three_seconds(stage):
    heard = stage.play(named(3.5, *CALENDAR), done(9))
    assert said(heard) == [(3, "Let me think."), (7, FIRST)]


def test_while_the_model_starts_the_voice_says_so(stage):
    stage.answering = False
    heard = stage.play(words(12, "Good morning."), done(12))
    assert said(heard) == [
        (3, "One moment, I'm just waking up."),
        (9, MOMENT),
        (12, "Good morning."),
    ]


def test_a_reader_that_comes_late_is_told_at_once(stage):
    heard = stage.play(done(9), read_from=5)
    assert said(heard) == [(5, "Let me think.")]


def test_it_is_heard_until_its_last_sound_or_until_they_stop_it(stage):
    stage.play(words(1, "Good morning."), done(1))
    assert stage.spoken.heard_until() == 1 + SOUNDS

    stage.now = 1.4
    stage.spoken.played()
    stage.now = 60.0
    stage.spoken.played()  # the page may say it twice
    assert stage.spoken.heard_until() == 1.4


# ---------- when nothing more is said ----------


def test_no_line_after_the_turns_end(stage):
    heard = stage.play(
        named(1, *CALENDAR), step(1.5), named(2, "web"), done(2.5), named(2.6, "day")
    )
    assert said(heard) == [(1, FIRST)]


def test_no_line_after_a_question(stage):
    heard = stage.play(
        named(1, "add_event"),
        named(1.5, "web"),
        message(2, "decision", {"title": "Add this event?"}),
        named(2.5, "day"),
        done(20, stopped="needs_decision"),
    )
    assert said(heard) == [(1, "Okay."), (20, "Add this event?")]


@pytest.mark.parametrize("asked", [2, 4.5])
def test_no_line_after_a_stop(stage, asked):
    """Neither the one that waited for the silence at 5, nor one asked for later."""
    stop = 4, lambda spoken: spoken.cancel()
    heard = stage.play(named(1, *CALENDAR), step(1.5), stop, named(asked, "web"))
    assert said(heard) == [(1, FIRST)]
    stage.until(5)
    assert not stage.spoken.speaker._queue


def test_a_stop_before_the_first_words_leaves_silence(stage):
    stop = 2, lambda spoken: spoken.cancel()
    assert stage.play(stop, named(2.5, *CALENDAR)) == []
    stage.until(2.5)
    assert not stage.spoken.speaker._queue


# ---------- code's lines are no part of the answer ----------


def test_a_line_is_not_the_answers_first_sentence(stage):
    stage.play(named(1, *CALENDAR), done(2))
    narration = stage.spoken.speaker.narration
    assert (narration.said, narration.last) == (0, "")


def test_a_laugh_is_for_the_answer_not_for_the_line(stage):
    stage.play(words(8, "A sentence."), done(8), request="Give a little chuckle")
    assert stage.made == ["Let me think.", "<chuckle> A sentence."]


# ---------- the receipt ----------


def test_the_receipt_is_said_when_the_change_is_made_and_once(stage):
    heard = stage.play(
        step(0.1, "add_reminder"),
        outcome(0.2, spoken="Reminder added: cat food, 17:00."),
        done(4),
        request="",
    )
    assert said(heard) == [(0.2, RECEIPT)]


def test_a_reply_that_says_more_comes_after_the_receipt(stage):
    heard = stage.play(
        step(0.1, "add_reminder"),
        outcome(0.2, spoken="Reminder added: cat food, 17:00."),
        words(2, "Do you want one for the vet too?", 5),
        done(2),
        request="",
    )
    assert heard == [
        (0.2, RECEIPT, None),
        (2, "Do you want one for the vet too?", 5),
    ]


def after_receipt(at, text, message_id=9):
    return message(at, "delta", {"text": text, "after_receipt": True}, message_id)


ASKS = "Want me to invite her?"
LONG = "It's in at one, but that runs into the two o'clock call."


@pytest.mark.parametrize(
    "written, heard",
    [
        (f"It's in for Friday at noon. {ASKS}", [ASKS]),
        # more than the receipt says, a question, or a second sentence
        (f"{LONG} {ASKS}", [LONG, ASKS]),
        (f"Was that the right Friday? {ASKS}", ["Was that the right Friday?", ASKS]),
        (f"It's in. It's a holiday. {ASKS}", ["It's a holiday.", ASKS]),
    ],
)
def test_a_reply_that_begins_with_the_receipt_again_is_spoken_from_what_follows(
    stage, written, heard
):
    made = stage.play(
        step(0.1, "change_event"),
        message(0.2, "change", {"change": ADDED, "outcome": "done"}),
        after_receipt(2, written, 5),
        done(2),
        request="",
    )
    assert [text for _, text in said(made)] == [aloud.made(ADDED), *heard]
    # the words carry their message, also when the first of them are left out
    assert next(at for _, _, at in made if at is not None) == 5


def test_only_the_first_words_after_a_receipt_are_the_receipt_again(stage):
    begins = "It's in for Friday at noon."
    # words of any other reply, and those after a change whose receipt was not said
    for script in (
        [words(2, begins)],
        [outcome(1, "declined"), after_receipt(2, begins)],
        [outcome(1, spoken=""), after_receipt(2, begins)],
    ):
        stage.now = 0.0
        assert said(stage.play(*script, done(2), request=""))[-1][1] == begins


def test_after_a_receipt_a_dropped_claim_needs_no_word(stage):
    heard = stage.play(
        step(0.1, "add_reminder"),
        outcome(0.2, spoken="Reminder added: cat food, 17:00."),
        words(2, "Done."),
        done(2),
        request="",
    )
    assert said(heard) == [(0.2, RECEIPT)]


CARD = {
    "kind": "reminder",
    "title": "Add this reminder?",
    "rows": [
        {"label": "Reminder", "value": "Call the clinic", "was": None},
        {"label": "When", "value": "Thursday, December 17 at 10:00 AM", "was": None},
        {"label": "Note", "value": "Ask for the blood test", "was": None},
    ],
}


@pytest.mark.parametrize(
    "card, heard",
    [
        (CARD, ["Call the clinic, Thursday, December 17 at 10:00 AM."]),
        ({**CARD, "rows": CARD["rows"][:1]}, ["Call the clinic."]),
        ({**CARD, "kind": "draft"}, []),  # an email is read on the screen
        ({"title": CARD["title"]}, []),
        (
            {**CARD, "rows": [{"value": "a long note " * 9}, CARD["rows"][1]]},
            ["Thursday, December 17 at 10:00 AM."],
        ),
    ],
)
def test_a_reminder_or_an_event_is_asked_about_with_what_it_is_and_when(card, heard):
    assert aloud.question(card) == [*heard, CARD["title"]]


def test_a_question_says_the_day_and_the_time_as_a_person_does():
    said = {**CARD["rows"][1], "said": "Thursday at 10 AM"}
    card = {**CARD, "rows": [CARD["rows"][0], said]}
    assert aloud.question(card) == [
        "Call the clinic, Thursday at 10 AM.",
        CARD["title"],
    ]


@pytest.mark.parametrize(
    "needs_press, asked, again",
    [
        (False, [], CARD["title"]),
        (True, ["Press the button for this one."], "Press the button for this one."),
    ],
)
def test_a_question_says_when_a_spoken_yes_is_not_enough(needs_press, asked, again):
    card = {**CARD, "needs_press": needs_press}
    assert aloud.question(card) == [*aloud.question(CARD), *asked]
    assert aloud.again(card) == again


def test_the_question_comes_after_what_it_is_about(stage):
    heard = stage.play(message(2, "decision", CARD), done(2, stopped="needs_decision"))
    words = [text for _, text in said(heard)]
    assert words == aloud.question(CARD)


@pytest.mark.parametrize(
    "line, heard",
    [
        ('Added: "Pay rent", Sunday, December 6 at 3:00 PM.', "Added."),
        ("Reminder added: cat food, 17:00.", "Reminder added."),
        ("Marked 3 emails as read.", "Marked 3 emails as read."),
        ("Moved to 9:30.", "Moved to 9:30."),
    ],
)
def test_a_receipt_says_what_was_done_and_not_again_to_what(line, heard):
    assert aloud.receipt(line) == heard


ADDED = {**CARD, "done": "Reminder added"}


@pytest.mark.parametrize(
    "change, heard",
    [
        (ADDED, "Reminder added: Call the clinic, Thursday, December 17 at 10:00 AM."),
        (
            {**ADDED, "rows": [{"value": "Pay rent", "said": "Pay the rent"}]},
            "Reminder added: Pay the rent.",
        ),
        (
            {"kind": "person", "done": "Person saved", "rows": [{"value": "Tom Reed"}]},
            "Person saved: Tom Reed.",
        ),
        ({**CARD, "kind": "draft", "done": "Draft saved"}, "Draft saved."),
        ({**ADDED, "rows": [{"value": "a long note " * 9}]}, "Reminder added."),
    ],
)
def test_a_change_nobody_was_asked_about_is_told_with_what_it_is(change, heard):
    assert aloud.made(change) == heard


def test_a_change_made_at_once_is_told_when_it_is_made_and_once(stage):
    line = aloud.made(ADDED)
    heard = stage.play(
        step(0.1, "add_reminder"),
        message(0.2, "change", {"change": ADDED, "outcome": "done", "undo": "open"}),
        words(2, "Done."),
        done(2),
        request="",
    )
    assert said(heard) == [(0.2, line)]


def test_the_wrong_change_it_was_made_in_place_of_is_told_after_it(stage):
    back = "Back again: Post the cards, Wednesday at 10 AM."
    change = {"change": ADDED, "outcome": "done", "undo": "open", "back": back}
    heard = stage.play(
        step(0.1, "add_reminder"),
        message(0.2, "change", change),
        done(2),
        request="",
    )
    assert " ".join(text for _, text in said(heard)) == f"{aloud.made(ADDED)} {back}"
    assert aloud.receipt("Added: Pay rent, Sunday.", back) == f"Added. {back}"


def test_two_changes_made_at_once_are_both_told(stage):
    other = {**ADDED, "rows": [{"value": "Pay rent"}]}
    heard = stage.play(
        step(0.1, "add_reminder"),
        *(
            message(at, "change", {"change": each, "outcome": "done", "undo": "open"})
            for at, each in ((0.2, ADDED), (0.3, other))
        ),
        done(2),
        request="",
    )
    assert [text for _, text in said(heard)] == [aloud.made(ADDED), aloud.made(other)]


def test_two_changes_in_a_row_are_each_confirmed_before_the_next_question(stage):
    heard = stage.play(
        step(0.1, "add_reminder"),
        outcome(0.2, spoken="Reminder added: cat food, 17:00."),
        message(0.3, "decision", {"title": "Add this event?"}),
        done(0.3, stopped="needs_decision"),
        request="",
    )
    assert said(heard) == [(0.2, RECEIPT), (1.2, "Add this event?")]


@pytest.mark.parametrize(
    "what, line",
    [("failed", "I couldn't make that change."), ("declined", "Okay, I left it.")],
)
def test_a_change_that_was_not_made_is_said_at_the_end(stage, what, line):
    heard = stage.play(outcome(0.2, what), done(1), request="")
    assert said(heard) == [(1, line)]


def test_the_answer_after_a_no_to_a_look_up_is_spoken(stage):
    heard = stage.play(
        outcome(0.2, "declined"), words(3, "I know of two."), done(3), request=""
    )
    assert said(heard) == [(3, "I know of two.")]


def test_a_look_up_after_a_yes_says_its_answer_not_its_receipt(stage):
    looked = "Searched: tide times."
    heard = stage.play(
        step(0.1, "web_search"),
        named(0.1, "web"),
        outcome(2, spoken=looked),
        words(9, "High tide is at noon."),
        done(9),
        request="",
    )
    line, reading = aloud.LINES["web"][0], aloud.LINES[aloud.READING][0]
    assert said(heard) == [
        (0.1, line),
        (4.1, reading),
        (9, "High tide is at noon."),
    ]

    stage.now = 0.0
    silent = stage.play(
        step(0.1, "web_search"),
        named(0.1, "web"),
        outcome(2, spoken=looked),
        done(4),
        request="",
    )
    assert said(silent)[-1] == (4, "Searched.")  # nothing else was said of it


# ---------- the table ----------


def rows_of_the_menu():
    """Every tool of the menu, with each value its `what` can name."""
    tools = json.loads((Path(__file__).parent / "tool_menu.json").read_text())
    for tool in (entry["function"] for entry in tools):
        arguments = tool["parameters"]["properties"]
        what = arguments.get("what")
        if what is None:
            yield tool["name"], None
        elif "enum" in what:
            yield from ((tool["name"], value) for value in what["enum"])
        else:
            told = what["description"].removeprefix("One of: ").split(".")[0]
            yield from ((tool["name"], value) for value in told.split(", "))


def test_every_tool_and_every_what_of_the_menu_has_its_row():
    asked = list(rows_of_the_menu())
    assert {tool for tool, _ in asked} == set(menu.BY_NAME)
    assert len([what for _, what in asked if what]) == 6 + 7
    for tool, what in asked:
        assert aloud.row(tool, what) in aloud.LINES, (tool, what)
        if what is not None:  # a row of its own, not the tool's
            assert aloud.row(tool, what) == f"{tool} {what}"


@pytest.mark.parametrize(
    "tool, what, row",
    [
        ("open", "email 2", "open"),
        ("open", "My Calendar", "open calendar"),
        ("open", "Close", "open close"),
        ("find", "pictures", "find"),
        ("find", " Emails ", "find emails"),
        ("teleport", None, None),
    ],
)
def test_a_what_is_read_as_a_person_would_write_it(tool, what, row):
    assert aloud.row(tool, what) == row


def test_the_line_said_last_is_not_said_next(monkeypatch):
    monkeypatch.setattr(aloud, "_last", {})
    lines = [aloud.pick("change", ()) for _ in range(40)]
    assert set(lines) == set(aloud.LINES["change"])
    assert all(one != next for one, next in pairwise(lines))
    # a row of one line has no other to take turns with
    assert [aloud.pick("find drafts", ()) for _ in range(2)] == list(
        aloud.LINES["find drafts"] * 2
    )
    assert aloud.pick("find drafts", aloud.LINES["find drafts"]) is None


def test_no_event_or_message_is_called_early():
    """`naming` is the one word for a step that is about to begin."""
    root = Path(__file__).parents[1]
    files = [root / "web" / "API.md", *(root / "src" / "assistant").rglob("*.py")]
    files += (root / "web" / "src").rglob("*.ts*")
    name = re.compile(r"""["'`]early["'`]|\bearly[:=]|\.early\b""")
    assert [path for path in files if name.search(path.read_text("utf-8"))] == []


# ---------- the turn ends without its answer ----------


@pytest.mark.parametrize("stopped", sorted(aloud.ENDINGS))
def test_a_turn_that_ends_without_its_answer_says_so(stage, stopped):
    heard = stage.play(named(0.5, *CALENDAR), step(1.0), done(2.0, stopped=stopped))

    assert said(heard) == [(0.5, FIRST), (2.0, aloud.ENDINGS[stopped])]


def test_what_was_written_before_the_end_is_said_first(stage):
    heard = stage.play(words(0.5, "Four, and then"), done(1.0, stopped="cut_off"))

    assert [text for _, text in said(heard)] == [
        "Four, and then",
        aloud.ENDINGS["cut_off"],
    ]


@pytest.mark.parametrize("stopped", ["cancelled", "taken_back"])
def test_a_turn_stopped_by_the_person_says_nothing_of_it(stage, stopped):
    assert stage.play(done(0.5, stopped=stopped)) == []


def test_every_sentence_a_turn_can_end_with_has_its_spoken_form():
    assert set(aloud.ENDINGS) == set(engine.ENDINGS)
