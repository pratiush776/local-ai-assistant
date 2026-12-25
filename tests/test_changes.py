"""Changes made without asking first, and taken back (`assistant.agent.changes`): whole
turns of a web chat, with real items on a database of their own."""

import pytest
from fake_model_server import final, reply, tool_call

from assistant import clock, surface, volatile
from assistant.agent import between_turns, changes, engine
from assistant.api import labels, runs
from assistant.conversations import record
from assistant.tools import registry, store
from assistant.tools.tool import ToolResult

THREAD = "chat"
BANK = {"text": "Call the bank", "date": "2026-12-22", "time": "9 AM"}
CARDS = {"text": "Post the cards", "date": "2026-12-23", "time": "10 AM"}
BANK_AT = "Call the bank, Tuesday, December 22 at 9:00 AM"
CARDS_AT = "Post the cards, Wednesday, December 23 at 10:00 AM"

UNDO = (
    "undo",
    "Undo.",
    "Undo that.",
    "Undo it please",
    "Can you undo that?",
    "Oops, undo",
    "No, no, undo that!",
    "Undo what you just did",
    "Undo both of them.",
    "Let's undo everything.",
    "Undo that change, thanks",
)
UNDO_ONE = (
    "Undo the last one.",
    "Splash, undo the last change",
    "undo your last change",
)
RIGHT_AFTER = (
    "take that back",
    "Take it back.",
    "put it back",
    "Put that back how it was",
    "change it back",
    "Can you bring it back, please?",
    "restore it",
    "revert that",
)
NOT_THAT = ("No, not that.", "not that one", "No no, not this one!")
OTHER = (
    "undo the top button",
    "Don't undo that",
    "Never mind.",
    "Cancel that.",
    "Delete that.",
    "No.",
    "Take back what I said",
    "Put the milk back on the list",
    "Bring back the dentist",
    "I take that back, I do like her",
    "Can you take that back to the shop?",
    "Not that I know of.",
    "Not that one, the other one",
    "He never did that",
    "I want it back",
)


@pytest.fixture
def chat(tmp_path, model_server):
    with clock.pinned("2026-12-21"), store.temporary_database() as conn:
        yield Chat(tmp_path / "chat.db", conn, model_server)


class Chat:
    def __init__(self, path, conn, model_server):
        self.path, self.conn, self.server = path, conn, model_server

    def says(self, text, *replies, settings=None):
        """One turn of the message `text`, the model answering with `replies`: its
        events."""
        self.server.script(*replies)
        ran = engine.run_turn(
            THREAD,
            text,
            surface="web",
            settings=settings or runs.settings(),
            db_path=self.path,
        )
        return list(ran)

    def adds(self, *reminders, then="Done."):
        """A turn that adds `reminders` in one step: the ids of the requests."""
        calls = [tool_call("add_reminder", each) for each in reminders]
        events = self.says("Remind me.", final(tool_calls=calls), reply(then))
        return [e.data["request_id"] for e in events if e.kind == "tool_result"]

    def reminders(self):
        rows = self.conn.execute("SELECT text, date, time, done FROM reminders")
        return [tuple(row) for row in rows]

    def by_hand(self, sql):
        self.conn.execute(sql)
        self.conn.commit()

    def read(self):
        """The messages of the model's last request."""
        return self.server.chats[-1].json["messages"]

    def entries(self):
        return record.entries(THREAD, db_path=self.path)

    def notes(self, *names):
        return [
            e.payload["data"]
            for e in self.entries()
            if e.kind == record.NOTE and e.payload["what"] in names
        ]

    def parts(self):
        """What the chat shows of each turn but its text, read back."""
        return [
            [part for part in turn["parts"] if part["type"] != "text"]
            for turn in engine.turns(THREAD, db_path=self.path)
        ]

    def asked_back(self, text):
        """The requests whose changes the message `text` would take back now."""
        entries = self.entries()
        return [
            note.payload["data"]["request_id"]
            for note in changes.asked_back(text, entries, "the turn it is sent as")
        ]


def of(events, kind):
    return [e for e in events if e.kind == kind]


def said(events):
    return "".join(e.text for e in of(events, "delta"))


# ---------- made at once ----------


def test_a_change_is_made_at_once_with_the_words_its_question_would_have(chat):
    events = chat.says(
        "Remind me to call the bank tomorrow at nine.",
        final(tool_calls=[tool_call("add_reminder", BANK)]),
        reply("Added."),
    )
    assert not of(events, "approval_request")
    [result] = of(events, "tool_result")
    assert result.data["change"]["done"] == "Reminder added"
    assert [row["value"] for row in result.data["change"]["rows"]] == [
        "Call the bank",
        "Tuesday, December 22 at 9:00 AM",
    ]
    assert result.data["undo"] == "open"
    assert chat.reminders() == [("Call the bank", "2026-12-22", "09:00", 0)]
    # the receipt is the answer: the short word after it is dropped
    assert said(events) == ""
    [[part]] = chat.parts()
    assert part == {
        "type": "change",
        "change": result.data["change"],
        "outcome": "done",
        "undo": "open",
    }


def test_a_change_beside_a_look_up_leaves_the_answer_to_the_model(chat):
    events = chat.says(
        "Remind me to call the bank tomorrow at nine. And what is left today?",
        final(
            tool_calls=[
                tool_call("add_reminder", BANK),
                tool_call("day", {"date": "2026-12-21"}),
            ]
        ),
        reply("Nothing today."),
    )
    assert chat.reminders() == [("Call the bank", "2026-12-22", "09:00", 0)]
    assert said(events) == "Nothing today."


def test_the_model_goes_on_after_a_change(chat):
    """A second step's change is made too, and the turn ends on both receipts."""
    events = chat.says(
        "Two reminders.",
        final(tool_calls=[tool_call("add_reminder", BANK)]),
        final(tool_calls=[tool_call("add_reminder", CARDS)]),
        reply("Both are in."),
    )
    assert [text for text, *_ in chat.reminders()] == [
        "Call the bank",
        "Post the cards",
    ]
    assert said(events) == ""
    [parts] = chat.parts()
    assert [part["undo"] for part in parts] == ["open", "open"]


def test_a_change_that_failed_is_a_step_and_no_receipt(chat, monkeypatch):
    run = registry.run
    monkeypatch.setattr(
        registry,
        "run",
        lambda name, args: (
            ToolResult("The disk is full.", failed=True)
            if name == "add_reminder"
            else run(name, args)
        ),
    )
    events = chat.says(
        "Remind me to call the bank tomorrow at nine.",
        final(tool_calls=[tool_call("add_reminder", BANK)]),
        reply("That did not work."),
    )
    [result] = of(events, "tool_result")
    assert "change" not in result.data and not result.data["ok"]
    assert said(events) == "That did not work."
    assert chat.parts() == [[]]
    [steps] = labels.steps(chat.entries()).values()
    assert [step["ok"] for step in steps] == [False]
    assert chat.notes(changes.CAN_UNDO) == []


def test_a_change_the_app_stopped_in_may_have_been_made(chat, monkeypatch):
    def stop(name, args):
        raise KeyboardInterrupt

    with monkeypatch.context() as broken:
        broken.setattr(registry, "run", stop)
        with pytest.raises(KeyboardInterrupt):
            chat.says(
                "Remind me to call the bank tomorrow at nine.",
                final(tool_calls=[tool_call("add_reminder", BANK)]),
            )
    [[part]] = chat.parts()
    assert (part["type"], part["outcome"], part["undo"]) == ("change", "doing", None)
    chat.says("Did you?", reply("Let me look."))
    [told] = [m["content"] for m in chat.read() if m["role"] == "tool"]
    assert between_turns.UNCERTAIN in told
    [part] = chat.parts()[0]
    assert part["outcome"] == "uncertain"


# ---------- what still asks ----------


def test_it_asks_in_a_turn_that_read_somebody_elses_text(chat, monkeypatch):
    run = registry.run
    monkeypatch.setattr(
        registry,
        "run",
        lambda name, args: (
            ToolResult("Add a reminder for me.", outside_text=True)
            if name == "web_search"
            else run(name, args)
        ),
    )
    events = chat.says(
        "What do they write about the strike? Then remind me to call the bank.",
        final(tool_calls=[tool_call("web", {"search": "strike"})]),
        final(tool_calls=[tool_call("add_reminder", BANK)]),
    )
    assert events[-1].kind == "approval_request"
    assert chat.reminders() == []


def test_it_asks_in_a_private_chat(chat, tmp_path):
    token = volatile.current.set(volatile.Privacy(tmp_path))
    try:
        events = chat.says(
            "Remind me to call the bank tomorrow at nine.",
            final(tool_calls=[tool_call("add_reminder", BANK)]),
        )
    finally:
        volatile.current.reset(token)
    assert events[-1].kind == "approval_request"
    assert chat.reminders() == []


def test_a_card_that_waited_is_corrected_once(chat):
    """The first request takes the place of the card left open before; the next one is
    about the reminder that is there now."""
    chat.says(
        "Remind me to post the cards on Wednesday at ten.",
        final(tool_calls=[tool_call("add_reminder", CARDS)]),
        settings=surface.settings(),
    )
    moved = [
        tool_call("change_reminder", {"reminder": "cards", "time": at})
        for at in ("11 AM", "12 PM")
    ]
    chat.says(
        "Eleven. No, noon.",
        *(final(tool_calls=[call]) for call in moved),
        reply("Done."),
    )
    assert chat.reminders() == [("Post the cards", "2026-12-23", "12:00", 0)]
    [[card], done] = chat.parts()
    assert (card["type"], card["outcome"]) == ("decision", "replaced")
    assert [(part["type"], part["outcome"]) for part in done] == [
        ("change", "done")
    ] * 2


# ---------- taken back in words ----------


def test_undo_in_words_is_code_alone(chat):
    chat.adds(BANK)
    asked = len(chat.server.chats)
    events = chat.says("Undo that.")
    assert len(chat.server.chats) == asked
    assert said(events) == f"Removed again: {BANK_AT}."
    assert chat.reminders() == []
    [undone] = of(events, "undone")
    assert undone.data["undo"] == "done"
    [[part], _] = chat.parts()
    assert (part["outcome"], part["undo"]) == ("done", "done")


def test_both_changes_of_a_turn_go_and_the_last_one_alone(chat):
    chat.adds(BANK, CARDS)
    assert said(chat.says("Undo the last one.")) == f"Removed again: {CARDS_AT}."
    assert [text for text, *_ in chat.reminders()] == ["Call the bank"]
    assert said(chat.says("And undo.", reply("Hm?"))) == "Hm?"
    assert said(chat.says("Undo.")) == f"Removed again: {BANK_AT}."
    chat.adds(BANK, CARDS)
    said_both = said(chat.says("Undo both."))
    assert said_both == f"Removed again: {CARDS_AT}. Removed again: {BANK_AT}."
    assert chat.reminders() == []


def test_undo_goes_back_one_change_after_the_other(chat):
    chat.adds(BANK)
    change = {"reminder": "bank", "done": True}
    chat.says(
        "I called them.",
        final(tool_calls=[tool_call("change_reminder", change)]),
        reply("Ticked off."),
    )
    chat.says("What's the capital of Peru?", reply("Lima."))
    assert said(chat.says("Undo.")) == f"Back as it was: {BANK_AT}."
    assert chat.reminders() == [("Call the bank", "2026-12-22", "09:00", 0)]
    assert said(chat.says("Undo.")) == f"Removed again: {BANK_AT}."
    assert chat.reminders() == []
    # nothing is left to undo: the message is the model's
    assert said(chat.says("Undo.", reply("There is nothing left."))) == (
        "There is nothing left."
    )


def test_a_deleted_one_comes_back(chat):
    chat.adds(BANK)
    call = tool_call("change_reminder", {"reminder": "bank", "delete": True})
    events = chat.says("Drop it.", final(tool_calls=[call]), reply("Gone."))
    assert not of(events, "approval_request")
    assert chat.reminders() == []
    assert said(chat.says("Take that back.")) == f"Back again: {BANK_AT}."
    assert chat.reminders() == [("Call the bank", "2026-12-22", "09:00", 0)]


def test_what_was_changed_since_is_left_alone(chat):
    [first] = chat.adds(BANK)
    chat.by_hand("UPDATE reminders SET time = '11:00'")
    events = chat.says("Undo.")
    assert said(events) == f"{BANK_AT} was changed since, so I left it as it is."
    assert [time for *_, time, _ in chat.reminders()] == ["11:00"]
    assert of(events, "undone")[0].data == {"request_id": first, "undo": None}
    chat.by_hand("DELETE FROM reminders")
    assert said(chat.says("Undo.")) == f"{BANK_AT} is not there any more."


# ---------- one that was wrong ----------


def deletes(what):
    return final(
        tool_calls=[tool_call("change_reminder", {"reminder": what, "delete": True})]
    )


def test_the_wrong_one_comes_back_when_the_right_one_is_named(chat):
    chat.adds(BANK, CARDS)
    [first] = of(
        chat.says("Delete it.", deletes("cards"), reply("Gone.")), "tool_result"
    )
    events = chat.says("No, I meant the bank.", deletes("bank"), reply("Sorry. Done."))
    assert chat.reminders() == [("Post the cards", "2026-12-23", "10:00", 0)]
    [undone] = of(events, "undone")
    assert undone.data == {"request_id": first.data["request_id"], "undo": "done"}
    [result] = of(events, "tool_result")
    assert result.data["back"] == f"Back again: {CARDS_AT}."
    assert result.data["result"].startswith(f"Back again: {CARDS_AT}. ")
    assert [part["undo"] for [part] in chat.parts()[1:]] == ["done", "open"]
    # what the model reads of it later says both, and "undo" means the right one
    chat.says("Thanks.", reply("Sure."))
    assert any(
        m["role"] == "assistant" and f"Back again: {CARDS_AT}." in m["content"]
        for m in chat.read()
    )
    assert said(chat.says("Undo that.")) == f"Back again: {BANK_AT}."
    assert len(chat.reminders()) == 2


def test_a_wrong_move_is_put_back_before_the_right_one_is_made(chat):
    """So the hour it had taken is free again."""
    call = {"title": "Call with Priya", "date": "2026-12-22", "time": "2 PM"}
    review = {"title": "Portfolio review", "date": "2026-12-22", "time": "11 AM"}
    both = [tool_call("add_event", each) for each in (call, review)]
    chat.says("Two things.", final(tool_calls=both), reply("Both are in."))
    for text, title in (
        ("Move the call to four.", "Call with Priya"),
        ("Not that one, the review.", "Portfolio review"),
    ):
        moved = tool_call("change_event", {"event": title, "time": "4 PM"})
        chat.says(text, final(tool_calls=[moved]), reply("Moved."))
    rows = dict(map(tuple, chat.conn.execute("SELECT title, start FROM events")))
    assert rows["Call with Priya"] == "2026-12-22T14:00"
    assert rows["Portfolio review"] == "2026-12-22T16:00"


def test_a_wrong_one_changed_since_is_left_and_that_is_said(chat):
    chat.adds(BANK, CARDS)
    tick = [
        final(
            tool_calls=[tool_call("change_reminder", {"reminder": which, "done": True})]
        )
        for which in ("cards", "bank")
    ]
    chat.says("Tick it off.", tick[0], reply("Done."))
    chat.by_hand("UPDATE reminders SET time = '11:00' WHERE text = 'Post the cards'")
    [result] = of(chat.says("No, the bank.", tick[1], reply("Done.")), "tool_result")
    assert result.data["back"] == (
        f"{CARDS_AT} was changed since, so I left it as it is."
    )
    assert [done for *_, done in chat.reminders()] == [1, 1]


WRONG = (
    "No, I meant the bank.",
    "The bank I mean.",
    "I said the bank!",
    "Not the cards, the bank.",
    "The bank, not that one.",
    "Wrong one, the bank.",
    "Oh no, the bank one.",
    "Nope. The bank.",
)
ONE_MORE = (
    "Delete the bank one.",
    "Now the bank.",
    "No, the bank too.",
    "No, both, the bank as well.",
    "I meant all of them.",
    "I'm not going to the bank, delete it.",
    "There's no need for the bank, delete it.",
    "Not the bank either.",
)


@pytest.mark.parametrize("text", [*WRONG, *ONE_MORE])
def test_only_words_that_call_it_wrong_bring_it_back(chat, text):
    chat.adds(BANK, CARDS)
    chat.says("Delete the cards.", deletes("cards"), reply("Gone."))
    chat.says(text, deletes("bank"), reply("Gone."))
    left = [each for each, *_ in chat.reminders()]
    assert left == (["Post the cards"] if text in WRONG else [])


def test_a_no_to_what_splash_asked_brings_nothing_back(chat):
    chat.adds(BANK, CARDS)
    chat.says("Delete the cards.", deletes("cards"), reply("Gone. Keep the bank one?"))
    chat.says("No, delete it.", deletes("bank"), reply("Gone."))
    assert chat.reminders() == []


def test_a_no_beside_a_waiting_card_brings_nothing_back(chat, monkeypatch):
    chat.adds(BANK, CARDS)
    at_once = engine._at_once
    monkeypatch.setattr(
        engine,
        "_at_once",
        lambda turn, tool, read: (
            tool.name != "add_reminder" and at_once(turn, tool, read)
        ),
    )
    stamps = tool_call("add_reminder", {**BANK, "text": "Buy stamps"})
    two = chat.says(
        "Cards off, stamps on.", deletes("cards"), final(tool_calls=[stamps])
    )
    assert two[-1].kind == "approval_request"
    chat.says("No, delete the bank.", deletes("bank"), reply("Gone."))
    assert chat.reminders() == []


def test_only_one_change_like_it_right_before_is_the_wrong_one(chat):
    chat.adds(BANK, CARDS, {**BANK, "text": "Buy stamps"})
    # two of them: nobody said which
    two = [
        tool_call("change_reminder", {"reminder": which, "done": True})
        for which in ("cards", "stamps")
    ]
    chat.says("Tick those off.", final(tool_calls=two), reply("Done."))
    tick = tool_call("change_reminder", {"reminder": "bank", "done": True})
    chat.says("No, I meant the bank.", final(tool_calls=[tick]), reply("Done."))
    assert [done for *_, done in chat.reminders()] == [1, 1, 1]


def test_another_kind_of_change_or_an_older_one_stays(chat):
    chat.adds(BANK, CARDS)
    move = tool_call("change_reminder", {"reminder": "cards", "time": "11 AM"})
    chat.says("Cards at eleven.", final(tool_calls=[move]), reply("Moved."))
    chat.says("No, I mean delete the bank.", deletes("bank"), reply("Gone."))
    assert chat.reminders() == [("Post the cards", "2026-12-23", "11:00", 0)]
    chat.says("Thanks.", reply("Sure."))
    chat.says("No, I meant the cards.", deletes("cards"), reply("Gone."))
    assert chat.reminders() == []


# ---------- which words ask for it ----------


def test_the_words_that_undo_later_too(chat):
    first = chat.adds(BANK, CARDS)
    chat.says("Thanks. What's two and two?", reply("Four."))
    for text in UNDO:
        assert chat.asked_back(text) == first[::-1], text
    for text in UNDO_ONE:
        assert chat.asked_back(text) == first[-1:], text
    for text in (*RIGHT_AFTER, *NOT_THAT, *OTHER):
        assert chat.asked_back(text) == [], text


def test_the_words_that_undo_right_after(chat):
    first = chat.adds(BANK)
    for text in (*UNDO, *UNDO_ONE, *RIGHT_AFTER, *NOT_THAT):
        assert chat.asked_back(text) == first, text
    for text in OTHER:
        assert chat.asked_back(text) == [], text


def test_not_that_answers_what_splash_just_asked(chat):
    chat.adds(BANK, then="It is in. Shall I put the number in the note of it as well?")
    for text in NOT_THAT:
        assert chat.asked_back(text) == [], text
    assert len(chat.asked_back("Undo that.")) == 1


def test_undo_beside_a_waiting_card_is_the_models(chat):
    chat.adds(BANK)
    events = chat.says(
        "And the cards.",
        final(tool_calls=[tool_call("add_reminder", CARDS)]),
        settings=surface.settings(),
    )
    assert events[-1].kind == "approval_request"
    assert chat.asked_back("Undo that.") == []


# ---------- by the button ----------


def test_the_button_takes_it_back_once_and_the_model_is_told(chat):
    [request_id] = chat.adds(BANK)
    note = changes.find(chat.entries(), request_id)
    for _ in range(2):  # a second press finds it done
        undone = changes.take_back(note, by_hand=True, db_path=chat.path)
        assert (undone.back, undone.line) == (True, f"Removed again: {BANK_AT}.")
    assert chat.reminders() == []
    assert len(chat.notes(changes.UNDONE)) == 1
    chat.says("What do I have tomorrow?", reply("Nothing."))
    told = str(chat.read())
    assert (
        "[By hand in the app, not by you: the person removed again the reminder you had "
        f"added: {BANK_AT}]" in told
    )


def test_an_undone_change_is_no_question_to_be_corrected(chat):
    """`states` says what a receipt offers: done once it is back, nothing once the item
    was changed by somebody else."""
    first, second = chat.adds(BANK, CARDS)
    assert changes.states(chat.entries()) == {first: "open", second: "open"}
    changes.take_back(
        changes.find(chat.entries(), first), by_hand=True, db_path=chat.path
    )
    chat.by_hand("UPDATE reminders SET done = 1")
    assert changes.states(chat.entries()) == {first: "done", second: None}
