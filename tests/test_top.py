"""What the model reads first: the same two instruction texts and one menu for every
turn of a chat, the line in front of each message of the person's, and what the texts
say of them.

The turns run through the real engine and gateway against the scripted model server,
with a scratch database per test. No model, no network.
"""

import re
import threading
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fake_model_server import Stalled, final, piece, reply, tool_call
from kept_note import keep

from assistant import apps, clock, knowledge_view, volatile
from assistant.agent import engine, security, top
from assistant.context import builder
from assistant.context.builder import VOICE
from assistant.conversations import harvest, record, store
from assistant.models import gateway
from assistant.tools import pictures as picture_tools
from assistant.tools import registry
from assistant.tools.tool import ToolResult

THREAD = "thread-1"
OTHER = "thread-2"
CONTACT = "dana@example.org"
DANA = {"text": "call Dana", "date": "2024-05-16"}
WAIT = 5  # seconds a test waits for another thread before it fails


@pytest.fixture
def db(tmp_path):
    return tmp_path / "app.db"


@pytest.fixture(autouse=True)
def ran(monkeypatch):
    """Every tool returns a fixed result; `calls` lists what ran, in order."""
    state = SimpleNamespace(calls=[])

    def execute(name, args):
        state.calls.append((name, args))
        return ToolResult(f"{name} ok")

    monkeypatch.setattr(registry, "run", execute)
    monkeypatch.setattr(security, "known_contacts", lambda: frozenset({CONTACT}))
    return state


@pytest.fixture
def written(monkeypatch):
    """Call it with a UTC instant: what is recorded from then on is stamped with it."""
    return lambda stamp: monkeypatch.setattr(record, "_now", lambda: stamp)


def said_before(db, text="hello", thread="an-earlier-chat", surface="gui"):
    """A message of the person's in another chat."""
    record.append_user(thread, record.new_turn_id(), text, surface=surface, db_path=db)


def turn(db, text, thread=THREAD, surface="gui", voice_input=None, **settings):
    return list(
        engine.run_turn(
            thread,
            text,
            surface=surface,
            voice_input=voice_input,
            settings=engine.Settings(**settings),
            db_path=db,
        )
    )


def decide(db, events, approved):
    pause = events[-1]
    assert pause.kind == "approval_request"
    return list(
        engine.resolve_approval(THREAD, pause.data["request_id"], approved, db_path=db)
    )


def answering(model_server):
    return [seen for seen in model_server.chats if seen.purpose == "agent_step"]


# ---------- the same texts, one menu ----------


def test_every_turn_begins_with_the_same_texts_and_the_same_menu(model_server, db):
    said_before(db)
    add = final(tool_calls=[tool_call("add_reminder", DANA)])
    look = final(tool_calls=[tool_call("list_events", {"date": "2024-05-16"})])
    sent = {}

    def case(name, *script, run):
        before = len(answering(model_server))
        model_server.script(*script)
        events = run()
        sent[name] = answering(model_server)[before:]
        assert sent[name], name
        return events

    def says(text, **how):
        return lambda: turn(db, text, **how)

    case("talk", reply("Hi."), run=says("I'm so tired of this job."))
    case("another chat", reply("Hi."), run=says("hello there", thread=OTHER))
    case("a tool", look, reply("One thing."), run=says("what's on today?"))
    paused = case("asks", add, run=says("remind me to call Dana"))
    case("a yes", reply("Done."), run=lambda: decide(db, paused, True))
    paused = case("asks again", add, run=says("remind me to call Dana again"))
    decide(db, paused, False)  # a no ends the turn; the next message reads it
    case("after a no", reply("All right."), run=says("leave it then"))
    case("spoken", reply("Hi."), run=says("hello", voice_input=True))
    case("the voice surface", reply("Hi."), run=says("hello", surface=VOICE))
    case("a wrap-up", look, reply("Enough."), run=says("and now?", max_steps=1))
    case("limited", reply("Four."), run=says("two and two?", tools=("calculate",)))
    case("nothing allowed", reply("Four."), run=says("two and two?", tools=()))
    record.append_note(
        THREAD,
        None,
        "summary",
        {
            "text": "They spoke of work.",
            "through": record.entries(THREAD, db_path=db)[-1].id,
        },
        db_path=db,
    )
    case("after a summary", reply("Hi."), run=says("where were we?"))

    [after] = sent["after a summary"]
    assert "They spoke of work." in after.json["messages"][2]["content"]
    assert len(sent["a wrap-up"]) == 2
    first = sent["talk"][0].body
    assert [m["role"] for m in first["messages"][:3]] == ["system", "system", "user"]
    assert [tool["function"]["name"] for tool in first["tools"]]
    for name, requests in sent.items():
        for request in requests:
            assert request.body["messages"][:2] == first["messages"][:2], name
            assert request.body["tools"] == first["tools"], name


@pytest.mark.parametrize(
    "words",
    [
        "what time is it?",
        "let's just chat",
        "plan my day",
        "where did you get that?",
        "what do you know about me?",
        "never mind",
        "what's in the news?",
        "how many minutes until six?",
        "remind me in twenty minutes",
    ],
)
def test_whatever_they_say_the_model_reads_it_with_the_whole_menu(
    model_server, db, ran, words
):
    model_server.script(reply("Let me think."), reply("In my own words."))
    turn(db, "hello")

    events = turn(db, words)

    _, asked = model_server.chats  # one call for each message, and no other
    assert asked.purpose == "agent_step"
    assert asked.json["messages"][-1]["content"].endswith(f"]\n{words}")
    assert asked.json["tools"] == registry.menu()
    assert events[-1].text == "In my own words."
    assert ran.calls == []


# ---------- each request goes on from the one before it ----------


def test_each_request_of_a_chat_begins_with_the_one_before_it(
    model_server, db, written
):
    model_server.script(
        reply("One."),
        final(tool_calls=[tool_call("list_events", {"date": "2024-05-16"})]),
        reply("Two."),
    )
    written("2024-05-16T12:05:00+00:00")
    turn(db, "good morning")
    written("2024-05-16T12:07:00+00:00")
    turn(db, "what's on?", voice_input=True)

    one, two, three = (seen.json["messages"] for seen in model_server.chats)
    assert two[: len(one)] == one and len(two) > len(one)
    assert three[: len(two)] == two and len(three) > len(two)


def test_the_line_in_front_says_how_and_the_day_only_when_it_is_new(
    model_server, db, written, monkeypatch
):
    monkeypatch.delenv("ASSISTANT_TODAY", raising=False)  # the days as they were
    model_server.script(*[reply("Yes.")] * 4)
    for stamp, how in [
        ("2024-05-16T12:05:00+00:00", {}),
        ("2024-05-16T12:07:00+00:00", {"voice_input": True}),
        ("2024-05-18T12:30:00+00:00", {"surface": VOICE}),
        ("2024-05-18T12:31:00+00:00", {}),
    ]:
        written(stamp)
        turn(db, "hello", **how)

    asked = model_server.chats[-1].json["messages"]
    lines = [m["content"] for m in asked if m["role"] == "user"]
    # noon UTC falls on the same day in every zone but the farthest
    assert lines == [
        "[Thursday, May 16, 2024, typed]\nhello",
        "[spoken]\nhello",
        "[Saturday, May 18, 2024, spoken]\nhello",
        "[typed]\nhello",
    ]


# ---------- the words go out as they are written ----------


@pytest.mark.parametrize("how", [{}, {"voice_input": True}, {"surface": VOICE}])
@pytest.mark.parametrize("words", ["how was my week?", "what time is it?"])
def test_the_words_go_out_while_the_reply_is_still_being_written(
    model_server, db, how, words
):
    quiet = Stalled(before=piece("It was "), after=piece("a good one.") + final())
    model_server.script(quiet)
    heard, first, over = [], threading.Event(), threading.Event()

    def listen():
        for event in engine.run_turn(
            THREAD, words, **{"surface": "gui", **how}, db_path=db
        ):
            if event.kind == "delta":
                heard.append(event.text)
                first.set()
        over.set()

    threading.Thread(target=listen, daemon=True).start()
    try:
        assert first.wait(WAIT), "nothing was said while the reply was being written"
        assert heard == ["It was "] and not over.is_set()
    finally:
        quiet.finish()
    assert over.wait(WAIT)
    assert "".join(heard) == "It was a good one."


# ---------- where a turn runs at the model server ----------


@pytest.mark.parametrize(
    "lane, place", [("foreground", "chat"), ("background", "side")]
)
def test_a_turn_nobody_waits_on_stays_out_of_the_chat_s_place(
    model_server, db, lane, place
):
    model_server.script(reply("Yes."))
    turn(db, "hello", lane=lane)
    assert model_server.chats[0].body["id_slot"] == gateway.PLACES.index(place)


# ---------- where things are in the app ----------

WEB = Path(__file__).parents[1] / "web" / "src"


@pytest.fixture
def setup(monkeypatch):
    """`setup(mail=, voice=, pictures=, alerts=)`: what this Mac's Splash has. `mail` is
    the mark of the mailbox's sign-in: "" for sample mail, None for none kept."""

    def has(mail=None, voice=True, pictures=True, alerts=True):
        door = SimpleNamespace(sign_in=lambda: mail)
        monkeypatch.setattr(top.mail_copy, "door", lambda: door)
        monkeypatch.setattr(top.voice, "named", lambda: voice)
        tools = (SimpleNamespace(source=picture_tools.SOURCE),) if pictures else ()
        monkeypatch.setattr(top, "registry", SimpleNamespace(TOOLS=tools))
        monkeypatch.setattr(top.reminder_alerts, "enabled", lambda: alerts)

    has()
    return has


def places(db, thread=THREAD):
    """The section of the app's places and the one of how things are now, line by line,
    without their headings."""
    same, now = top.instructions(db, thread)
    heading, *lines = same.removeprefix(top.TEXT).strip().split("\n")
    assert heading == "Where things are in the app"
    heading, *now = now.partition(f"\n\n{top.KNOWN_HEADING}\n")[0].split("\n")
    assert heading == top.NOW_HEADING
    return [*lines, *now]


def named_after(lines, opening):
    """What the line that begins with `opening` lists, each without what it says of it."""
    [line] = [line for line in lines if line.startswith(opening)]
    listed = re.sub(r" \([^)]*\)", "", line.removeprefix(opening).split(". ")[0])
    listed = listed.partition(", which")[0].rstrip(".")
    return [re.sub("^and ", "", each) for each in re.split(r", | and (?=\w+$)", listed)]


def test_the_map_names_every_page_the_app_has_and_no_other(db, setup):
    lines = places(db)
    titles = [provider.title for provider in apps.PROVIDERS.values()]
    assert sorted(named_after(lines, "- Apps: ")) == sorted(titles)

    # Knowledge's tabs (All holds the others), and the page's own one, About me
    [about] = re.findall(
        r"id: ABOUT_TAB, label: '([^']+)'", in_web("components/ChatApp.tsx")
    )
    tabs = [name for tab, name in knowledge_view.TABS.items() if tab != "all"]
    assert sorted(named_after(lines, "- Knowledge: ")) == sorted([*tabs, about])

    # Settings, but for its About: the version, which no question is about
    sections = in_web("components/Settings.tsx").partition("const SECTIONS = [")[2]
    pages = re.findall(r"title: '([^']+)'", sections.partition("] as const")[0])
    assert named_after(lines, "- Settings: ") == [p for p in pages if p != "About"]

    # and what its other lines send them to
    assert "Private chat" in in_web("components/ChatsPanel.tsx")
    assert "Use my Knowledge" in in_web("components/PrivateChat.tsx")
    assert "Use my Knowledge" in top.PRIVATE_CHAT


def in_web(path):
    return (WEB / path).read_text()


def test_the_map_names_what_this_setup_has(db, setup):
    whole = places(db)
    assert top.NO_GMAIL in whole and top.ALERTS in whole and top.CHAT in whole
    setup(mail="a-sign-in")
    signed_in = places(db)
    assert [line for line in signed_in if line not in whole] == [top.GMAIL]

    setup(voice=False, pictures=False, alerts=False)
    less = places(db)
    pages = named_after(less, "- Settings: ")
    assert pages == ["General", "Today", "Connections", "Storage"]
    assert top.NO_ALERTS in less and top.ALERTS not in less

    # a sample profile has no account to connect, and nothing is said of one
    setup(mail="")
    sample = places(db)
    assert not [line for line in sample if "Gmail" in line]
    assert "Connections" not in named_after(sample, "- Settings: ")


def test_what_splash_says_of_how_long_a_chat_stays_is_the_rule():
    assert f"after {harvest.LONG_TTL.days} days without a message" in top.CHAT.lower()
    assert "until they delete it" not in top.CHAT


def test_a_private_chat_reads_that_nothing_of_it_is_kept(db, setup):
    ordinary = places(db)
    token = volatile.current.set(SimpleNamespace(knowledge=False))
    try:
        private = places(db)
    finally:
        volatile.current.reset(token)
    assert [line for line in private if line not in ordinary] == [top.PRIVATE_CHAT]
    assert [line for line in ordinary if line not in private] == [top.CHAT]


# ---------- what it knows about them ----------


def known(db, thread=THREAD):
    """The last section, line by line, without its heading."""
    same, text = top.instructions(db, thread)
    assert same.startswith(top.TEXT) and text.count(top.KNOWN_HEADING) == 1
    return text.partition(f"\n\n{top.KNOWN_HEADING}\n")[2].split("\n")


def test_a_person_it_has_never_met(db):
    assert known(db) == [top.NO_NAME, f"{top.ALL_KNOWN} {top.FIRST_TALK}"]
    assert known(db, thread=None) == known(db)


NOON = "T12:00:00+00:00"


def facts_of(monkeypatch, *facts):
    """The notes about them, the newest first: (kind, text, the day it was told)."""
    told = [{"kind": k, "text": t, "observed_at": day + NOON} for k, t, day in facts]
    monkeypatch.setattr(top.owner, "context", lambda _path: told)


@pytest.fixture
def real_days(monkeypatch):
    """The Mac's own clock, in California."""
    monkeypatch.delenv("ASSISTANT_TODAY", raising=False)
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_their_name_and_the_notes_under_the_day_they_were_told(real_days, db, written):
    for day, text, kind in (
        ("2026-12-19", "I am building a boat", "mind"),
        ("2026-12-22", "Wants it said straight", "way"),
        ("2026-12-22", "Has a bad knee since skiing", "also"),
        ("2026-12-22", "Up at six", "day"),
    ):
        written(day + NOON)
        keep(db, text, kind)
    with store.connect(db) as record_db:
        record_db.execute("UPDATE desktop_profile SET name='Sam' WHERE id=1")

    lines = known(db)

    assert lines[:-1] == [
        "- Their name is Sam.",
        "Told on Tuesday, December 22, 2026:",
        "- Wants it said straight",
        "- Up at six",
        "- Has a bad knee since skiing",
        "Told on Saturday, December 19, 2026:",
        "- I am building a boat",
    ]
    assert lines[-1].startswith(top.ALL_KNOWN)


def test_a_day_is_one_by_the_macs_clock(real_days, db, monkeypatch):
    told = [{"kind": "mind", "text": "x", "observed_at": "2026-12-22T03:00:00+00:00"}]
    monkeypatch.setattr(top.owner, "context", lambda _path: told)
    assert known(db)[1] == "Told on Monday, December 21, 2026:"


def test_the_oldest_are_left_out_first_but_never_how_to_talk_to_them(
    real_days, db, monkeypatch
):
    many = [("mind", f"{n}\n" + "x" * 500, "2026-12-22") for n in range(20)]
    way = ("way", "Wants it said straight", "2025-01-01")
    facts_of(monkeypatch, *many, way)

    *shown, last_day, straight, last = known(db)[2:]

    assert [len(line) for line in shown] == [len("- ") + 300] * 15  # 4,800 in all
    assert [int(line.split()[1]) for line in shown] == list(range(15))
    assert last_day == "Told on Wednesday, January 1, 2025:"
    assert straight == "- Wants it said straight"
    assert last.startswith(top.OLDER) and top.ALL_KNOWN not in last


@pytest.fixture
def on_wednesday(real_days, monkeypatch):
    """The Mac's clock, on December 23, 2026."""
    monkeypatch.setenv("ASSISTANT_TODAY", "2026-12-23")
    monkeypatch.setattr(clock, "slide", timedelta)


def test_what_is_still_open_stands_under_its_own_heading(on_wednesday, db, monkeypatch):
    facts_of(
        monkeypatch,
        ("open", "Write to the\npiano teacher", "2026-12-22"),
        ("day", "Up at six", "2026-12-22"),
        ("open", "Redo the CV", "2025-12-22"),
    )
    assert known(db)[1:] == [
        "Told on Tuesday, December 22, 2026:",
        "- Up at six",
        "",
        "Still open between you two",
        "- Write to the piano teacher (said on Tuesday, December 22)",
        "- Redo the CV (said on Monday, December 22, 2025)",
        "",
        f"{top.ALL_KNOWN} {top.FIRST_TALK}",
    ]

    facts_of(monkeypatch, ("day", "Up at six", "2026-12-22"))
    assert "" not in known(db) and top.OPEN_HEADING not in known(db)


def test_the_day_of_an_open_thing_is_one_by_the_macs_clock(
    on_wednesday, db, monkeypatch
):
    told = {"kind": "open", "text": "x", "observed_at": "2026-12-22T03:00:00+00:00"}
    monkeypatch.setattr(top.owner, "context", lambda _path: [told])
    assert "- x (said on Monday, December 21)" in known(db)


def test_of_what_is_still_open_the_newest_twelve_stand_there(
    on_wednesday, db, monkeypatch
):
    facts_of(monkeypatch, *[("open", f"Thing {n}", "2026-12-22") for n in range(12)])
    assert known(db)[-1].startswith(top.ALL_KNOWN)
    facts_of(monkeypatch, *[("open", f"Thing {n}", "2026-12-22") for n in range(13)])
    *_, eleven, empty, last = known(db)
    assert eleven == "- Thing 11 (said on Tuesday, December 22)" and empty == ""
    assert last.startswith(top.OLDER)


def test_what_is_still_open_takes_room_from_the_other_notes(
    on_wednesday, db, monkeypatch
):
    many = [("mind", f"{n} " + "x" * 500, "2026-12-22") for n in range(20)]
    # 4,800 in all: fifteen lines of 302, and 270 left
    for still_open, others in ((3, 15), (4, 14)):
        old = [("open", f"{n} " + "y" * 40, "2026-01-01") for n in range(still_open)]
        facts_of(monkeypatch, *many, *old)
        lines = known(db)
        assert len([line for line in lines if "xxx" in line]) == others
        assert len([line for line in lines if "yyy" in line]) == still_open


# ---------- an open chat keeps what it was told ----------


@pytest.fixture
def read(monkeypatch):
    """The chats the model still has words of."""
    chats = {THREAD}
    monkeypatch.setattr(gateway, "has_read", lambda chat: chat in chats)
    return chats


def test_an_open_chat_keeps_what_it_was_told_while_the_model_has_words_of_it(
    db, read, monkeypatch
):
    facts_of(monkeypatch, ("mind", "Builds a boat", "2026-12-22"))
    before = known(db)
    facts_of(monkeypatch, ("mind", "Sold the boat", "2026-12-23"))

    assert known(db) == before
    assert "- Sold the boat" in known(db, thread=None)  # a new chat's text
    assert "- Sold the boat" in known(db, thread=OTHER)  # nothing of it was read
    read.clear()
    assert "- Sold the boat" in known(db)


@pytest.mark.parametrize("kind", ["open", "note"])  # "note": as Knowledge knows it
def test_an_open_thing_that_went_leaves_the_open_chats_text(db, read, kind):
    keep(db, "Redo the CV", "open")
    assert "- Redo the CV (said on" in "\n".join(known(db))
    top.went([{"kind": kind, "text": "Redo"}])
    assert (db, THREAD) in top._told
    top.went([{"kind": kind, "text": "Redo the CV"}])
    assert (db, THREAD) not in top._told


@pytest.mark.parametrize(
    ("note", "said_in", "anew"),
    [
        ({"kind": "mind", "text": "Builds a boat"}, None, True),
        ({"kind": "name", "text": "Sam"}, None, True),
        ({"kind": "name", "text": "Sam"}, THREAD, True),  # it may have heard it wrong
        ({"kind": "mind", "text": "Builds a boat"}, OTHER, True),
        ({"kind": "mind", "text": "Builds a boat"}, THREAD, False),  # it has heard it
        ({"kind": "mind", "text": "Something else"}, None, False),
    ],
)
def test_words_that_went_leave_the_open_chats_text(
    db, read, monkeypatch, note, said_in, anew
):
    keep(db, "Builds a boat")
    with store.connect(db) as record_db:
        record_db.execute("UPDATE desktop_profile SET name='Sam' WHERE id=1")
    before = known(db)
    facts_of(monkeypatch)
    top.went([note], said_in=said_in)
    assert (known(db) != before) is anew


def test_a_chat_told_no_name_is_told_the_one_put_right_in_it(db, read):
    keep(db, "Builds a boat")
    assert top.NO_NAME in known(db)
    with store.connect(db) as record_db:
        record_db.execute("UPDATE desktop_profile SET name='Ines' WHERE id=1")
    assert top.NO_NAME in known(db)  # it was said there, and heard
    top.went([{"kind": "name", "text": "S"}], said_in=THREAD)
    assert top.NAME.format(name="Ines") in known(db)


def test_an_earlier_chat_counts_only_while_it_is_there_and_was_theirs(db):
    never, before = (
        f"{top.ALL_KNOWN} {said}" for said in (top.FIRST_TALK, top.TALKED_BEFORE)
    )
    said_before(db, thread=THREAD)  # this chat is not an earlier one
    said_before(db, "the morning note", thread="a-job", surface="job:morning")
    assert known(db)[-1] == never

    said_before(db)
    assert known(db)[-1] == before

    with store.connect(db) as chats:  # as an older version left a deleted chat
        chats.execute(
            "UPDATE conversations SET status='deleted' WHERE thread_id='an-earlier-chat'"
        )
    assert known(db)[-1] == never

    said_before(db, thread="another")
    assert known(db)[-1] == before
    store.delete_chat("another", discard=True, db_path=db)
    assert known(db)[-1] == never


@pytest.mark.parametrize("notes", [False, True])
def test_a_private_chat_knows_nothing(db, tmp_path, notes):
    said_before(db)
    keep(db, "I am building a boat.")
    token = volatile.current.set(volatile.Privacy(tmp_path, knowledge=notes))
    try:
        lines = known(db)
    finally:
        volatile.current.reset(token)
    assert lines == [top.PRIVATE, *([top.PRIVATE_NOTES] if notes else [])]


def test_the_first_text_is_the_same_in_every_chat_of_everyone(db, tmp_path, setup):
    first, one = top.instructions(db, THREAD)
    assert top.instructions(db, None) == (first, one)

    another = tmp_path / "another.db"  # with a name, a note and an earlier chat
    said_before(another)
    keep(another, "I am building a boat.")
    with store.connect(another) as chats:
        chats.execute("UPDATE desktop_profile SET name='Sam' WHERE id=1")
    seconds = [one, top.instructions(another, THREAD)[1]]
    assert top.instructions(another, THREAD)[0] == first
    setup(mail="a-sign-in", alerts=False)
    assert top.instructions(another, THREAD)[0] == first
    seconds.append(top.instructions(another, THREAD)[1])
    token = volatile.current.set(volatile.Privacy(tmp_path))
    try:
        assert top.instructions(another, THREAD)[0] == first
        seconds.append(top.instructions(another, THREAD)[1])
    finally:
        volatile.current.reset(token)
    assert len(set(seconds)) == 4  # and what differs is all in the second
    for said in ("Sam", "boat", "kept", "Gmail is", "notification"):
        assert said not in first


def test_how_things_are_now_comes_before_what_is_known(db, setup):
    setup(mail="a-sign-in")
    _, now = top.instructions(db, THREAD)
    assert now.split("\n") == [
        top.NOW_HEADING,
        top.CHAT,
        top.GMAIL,
        top.ALERTS,
        "",
        top.KNOWN_HEADING,
        *known(db),
    ]


def test_the_texts_name_no_tool_and_hold_no_date(db):
    text = "\n".join(top.instructions(db, THREAD))
    names = [schema["function"]["name"] for schema in registry.menu()]
    assert not [name for name in names if "_" in name and name in text]
    assert "20" not in text and builder.SUMMARY_HEADING not in text
