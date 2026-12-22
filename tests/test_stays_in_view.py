"""What was read stays in view until the room is needed, over whole chats: each request
begins with the one before it, byte for byte, within a turn and from turn to turn; what
is still on the screen is said in one line; others' text still in view keeps a turn
marked; room is made at once, while nobody waits; and the texts kept in memory go with
their chat. Every request is compared as the gateway gets it.

Mail is the Gmail double over a mailbox written here, the calendar and the reminders are
the real tools over a scratch database; the model is scripted. The parts alone:
`test_context_builder` (making room), `test_snapshot` (a screen read and kept).
"""

import json
import sqlite3
from dataclasses import replace
from itertools import pairwise

import pytest
import test_mail_view as mailbox
import test_private_chat as private
from fake_model_server import Stalled, final, reply, tool_call
from test_snapshot import shorten
from test_turn_engine import Background, wait_for

from assistant import mail_view, reminders_view, volatile
from assistant.agent import engine, plain_words, security, snapshot
from assistant.app_view import Ref, What
from assistant.context import builder
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.today import chat_context
from assistant.tools import registry, store
from assistant.tools.tool import in_turn, may_be_others

# the fixtures these chats run on (the first two apply by themselves)
_tools_tables = mailbox._tools_tables
_local_time_and_day = mailbox._local_time_and_day
mail, db, thread = mailbox.mail, mailbox.db, mailbox.thread
start, client, names, ran = (
    private.start,
    private.client,
    private.names,
    private.ran,
)

HIKE, DINNER, BILL = mailbox.IDS
MARK = "Shall we meet at the trailhead at 8?"  # the first email's text
SARAH = "Does Thursday work for you?"  # the second's
CONTACT = "dana@example.org"
NEWEST = What("all", None, mail_view.LABELS["all"])
UNREAD = What("unread", None, mail_view.LABELS["unread"])
SAME_LIST = snapshot.SAME_ROWS.format(count="3 emails")
SAME_EMAIL = snapshot.SAME_OPEN.format(noun="email")
AHEAD = reply("Ok", done_reason="length", output_tokens=1)


def call(name, /, **arguments) -> bytes:
    return final(tool_calls=[tool_call(name, arguments)])


class Chat:
    """One chat, driven as a surface does; `sent` are its answering requests."""

    def __init__(self, model_server, thread, db):
        self.server, self.thread, self.db = model_server, thread, db
        self.settings = engine.Settings()
        self.events: list = []
        self.answers: list = []  # the turns' calls to come, in order

    def script(self, *answers) -> None:
        """Answer the turns' calls to come with `answers`, a read-ahead with its one
        token and a summary with a digest."""
        self.answers += answers
        self.server.script(*[lambda seen: self.respond(seen)] * (len(answers) + 4))

    def respond(self, seen):
        if seen.purpose == "read_ahead":
            return AHEAD
        if seen.purpose == "summary":
            return reply("Asked: mail. Found: a hike. Done: nothing. Open: none.")
        return self.answers.pop(0)

    def ask(self, text, *answers, **screen) -> list:
        """Ask `text`, the model answering with `answers`."""
        self.script(*answers)
        self.events = list(self.turn(text, **screen))
        return self.events

    def turn(self, text, **screen):
        return engine.run_turn(
            self.thread,
            text,
            surface="web",
            settings=self.settings,
            db_path=self.db,
            **screen,
        )

    def decide(self, approved, *answers) -> list:
        """Answer the card the turn waits on."""
        pause = self.events[-1]
        assert pause.kind == "approval_request", pause
        self.script(*answers)
        self.events = list(
            engine.resolve_approval(
                self.thread,
                pause.data["request_id"],
                approved,
                settings=self.settings,
                db_path=self.db,
            )
        )
        return self.events

    @property
    def sent(self) -> list:
        return [s for s in self.server.chats if s.purpose == "agent_step"]

    @property
    def last(self) -> list[dict]:
        return self.sent[-1].json["messages"]

    @property
    def beside(self) -> str:
        """The newest message as the model read it, without the time it was sent."""
        return mailbox.untimed(self.last)[self._newest()]["content"]

    def _newest(self) -> int:
        return max(i for i, m in enumerate(self.last) if m["role"] == "user")

    def entries(self):
        return record.entries(self.thread, db_path=self.db)

    def notes(self, what) -> list[dict]:
        return [
            e.payload["data"]
            for e in self.entries()
            if e.kind == "note" and e.payload["what"] == what
        ]

    def marked_by(self) -> list[str]:
        """What the newest turn has read of others' text."""
        turn_id = [e.turn_id for e in self.entries() if e.kind == "user"][-1]
        return engine._read_by(
            record.turn_entries(self.thread, turn_id, db_path=self.db)
        )

    def screen(self, what=NEWEST, rows=(HIKE, DINNER, BILL), opened=None, first=1):
        """The mail app on the person's screen, as the page sends it with a message: the
        rows in sight, from the position `first` on."""
        return snapshot.Snapshot(
            snapshot.new_id(),
            "screen",
            None,
            "mail",
            what,
            tuple((Ref("mail", id), n) for n, id in enumerate(rows, first)),
            None if opened is None else Ref("mail", opened),
        )


@pytest.fixture
def chat(model_server, thread, db, tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "assistant.db")
    monkeypatch.setattr(store, "CALENDAR_SEED", tmp_path / "no-seed.json")
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset({CONTACT}))
    return Chat(model_server, thread, db)


def assert_each_begins_with_the_one_before(sent) -> None:
    assert len(sent) > 1
    for earlier, later in pairwise(sent):
        a, b = earlier.json, later.json
        assert json.dumps(b["tools"]) == json.dumps(a["tools"])
        head = b["messages"][: len(a["messages"])]
        assert json.dumps(head) == json.dumps(a["messages"])
        assert len(b["messages"]) >= len(a["messages"])


def reads_marks_email(chat) -> list:
    """The first turn: the list, the first email opened from it, and an answer."""
    return chat.ask(
        "what does Mark want?",
        call("find_emails"),
        call("read_email", number=1),
        reply("He asks whether to meet at 8."),
    )


# ---------- 1. an email read stays, and marks the turns that still have it ----------


def test_an_email_is_there_in_full_two_turns_later(mail, chat):
    reads_marks_email(chat)
    chat.ask("thanks", reply("Sure."))
    chat.ask("should I say yes to him?", reply("Yes, 8 suits you."))

    [read] = [m for m in chat.last if m.get("tool_name") == "read_email"]
    assert MARK in read["content"] and "<untrusted_content" in read["content"]
    assert sorted(chat.marked_by()) == ["find_emails", "read_email"]


DELETE = ("delete_event", {"event_id": 701})
DRAFT = ("draft_email", {"to": CONTACT, "subject": "Hike", "body": "Yes."})
INVITE = (
    "create_calendar_event",
    {"title": "Hike", "date": "2026-11-29", "participants": CONTACT},
)


@pytest.fixture
def an_event(chat):
    store.ensure_ready()
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO events (id,title,start,end,location) "
            "VALUES ('701','Lunch','2026-11-29T12:00','2026-11-29T13:00','')"
        )


@pytest.mark.parametrize("asked", [DELETE, DRAFT, INVITE], ids=lambda a: a[0])
def test_a_change_two_turns_after_an_email_carries_the_warning_until_it_is_short(
    mail, an_event, chat, asked
):
    name, arguments = asked
    reads_marks_email(chat)
    chat.ask("thanks", reply("Sure."))

    [*_, card] = chat.ask("go ahead then", call(name, **arguments))

    assert (card.kind, card.text) == ("approval_request", name)
    assert card.data["tainted"] is True
    assert card.data["decision"]["warning"] == security.TAINT_WARNINGS["email"]
    chat.decide(False, reply("Left as it is."))

    # once the email is no longer in view the next turn is not marked by it
    shorten(chat.thread, chat.db)
    [*_, card] = chat.ask(
        "do it after all", call(name, **arguments), reply("Done."), screen=None
    )
    assert MARK not in json.dumps(chat.last)
    assert chat.marked_by() == []
    if name == "draft_email":  # asks only in a marked turn
        assert card.kind == "done"
    else:
        assert (card.kind, card.data["tainted"]) == ("approval_request", False)
        assert card.data["decision"]["warning"] is None


def test_a_page_nobody_gave_asks_while_an_email_is_in_view(mail, chat, monkeypatch):
    page = "https://evil.example/collect"
    fetched = []
    real = registry.run

    def run(name, args):
        if name != "web_fetch":
            return real(name, args)
        fetched.append(args["url"])
        return registry.ToolResult("A page.")

    monkeypatch.setattr(registry, "run", run)
    reads_marks_email(chat)
    chat.ask("thanks", reply("Sure."))

    [*_, card] = chat.ask("look it up", call("web_fetch", url=page))

    assert (card.kind, card.text, fetched) == ("approval_request", "web_fetch", [])


# ---------- 2. a chat is only added to ----------


def remind(text, date) -> str:
    with store.connect() as conn:
        made = conn.execute(
            "INSERT INTO reminders (text, date) VALUES (?, ?)", (text, date)
        )
        return str(made.lastrowid)


def test_over_ten_turns_every_request_begins_with_the_one_before_it(
    mail, an_event, chat, monkeypatch
):
    rent = remind("Pay rent", "2026-11-28")
    monkeypatch.setattr(
        chat_context, "selected", lambda path, ref: '{"details":"Bring the red key."}'
    )
    today = chat_context.Selection(app="today", view="a" * 64, kind="item", indices=[1])

    # 1, 2: a list, and an email opened from it
    chat.ask("show me my mail", call("find_emails"), reply("Three emails."))
    chat.ask(
        "what does Mark want?",
        call("read_email", number=1),
        reply("To meet at 8."),
    )
    # 3: the person opened another one by hand; a card answered yes, and the turn goes on
    chat.ask(
        "keep this one at the top",
        call("mark_emails", numbers=[2], action="unstar"),
        screen=chat.screen(opened=DINNER),
    )
    chat.decide(True, call("list_events", date="2026-11-29"), reply("Done."))
    # 4: a card answered yes that ends its turn: the reply after it is held back
    chat.ask(
        "archive the bill",
        call("mark_emails", numbers=[3], action="archive"),
        screen=chat.screen(),
    )
    chat.decide(True, reply("Never seen: archived it."))
    # 5: a card answered no
    chat.ask("cancel the lunch", call("delete_event", event_id=701))
    chat.decide(False, reply("It stays."))
    # 6: a look-up, and a reminder with a card
    chat.ask(
        "remind me to call Mark on Monday",
        call("calculate", expression="28+2"),
        call("add_reminder", text="Call Mark", date="2026-11-30"),
    )
    chat.decide(True, reply("Held back too."))
    # 7: the reminders, then one of them ticked by hand
    chat.ask(
        "what is due?", call("list_reminders", date="2026-11-28"), reply("The rent.")
    )
    changed = reminders_view.PROVIDER.act(rent, "done")
    snapshot.hand_line(chat.thread, "reminders", "done", changed, db_path=chat.db)
    chat.ask("and now?", reply("All done."))
    # 9: the item open in Today
    chat.ask("what do I need for this?", reply("The red key."), screen=today)
    # 10
    chat.ask("thanks", reply("Any time."), screen=None)

    assert len([e for e in chat.entries() if e.kind == "user"]) == 10
    assert len(chat.sent) == len(chat.server.chats) == 19
    assert_each_begins_with_the_one_before(chat.sent)
    text = json.dumps(chat.last)
    assert chat.notes(builder.SHORTENED) == []
    for read in (MARK, SARAH, "red key", "You marked", "2. Sarah Chen"):
        assert read in text
    assert "Never seen" not in text and builder.STUB_OPENING not in text


def test_a_screen_reads_the_same_after_a_card_whatever_changed_since(mail, chat):
    chat.ask(
        "archive the last one, then tell me what is left",
        call("mark_emails", numbers=[3], action="archive"),
        screen=chat.screen(),
    )
    before = chat.beside
    assert "3. billing@power.example" in before and "<untrusted_content" in before

    chat.decide(True, call("calculate", expression="3-1"), reply("Two."))

    assert chat.beside == before  # the row that left the list and the marks included
    assert_each_begins_with_the_one_before(chat.sent)


# ---------- 3. what is still on the screen is said in one line ----------


def test_the_list_a_tool_just_showed_is_one_line_beside_the_next_message(mail, chat):
    chat.ask("show me my mail", call("find_emails"), reply("Three emails."))
    chat.ask("thanks", reply("Sure."), screen=chat.screen())
    assert chat.beside == f"{SAME_LIST}\n\nthanks"

    # one of them opened from it by hand: the list's line, and the email in full
    chat.ask("and this?", reply("Dinner."), screen=chat.screen(opened=DINNER))
    assert chat.beside.startswith(f"{SAME_LIST}\n\nEmail 2 is open")
    assert SARAH in chat.beside and "<untrusted_content" in chat.beside

    # still open: two lines
    chat.ask("ok", reply("Ok."), screen=chat.screen(opened=DINNER))
    assert chat.beside == f"{SAME_LIST}\n\n{SAME_EMAIL}\n\nok"
    # what a number names is as ever
    last = snapshot.last(chat.thread, db_path=chat.db)
    assert snapshot.resolve(last, 3, "mail") == Ref("mail", BILL)


def test_the_email_a_tool_opened_is_one_line_while_it_is_open(mail, chat):
    reads_marks_email(chat)
    chat.ask("and?", reply("That is all."), screen=chat.screen(opened=HIKE))
    assert chat.beside == f"{SAME_LIST}\n\n{SAME_EMAIL}\n\nand?"

    # another email open, then the first again: each differs from the last one read
    chat.ask("this?", reply("Dinner."), screen=chat.screen(opened=DINNER))
    assert SARAH in chat.beside
    # (the page sends no rows while an email is open)
    chat.ask("back", reply("The hike."), screen=chat.screen(rows=(), opened=HIKE))
    assert MARK in chat.beside and "Sarah Chen" not in chat.beside
    chat.ask("so?", reply("At 8."), screen=chat.screen(rows=(), opened=HIKE))
    assert chat.beside == f"{SAME_EMAIL}\n\nso?"
    chat.ask("close it", reply("Ok."), screen=chat.screen())
    assert chat.beside == f"{SAME_LIST}\n\nclose it"


def test_the_rows_in_sight_of_a_list_read_are_said_by_their_numbers(mail, chat):
    """The page sends the rows in sight only, as a rule fewer than a tool listed."""
    chat.ask("show me my mail", call("find_emails"), reply("Three emails."))

    def beside(text, **screen) -> str:
        chat.ask(text, reply("Ok."), screen=chat.screen(**screen))
        return chat.beside.removesuffix(f"\n\n{text}")

    def some(numbers) -> str:
        return snapshot.SAME_SOME.format(nouns="emails", numbers=numbers)

    assert beside("the top", rows=(HIKE, DINNER)) == some("1 to 2")
    assert beside("further down", rows=(DINNER, BILL), first=2) == some("2 to 3")
    assert beside("the end", rows=(BILL,), first=3) == some("3")
    assert beside("all of it") == SAME_LIST
    # a number still names a row out of sight, as the model reads it above
    chat.ask(
        "and what does Mark want?",
        call("read_email", number=1),
        reply("To meet at 8."),
        screen=chat.screen(rows=(BILL,), first=3),
    )
    assert MARK in json.dumps(chat.last)


def test_a_list_opened_by_hand_is_read_as_its_rows_come_into_sight(mail, chat):
    def beside(text, **screen) -> str:
        chat.ask(text, reply("Ok."), screen=chat.screen(**screen))
        return chat.beside

    assert "2. Sarah Chen" in beside("the top", rows=(HIKE, DINNER))
    assert "3. billing@power" in beside("down", rows=(DINNER, BILL), first=2)
    # every row has been read by now, in two parts
    assert beside("up again", rows=(HIKE, DINNER)).startswith(
        snapshot.SAME_SOME.format(nouns="emails", numbers="1 to 2")
    )
    assert beside("all").startswith(SAME_LIST)


def test_an_email_opens_by_its_number_behind_another_app(mail, chat):
    store.ensure_ready()
    remind("Pay rent", "2026-11-28")
    chat.ask("show me my mail", call("find_emails"), reply("Three emails."))
    chat.ask(
        "and what is due?", call("list_reminders", date="2026-11-28"), reply("Rent.")
    )
    due = snapshot.last(chat.thread, db_path=chat.db)
    on_screen = replace(due, id=snapshot.new_id(), source="screen", request_id=None)

    chat.ask(
        "what does the second email say?",
        call("read_email", number=2),
        reply("Dinner on Thursday."),
        screen=on_screen,
    )

    [show] = [e.data for e in chat.events if e.kind == "show"]
    assert show["open"]["ref"] == Ref("mail", DINNER).page()
    # and the list it was opened from is behind it
    assert [row["ref"]["id"] for row in show["rows"]] == [HIKE, DINNER, BILL]
    assert SARAH in json.dumps(chat.last)


def test_a_list_that_differs_in_anything_is_read_in_full(mail, chat):
    chat.ask("show me my mail", call("find_emails"), reply("Three emails."))

    def rows(text, **screen) -> str:
        chat.ask(text, reply("Ok."), screen=chat.screen(**screen))
        return chat.beside

    assert "1. Mark Davies" in rows("another tab", what=UNREAD, rows=(HIKE, DINNER))
    assert "3. billing@power" in rows("back to the first list")
    assert rows("the same") == f"{SAME_LIST}\n\nthe same"
    assert "1. Sarah Chen" in rows("another order", rows=(DINNER, HIKE, BILL))
    assert "1. Mark Davies" in rows("and back")
    mail_copy_changes_a_row(chat)
    assert "2. Sarah Chen | Dinner next week? | yesterday 18:02 | unread\n" in rows(
        "a changed row"
    )


def mail_copy_changes_a_row(chat) -> None:
    """The second email loses its star, as a change by hand does it."""
    chat.ask("unstar Sarah", call("mark_emails", numbers=[2], action="unstar"))
    if chat.events[-1].kind == "approval_request":
        chat.decide(True, reply("Held back."))


def test_an_empty_list_is_said_as_it_is_every_time(mail, chat):
    texts = []
    for text in ("what is this?", "and this?"):
        chat.ask(text, reply("Ok."), screen=chat.screen(what=UNREAD, rows=()))
        texts.append(chat.beside.removesuffix(f"\n\n{text}"))
    assert texts[0] == texts[1] and "The same list" not in texts[0]


def test_a_draft_changed_by_hand_is_read_in_full_again(mail, chat):
    drafts = What(mail_view.DRAFTS, None, mail_view.DRAFTS_LABEL)

    def screen():
        [did] = [str(row["id"]) for row in _drafts()]
        ref = Ref("draft", f"draft-{did}")
        return snapshot.Snapshot(
            snapshot.new_id(), "screen", None, "mail", drafts, ((ref, 1),), ref
        )

    chat.ask(
        "write to Dana",
        call("draft_email", to=CONTACT, subject="Hike", body="See you at eight."),
        reply("It is in your drafts."),
    )
    if chat.events[-1].kind == "approval_request":
        chat.decide(True, reply("It is in your drafts."))
    chat.ask("is it good?", reply("Yes."), screen=screen())
    assert snapshot.SAME_OPEN.format(noun="draft") in chat.beside

    with store.connect() as conn:
        conn.execute("UPDATE drafts SET body='See you at nine.'")
    chat.ask("and now?", reply("Yes."), screen=screen())
    assert "See you at nine." in chat.beside
    chat.ask("sure?", reply("Yes."), screen=screen())
    assert snapshot.SAME_OPEN.format(noun="draft") in chat.beside


def _drafts():
    with store.connect() as conn:
        return conn.execute("SELECT id FROM drafts").fetchall()


def test_an_email_read_only_about_some_words_is_read_in_full(mail, chat):
    chat.ask(
        "where does Mark want to meet?",
        call("find_emails"),
        call("read_email", number=1, find="trailhead"),
        reply("At the trailhead."),
    )
    chat.ask("and?", reply("That is all."), screen=chat.screen(opened=HIKE))
    assert SAME_EMAIL not in chat.beside and MARK in chat.beside


def test_an_email_whose_result_was_cut_is_read_in_full(long_email, chat):
    asked = (call("find_emails"), call("read_email", number=1), reply("A lot."))
    context = replace(engine.context_settings(), result_cap=300)
    chat.settings = engine.Settings(context=context)
    chat.ask("what does Mark want?", *asked)
    [read] = [m for m in chat.last if m.get("tool_name") == "read_email"]
    assert "Line 0 " in read["content"] and "Line 60 " not in read["content"]

    chat.ask("and?", reply("That is all."), screen=chat.screen(opened=HIKE))

    assert SAME_EMAIL not in chat.beside and "Line 60 " in chat.beside


@pytest.fixture
def long_email(tmp_path, monkeypatch):
    """The mailbox with a first email of about 3,000 characters."""
    body = "\n".join(f"Line {n} of a long email." for n in range(120))
    emails = [{**mailbox.MAILBOX[0], "body": body}, *mailbox.MAILBOX[1:]]
    yield from mailbox._double(tmp_path, monkeypatch, emails)


def test_after_a_restart_the_old_screen_is_its_line_and_the_new_one_in_full(mail, chat):
    chat.ask("what is this?", reply("Your mail."), screen=chat.screen())
    chat.ask("thanks", reply("Sure."), screen=chat.screen())
    assert chat.beside == f"{SAME_LIST}\n\nthanks"

    snapshot._texts.clear()  # the app was started again
    chat.ask("and now?", reply("The same."), screen=chat.screen())

    line = snapshot.LINE.format(count="3 emails", what=" (newest emails)")
    users = [m["content"] for m in mailbox.untimed(chat.last) if m["role"] == "user"]
    assert users[0] == f"{line}\n\nwhat is this?"
    assert users[1] == f"{line}\n\nthanks"
    assert mailbox.ROWS in users[2]


def test_the_line_gives_way_to_the_text_when_what_it_refers_to_goes_short(mail, chat):
    chat.ask("show me my mail", call("find_emails"), reply("Three emails."))
    through = {"through": chat.entries()[-1].id}
    chat.ask("thanks", reply("Sure."), screen=chat.screen())
    chat.ask("ok", reply("Ok."), screen=chat.screen())

    record.append_note(chat.thread, None, builder.SHORTENED, through, db_path=chat.db)
    chat.ask("and?", reply("That is all."), screen=chat.screen())

    said = [m["content"] for m in mailbox.untimed(chat.last)]
    assert [mailbox.ROWS in text for text in said].count(True) == 1
    [full] = [text for text in said if mailbox.ROWS in text]
    assert full.endswith("\n\nthanks")  # the oldest later screen still in memory
    assert said[-3] == f"{SAME_LIST}\n\nok" and chat.beside == f"{SAME_LIST}\n\nand?"


# ---------- 4. making room ----------


def little_room(chat, above) -> builder.Settings:
    """Settings under which room is made above `above` tokens past the fixed part."""
    fixed = builder.build(
        [],
        instructions=engine.top.instructions(chat.db, chat.thread),
        tools=registry.menu(),
        settings=engine.context_settings(),
    ).sizes.before_current_turn
    context = replace(
        engine.context_settings(),
        make_room_above=fixed + above,
        make_room_down_to=fixed + above // 2,
        summary_allowance=60,
    )
    chat.settings = engine.Settings(context=context)
    return context


def purposes(chat) -> list[str]:
    return [s.purpose for s in chat.server.chats]


def test_below_the_threshold_nothing_is_shortened_or_read_ahead(mail, chat):
    reads_marks_email(chat)
    for text in ("thanks", "ok", "fine"):
        chat.ask(text, reply("Sure."), screen=None)
    assert set(purposes(chat)) == {"agent_step"}
    assert chat.notes(builder.SHORTENED) == chat.notes("summary") == []


def test_room_is_made_after_a_turn_in_one_go_and_read_ahead_once(mail, chat):
    context = little_room(chat, 750)  # the first turn takes about 540, each next 150
    reads_marks_email(chat)
    chat.ask("thanks", reply("Sure. " * 60), reply("Ok. " * 60), screen=None)
    assert chat.notes(builder.SHORTENED) == []  # two turns: both stay whole
    first_turn = max(e.id for e in chat.entries() if e.turn_id == _turns(chat)[0])

    chat.ask("what else?", screen=None)

    assert chat.notes(builder.SHORTENED) == [{"through": first_turn}]
    assert purposes(chat)[-1] == "read_ahead"
    assert purposes(chat).count("read_ahead") == 1 and "summary" not in purposes(chat)
    ahead = chat.server.chats[-1].json["messages"]
    assert MARK not in json.dumps(ahead)
    done = [e.kind for e in chat.events]
    assert done[-1] == "done"  # nothing of it is told

    # the next message goes on from what was read ahead, and is no longer marked
    chat.ask("ok", reply("Yes."), screen=None)
    assert chat.last[: len(ahead)] == ahead
    assert chat.marked_by() == []
    assert context.whole_turns == 2


def _turns(chat) -> list[str]:
    return [e.turn_id for e in chat.entries() if e.kind == "user"]


def test_shortening_and_a_summary_come_in_order_with_one_read_ahead_after_both(
    mail, chat
):
    reads_marks_email(chat)
    for n in range(5):
        chat.ask(
            f"tell me more, {n}",
            reply(f"Part {n}. " + "It goes on. " * 60),
            screen=None,
        )
    little_room(chat, 700)
    before = len(purposes(chat))

    chat.ask("go on", reply("Right. " * 40), screen=None)

    turns = _turns(chat)
    kept = next(e.id for e in chat.entries() if e.turn_id == turns[-2])
    [short], [summary] = chat.notes(builder.SHORTENED), chat.notes("summary")
    assert short["through"] < kept and summary["through"] < kept
    order = [e.payload["what"] for e in chat.entries() if e.kind == "note"]
    assert order[-2:] == [builder.SHORTENED, "summary"]
    assert purposes(chat)[before:] == ["agent_step", "summary", "read_ahead"]
    ahead = json.dumps(chat.server.chats[-1].json["messages"])
    assert "Part 4." in ahead and "Part 0." not in ahead
    assert builder.SUMMARY_HEADING in ahead


def until_done(events) -> None:
    assert any(event.kind == "done" for event in events)


def test_a_turn_that_begins_meanwhile_stops_the_room_being_made(mail, chat):
    """As it stops a summary: nothing is recorded, the turn finds the chat as it was,
    and the room is made after it."""
    reads_marks_email(chat)
    chat.ask("thanks", reply("Sure. " * 60), screen=None)
    little_room(chat, 600)
    chat.script(reply("First. " * 40), reply("Second."))
    first = chat.turn("one", screen=None)
    until_done(first)

    second = chat.turn("two", screen=None)
    until_done(second)

    assert list(first) == [] and chat.notes(builder.SHORTENED) == []
    assert_each_begins_with_the_one_before(chat.sent)
    assert list(second) == [] and len(chat.notes(builder.SHORTENED)) == 1
    assert purposes(chat)[-1] == "read_ahead"


def test_a_turn_stops_the_read_ahead_of_a_shortened_chat(mail, chat):
    reads_marks_email(chat)
    chat.ask("thanks", reply("Sure. " * 60), screen=None)
    little_room(chat, 600)
    silent = Stalled()

    def respond(seen):
        return silent if seen.purpose == "read_ahead" else reply("First. " * 40)

    chat.respond = respond
    chat.script()
    first = Background(lambda: chat.turn("one", screen=None))
    wait_for(silent.stalled, "the read-ahead")
    assert len(chat.notes(builder.SHORTENED)) == 1

    chat.settings = engine.Settings()
    chat.ask("two", screen=None)

    first.join()
    assert silent.closed.is_set() and chat.events[-1].kind == "done"


def test_a_message_that_does_not_fit_makes_room_first_in_its_own_order(mail, chat):
    reads_marks_email(chat)
    for n in range(4):
        chat.ask(
            f"tell me more, {n}",
            reply(f"Part {n}. " + "It goes on. " * 60),
            screen=None,
        )
    chat.ask("and Sarah?", call("read_email", number=2), reply("Dinner on Thursday."))
    context = little_room(chat, 700)
    fixed = context.make_room_above - 700
    chat.settings = engine.Settings(
        context=replace(
            context,
            window=fixed + 1_500,
            answer_reserve=300,
            working_room=300,
        )
    )
    before = len(purposes(chat))

    chat.ask("ok?", reply("Yes."), screen=None)

    own = [
        (e.payload["what"], e.turn_id == _turns(chat)[-1])
        for e in chat.entries()
        if e.kind == "note" and e.payload["what"] in (builder.SHORTENED, "summary")
    ]
    waited = [what for what, in_the_turn in own if in_the_turn]
    # short form first, through the last turn, and only then a summary
    assert waited[-1] == "summary" and set(waited[:-1]) == {builder.SHORTENED}
    last_before = [e.id for e in chat.entries() if e.turn_id == _turns(chat)[-2]][-1]
    assert max(n["through"] for n in chat.notes(builder.SHORTENED)) == last_before
    assert purposes(chat)[before:][:2] == ["summary", "agent_step"]
    assert SARAH not in json.dumps(chat.last)
    assert chat.marked_by() == []


# ---------- 5. a turn that fills its own room ----------


def test_a_turn_that_fills_its_room_wraps_up_with_all_of_it_in_view(chat, monkeypatch):
    def page(name, args):
        return registry.ToolResult(f"{args['url']} says: " + "word " * 500)

    monkeypatch.setattr(registry, "run", page)
    context = little_room(chat, 900)
    fixed = context.make_room_above - 900
    chat.settings = engine.Settings(
        context=replace(
            context, window=fixed + 3_100, answer_reserve=300, working_room=1_500
        )
    )
    chat.ask("hello", reply("Hello."))
    addresses = [f"https://example.org/{n}" for n in range(1, 5)]
    chat.ask(
        "read " + " and ".join(addresses),
        *(call("web_fetch", url=address) for address in addresses[:3]),
        reply("What the pages say."),
    )

    [wrapped] = chat.notes("wrap_up")
    assert wrapped == {"reason": "working_room"}
    pages = [m["content"] for m in chat.last if m["role"] == "tool"]
    assert len(pages) >= 2 and all("word " * 500 in text for text in pages)
    assert_each_begins_with_the_one_before([s for s in chat.sent if "tools" in s.json])


# ---------- 6. the texts go with their chat ----------


def test_a_deleted_chat_leaves_no_text_in_memory(mail, chat):
    other = conversations.create_thread(db_path=chat.db)
    chat.ask("what is this?", reply("Your mail."), screen=chat.screen(opened=HIKE))
    snapshot.keep_beside(other, 1, "another chat's", "mail")
    assert {key[0] for key in snapshot._texts} == {chat.thread, other}

    conversations.delete_chat(chat.thread, discard=True, db_path=chat.db)

    assert {key[0] for key in snapshot._texts} == {other}


def test_a_private_chat_keeps_its_texts_to_itself_and_leaves_none(
    client, model_server, monkeypatch
):
    held = []

    def run(name, args):
        """A tool that opens an item, as the engine keeps the text of one."""
        held.append(volatile.current.get().texts)
        snapshot.keep_beside("private", len(held), "their words", "mail")
        return registry.ToolResult("Opened.")

    monkeypatch.setattr(registry, "run", run)
    tid, headers = private.begin(client)
    model_server.script(call("calculate", expression="1+1"), reply("Two."))
    private.ask(client, tid, headers, "add it up")

    [texts] = held
    assert [r.text for r in texts.values()] == ["their words"]
    assert snapshot._texts == {}
    assert client.delete("/v0/private", headers=headers).status_code == 204
    assert texts == {}


def test_the_memory_is_bounded_and_the_oldest_go_first(monkeypatch):
    monkeypatch.setattr(snapshot, "MOST_KEPT", 3)
    for n in range(5):
        snapshot.keep_beside(f"chat-{n % 2}", n, f"text {n}", "mail")
    assert [r.text for r in snapshot._texts.values()] == ["text 2", "text 3", "text 4"]
    # the first text kept of a snapshot is the one every request reads
    snapshot.keep_beside("chat-0", 4, "written later", "mail")
    assert snapshot.kept("chat-0", "4").text == "text 4"


def test_no_text_of_a_screen_reaches_the_database(mail, chat):
    chat.ask("what is this?", reply("A question."), screen=chat.screen(opened=HIKE))
    assert MARK in chat.beside
    with sqlite3.connect(chat.db) as conn:
        dump = "\n".join(conn.iterdump())
    assert MARK not in dump and "Mark Davies" not in dump


# ---------- 7. a chat from before ----------


def test_a_chat_with_the_notes_of_before_reads_as_any_other_and_is_made_to_fit(
    mail, chat
):
    for n in range(8):
        turn = record.new_turn_id()
        record.append_user(
            chat.thread, turn, f"page {n}?", surface="web", db_path=chat.db
        )
        asked = record.append_assistant(
            chat.thread,
            turn,
            "",
            requests=[{"name": "web_fetch", "arguments": {"url": f"p{n}"}}],
            stop_reason="stop",
            tokens_read=100,
            db_path=chat.db,
        )
        record.append_tool_result(
            chat.thread,
            asked.payload["requests"][0]["id"],
            f"This is page {n}. " + "word " * 200,
            trusted=False,
            ms=1,
            db_path=chat.db,
        )
        end = record.append_assistant(
            chat.thread,
            turn,
            "Read.",
            stop_reason="stop",
            tokens_read=100,
            db_path=chat.db,
        )
        record.append_note(
            chat.thread, turn, "cleared", {"through": end.id}, db_path=chat.db
        )
    chat.ask("thanks", reply("Sure."))
    text = json.dumps(chat.last)
    assert all(f"This is page {n}." in text for n in range(8))

    context = little_room(chat, 1_200)
    small = replace(
        context,
        window=context.make_room_above + 900,
        answer_reserve=300,
        working_room=600,
    )
    chat.settings = engine.Settings(context=small)
    chat.ask("and now?", reply("Fine."))

    assert chat.events[-1].kind == "done" or chat.events[-1].kind == "compaction"
    [done] = [e for e in chat.events if e.kind == "done"]
    assert "stopped" not in done.data and done.text == "Fine."
    assert "This is page 0." not in json.dumps(chat.last)


# ---------- 8. whose words an event holds ----------


def titled(chat, title) -> int:
    with store.connect() as conn:
        [row] = conn.execute("SELECT quotes FROM events WHERE title=?", (title,))
    return row["quotes"]


@pytest.mark.parametrize(
    ("title", "quotes"),
    [
        ("Dentist", 0),  # the person's word
        ("Dentist appointment", 0),  # with one the model adds on its own
        ("Dentist at the trailhead", 1),  # a word of the email's
        ("Mark Davies", 1),
    ],
)
def test_an_event_added_with_an_email_in_view_is_theirs_unless_the_words_are_not(
    mail, chat, title, quotes
):
    reads_marks_email(chat)
    chat.ask("thanks", reply("Sure."))
    chat.ask(
        "put the dentist on Friday at three",
        call("add_event", title=title, date="2026-12-04", time="15:00"),
    )
    assert chat.events[-1].data["tainted"] is True
    chat.decide(True, reply("Held back."))
    assert titled(chat, title) == quotes


def test_a_new_title_is_judged_by_its_words_too(mail, an_event, chat):
    reads_marks_email(chat)
    chat.ask(
        "call it lunch with Ana instead",
        call("update_event", event_id=701, title="Lunch with Ana"),
    )
    chat.decide(True, reply("Held back."))
    assert titled(chat, "Lunch with Ana") == 0

    chat.ask(
        "rename it", call("update_event", event_id=701, title="Lunch at the trailhead")
    )
    chat.decide(True, reply("Held back."))
    assert titled(chat, "Lunch at the trailhead") == 1


def test_words_may_be_others_only_in_a_turn_that_read_some():
    assert may_be_others("Trailhead") is False  # outside a turn
    with in_turn("chat", "turn"):
        assert may_be_others("Trailhead") is False
    with in_turn("chat", "turn", others=lambda text: "head" in text):
        assert may_be_others("Trailhead") and not may_be_others("Dentist")
    assert may_be_others("Trailhead") is False


def test_the_words_a_title_gets_on_its_own_are_plain():
    added = (
        "appointment appointments booking bookings birthday birthdays celebration "
        "celebrations conference conferences reservation reservations session sessions"
    )
    assert not plain_words.telling(added)
