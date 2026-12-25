"""Which event, reminder, draft or saved detail a request means, from the words it names
it by; and the address a name stands for.

The model says "lunch with Maya", "the 5 PM reminder" or "2". A number is a row of the
list in view (`_row`), or an id a result of the chat showed as '#12'; asked of an event
or a reminder, it names what stands at that row, whichever of the two it is
(`of_other_kind`). Words are compared without case, punctuation, small words and the
word for the kind of thing; a day or a time in them narrows by when it is. What still
lies ahead is looked through (`ahead`), the most words found wins, and at the same count
an exact title wins over a longer one (`fitting`). One left is the one meant; several,
or none, are a `Failure` that names what there is, so nothing is changed on a guess.
Words stay with the kind asked for: when nothing of it fits but something of the other
does, the refusal names it.

A change of an event, a reminder or a draft asked while the question to add one still
waits corrects that question (`Corrects`): the tools that change one settle by it.

It reads the tables themselves: the calendar, reminder and mail tools import it.
"""

import datetime as dt
import re
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date as Day

from assistant import calendar_view, clock, reminders_view
from assistant.agent import security, snapshot
from assistant.app_view import Ref, one_line
from assistant.tools import store, when
from assistant.tools.tool import Failure

EVENT, REMINDER, DRAFT = "event", "reminder", "draft"  # the kinds of a ref
DATED = (EVENT, REMINDER)  # those with a day, opened by their words (`to_open`)
MOST = 5  # how many that fit a refusal lists
NEXT = 3  # how many of what is ahead it lists when nothing fits

SEVERAL = (
    "Nothing changed: {fit}. {found} If their words already say which one, ask again "
    "with its whole title and its day. Otherwise ask them."
)
TO_OPEN = (
    "Nothing opened: {n} fit. {found} If their words already say which one, ask again "
    "with event or reminder before its whole title, and its day. Otherwise ask them."
)
FIT = "{n} fit"
FIT_CUT = "{n} fit, these are the first {most}"
NONE = '{nothing} "{said}". {next}'
# Nothing of the kind asked for fits, but something of the other kind does.
OF_OTHER = 'Nothing changed: no {kind} ahead fits "{said}", but {fit}: {found}'
NOTHING = "Nothing changed: there are no {kinds} ahead."
NO_DRAFTS = "Nothing changed: there are no drafts."


@dataclass(frozen=True)
class _Kind:
    """What is told apart by kind: the words that only say what kind of thing it is,
    how a refusal says that nothing fits, and the tools whose results show its ids."""

    words: frozenset[str]
    nothing: str
    listing: str
    shows: tuple[str, ...]


_KINDS = {
    EVENT: _Kind(
        frozenset(
            ["event", "events", "appointment", "appointments", "meeting", "meetings"]
        ),
        "Nothing changed: nothing ahead fits",
        "Next up:",
        ("find_event", "list_events", "add_event", "create_calendar_event"),
    ),
    REMINDER: _Kind(
        frozenset(["reminder", "reminders", "task", "tasks"]),
        "Nothing changed: nothing ahead fits",
        "Next up:",
        ("list_reminders", "add_reminder", "update_reminder"),
    ),
    DRAFT: _Kind(
        frozenset(["draft", "drafts", "email", "emails", "mail", "reply", "message"]),
        "Nothing changed: no draft fits",
        "Their drafts:",
        ("list_drafts", "draft_email", "update_draft"),
    ),
}
_SMALL = frozenset(
    [
        "a",
        "an",
        "and",
        "at",
        "about",
        "by",
        "for",
        "from",
        "her",
        "his",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "one",
        "our",
        "s",
        "that",
        "the",
        "their",
        "them",
        "this",
        "to",
        "with",
        "your",
    ]
)


@dataclass(frozen=True)
class Thing:
    """One thing a request may mean: its id, what it is called, the other words it is
    known by (people, a place), when it is, and whether its words are others'."""

    id: str
    title: str
    more: str = ""
    day: Day | None = None
    at: str | None = None  # 'HH:MM'
    others: bool = False
    shown: str = ""  # how a refusal names it


# ---------- the words ----------


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+", re.sub(r"['’]s\b", "", text.casefold()))


_WEEKDAYS = [
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
]
_MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]
_MONTH = "|".join(sorted({*_MONTHS, *(m[:3] for m in _MONTHS), "sept"}, key=len)[::-1])
_DAY = re.compile(
    r"\b(?:(?P<iso>\d{4}-\d{2}-\d{2})"
    r"|(?P<near>today|tonight|tomorrow)"
    rf"|(?P<weekday>{'|'.join(_WEEKDAYS)})"
    rf"|(?P<month>{_MONTH})\.? (?P<date>\d{{1,2}})(?:st|nd|rd|th)?(?:,? (?P<year>\d{{4}}))?"
    rf"|(?P<first>\d{{1,2}})(?:st|nd|rd|th)?(?: of)? (?P<second>{_MONTH})"
    r"(?:,? (?P<then>\d{4}))?"
    r"|(?P<nth>\d{1,2})(?:st|nd|rd|th))\b"
)
_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))? ?([ap])\.?m\b\.?|\b(\d{1,2}):(\d{2})\b")


def _a_day(found: re.Match) -> Callable[[Day], bool]:
    """Whether a day is the one the words `found` name."""
    if found["iso"]:
        return lambda day: day.isoformat() == found["iso"]
    if found["near"]:
        ahead = dt.timedelta(days=found["near"] == "tomorrow")
        wanted = Day.fromisoformat(clock.today()) + ahead
        return lambda day: day == wanted
    if found["weekday"]:
        return lambda day: day.weekday() == _WEEKDAYS.index(found["weekday"])
    if found["nth"]:
        return lambda day: day.day == int(found["nth"])
    month = next(
        n
        for n, name in enumerate(_MONTHS, 1)
        if name.startswith((found["month"] or found["second"])[:3])
    )
    number = int(found["date"] or found["first"])
    year = found["year"] or found["then"]
    return lambda day: (
        (day.month, day.day) == (month, number) and (not year or day.year == int(year))
    )


def _a_time(found: re.Match) -> frozenset[str]:
    """The times of day, 'HH:MM', the words `found` may name: "3 PM" one, "3:00" two."""
    hour, minutes = int(found[1] or found[4]), found[2] or found[5] or "00"
    if found[3]:
        return frozenset({f"{hour % 12 + 12 * (found[3] == 'p'):02d}:{minutes}"})
    return frozenset({f"{hour:02d}:{minutes}", f"{hour + 12:02d}:{minutes}"})


@dataclass(frozen=True)
class _Said:
    """The words a request names a thing by: the ones its title is looked for by
    (`words`), the ones that say its kind (`kind`), and what they say of its day and
    time."""

    words: frozenset[str]
    kind: frozenset[str]
    days: tuple[Callable[[Day], bool], ...] = ()
    times: tuple[frozenset[str], ...] = ()

    def then(self, thing: Thing) -> bool:
        """Whether `thing` is on the day and at the time said."""
        return all(thing.day is not None and on(thing.day) for on in self.days) and all(
            thing.at in at for at in self.times
        )


def _telling(text: str) -> list[str]:
    """The words of `text` without the small ones."""
    return [word for word in _tokens(text) if word not in _SMALL]


def _read(said: str, kind: frozenset[str], *, dated: bool) -> _Said:
    """`said` read; with `dated`, the days and times in it say when and are no words of
    a title."""
    text = said.casefold()
    if not dated:
        words = frozenset(_telling(text))
        return _Said(words - kind, words & kind)
    days = tuple(_a_day(m) for m in _DAY.finditer(text))
    rest = _DAY.sub(" ", text)
    times = tuple(_a_time(m) for m in _TIME.finditer(rest))
    words = frozenset(_telling(_TIME.sub(" ", rest)))
    return _Said(words - kind, words & kind, days, times)


def _holds(words: Iterable[str], held: Collection[str]) -> int:
    """How many of `words` are among `held`, a longer form of one too ("dentists")."""
    return sum(
        any(
            word == each
            or (
                min(len(word), len(each)) >= 4
                and abs(len(word) - len(each)) <= 2
                and (word.startswith(each) or each.startswith(word))
            )
            for each in held
        )
        for word in words
    )


def about(said: str, text: str) -> bool:
    """Whether `text` holds every telling word of `said`."""
    words = set(_telling(said)) or set(_tokens(said))
    return _holds(words, set(_tokens(text))) == len(words)


def most_about(said: str, texts: Sequence[str], kind: str) -> tuple[list[int], bool]:
    """Which of `texts` hold the most telling words of `said`, by their place, and
    whether that is all of them. A word that only says what `kind` of thing it is ("the
    dentist appointment") counts when it stands alone."""
    words = set(_telling(said)) or set(_tokens(said))
    words = words - _KINDS[kind].words or words
    held = [_holds(words, set(_tokens(text))) for text in texts]
    most = max(held, default=0)
    found = [n for n, count in enumerate(held) if count and count == most]
    return found, most == len(words)


def _score(said: _Said, thing: Thing) -> tuple[int, bool, int]:
    """How well `thing` fits: the words it holds, whether they are its exact title, and
    the kind's own words its title holds ("the team meeting" is no "Team lunch")."""
    title = set(_telling(thing.title))
    return (
        _holds(said.words, title | set(_tokens(thing.more))),
        title in (said.words, said.words | said.kind),
        _holds(said.kind, title),
    )


def fitting(
    said: str, things: Sequence[Thing], kind: frozenset[str] = frozenset()
) -> tuple[list[Thing], int]:
    """The `things` that `said` fits best, in their order, and how many of its words
    they hold. Its whole title comes first, a day's name in it too ("Tuesday sync").
    Words that say only a day or a time, or only the kind, fit every one of that day;
    when nothing of that day fits, the day's word is one of the title's."""
    whole = _telling(said)
    exact = [thing for thing in things if whole and _telling(thing.title) == whole]
    if exact:
        return exact, len(whole)
    for dated in (True, False):
        read = _read(said, kind, dated=dated)
        scores = {t.id: _score(read, t) for t in things if read.then(t)}
        if not scores:
            continue
        best = max(scores.values())
        if best[0] or not read.words:
            return [t for t in things if scores.get(t.id) == best], best[0]
    return [], 0


# ---------- what is ahead ----------


def _events() -> list[Thing]:
    """The events not over yet, in calendar order."""
    now = clock.local_now().replace(tzinfo=None).isoformat(timespec="minutes")
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT id,title,start,location,participants,organizer,quotes FROM events "
            "WHERE end > ? ORDER BY start, CAST(id AS INTEGER), id",
            (now,),
        ).fetchall()
    found = []
    for row in rows:
        start = dt.datetime.fromisoformat(row["start"])
        found.append(
            Thing(
                str(row["id"]),
                row["title"],
                f"{row['participants'] or ''} {row['location'] or ''} "
                f"{row['organizer'] or ''}",
                start.date(),
                f"{start:%H:%M}",
                bool(row["organizer"] or row["quotes"]),
                f"{row['title']}, {when.in_words(start.date(), f'{start:%H:%M}')}",
            )
        )
    return found


def _reminders() -> list[Thing]:
    """The reminders not done, soonest first (an overdue one is still to do)."""
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT id,text,date,time FROM reminders WHERE done=0 ORDER BY date,time,id"
        ).fetchall()
    return [
        Thing(
            str(row["id"]),
            row["text"],
            day=(day := Day.fromisoformat(row["date"])),
            at=row["time"],
            shown=f"{row['text']}, {when.in_words(day, row['time'])}",
        )
        for row in rows
    ]


def _drafts() -> list[Thing]:
    """Every draft, newest change first."""
    with store.connect() as conn:
        rows = conn.execute(
            "SELECT id,recipient,subject FROM drafts ORDER BY changed DESC, id DESC"
        ).fetchall()
    return [
        Thing(
            str(row["id"]),
            row["subject"],
            row["recipient"],
            shown=f"{row['subject']}, to {row['recipient']}",
        )
        for row in rows
    ]


def ahead(kind: str) -> list[Thing]:
    """What a request of `kind` may still mean, in the order it comes."""
    store.ensure_ready()  # read before the checks that make the tables
    return {EVENT: _events, REMINDER: _reminders, DRAFT: _drafts}[kind]()


def to_open(said: str, kind: str | None) -> tuple[str, str] | None:
    """The kind and the id of the event or reminder ahead that `said` names to be
    opened. When they say what kind it is (`kind`, or a word of it: "the dentist
    appointment"), it holds all their words; else it is called just that, for "open
    photos" does not mean "Print the photos". None when there is none; several are a
    `Failure`, a whole title coming before a longer one."""
    named = [
        each
        for each in DATED
        if each == kind or (kind is None and set(_tokens(said)) & _KINDS[each].words)
    ]
    fits = []
    for each in named or (DATED if kind is None else ()):
        words = _KINDS[each].words
        read = _read(said, words, dated=True)
        for thing in fitting(said, ahead(each), words)[0]:
            held, called, _ = _score(read, thing)
            title = _telling(thing.title) == _telling(said)
            holds = called or (named and read.words and held == len(read.words))
            if title or (holds and read.then(thing)):
                fits.append((title or called, each, thing))
    fits = [fit for fit in fits if fit[0]] or fits
    if len(fits) > 1:
        several = [replace(t, shown=f"{t.shown} ({each})") for _, each, t in fits]
        raise Failure(
            TO_OPEN.format(n=len(fits), found=listed(several[:MOST])),
            outside_text=any(thing.others for thing in several[:MOST]),
        )
    return (fits[0][1], fits[0][2].id) if fits else None


def listed(things: Sequence[Thing]) -> str:
    """The things a refusal names, numbered."""
    return one_line(" ".join(f"{n}. {t.shown}." for n, t in enumerate(things, 1)))


def _one(said: str, kind: str, things: Sequence[Thing]) -> Thing:
    """The one of `things` that `said` means; several or none is a `Failure`."""
    told = _KINDS[kind]
    found, _ = fitting(said, things, told.words)
    if len(found) == 1:
        return found[0]
    if found:
        fit = FIT if len(found) <= MOST else FIT_CUT
        first = found[:MOST]
        raise Failure(
            SEVERAL.format(
                fit=fit.format(n=len(found), most=MOST), found=listed(first)
            ),
            outside_text=any(thing.others for thing in first),
        )
    if kind in DATED:
        _refuse_if_of_other(said, kind)
    if not things:
        raise Failure(NO_DRAFTS if kind == DRAFT else NOTHING.format(kinds=f"{kind}s"))
    first = things[:NEXT]
    raise Failure(
        NONE.format(
            nothing=told.nothing,
            said=" ".join(said.split()),
            next=f"{told.listing} {listed(first)}",
        ),
        outside_text=any(thing.others for thing in first),
    )


def _other(kind: str) -> str:
    """The other of the two dated kinds."""
    return REMINDER if kind == EVENT else EVENT


def _refuse_if_of_other(said: str, kind: str) -> None:
    """When `said`, which fits nothing of `kind`, fits something ahead of the other kind,
    a `Failure` that names it (`OF_OTHER`)."""
    other = _other(kind)
    found, _ = fitting(said, ahead(other), _KINDS[other].words)
    if not found:
        return
    first = found[:MOST]
    if len(found) == 1:
        fit = f"{'an' if other == EVENT else 'a'} {other} does"
    else:
        fit = f"{len(found)} {other}s do"
        if len(found) > MOST:
            fit += f", these are the first {MOST}"
    raise Failure(
        OF_OTHER.format(
            kind=kind, said=" ".join(said.split()), fit=fit, found=listed(first)
        ),
        outside_text=any(thing.others for thing in first),
    )


# ---------- a number ----------

_NUMBER = re.compile(r"(?:the )?(?:[a-z]+ )?(?:number |no\.? ?)?#?\s*(\d+)\.?")
_NUMBERED = frozenset({"number", "no", "item", "row"})


def numbered(said: object, kind: str | None = None) -> int | None:
    """The number `said` is: 2, "2", "#2", "number 2", "event 2"; None for words."""
    if isinstance(said, bool) or said is None:
        return None
    if isinstance(said, (int, float)):
        return int(said) if said == int(said) else None
    text = " ".join(str(said).casefold().split())
    found = _NUMBER.fullmatch(text)
    if found is None:
        return None
    named = {*_NUMBERED, "the", *(_KINDS[kind].words if kind else ())}
    return int(found[1]) if set(re.findall(r"[a-z]+", text)) <= named else None


def _row(n: int, kind: str) -> Ref | None:
    """The thing at row `n` of the list of `kind` in view, or None."""
    return snapshot.resolve(snapshot.numbered_list(kind), n, kind)


def of_other_kind(said: object, kind: str) -> dict | None:
    """When `said` is a number of a row that is of the other kind than `kind` (an event or
    a reminder), the arguments that name that thing to its own kind's tools: the row's
    number, or its id where that number would name another thing there. The row is of the
    list on the screen when its app lists things of `kind` (Calendar lists both), else of
    the list of `kind` in view. None for words, and for any other number."""
    n = numbered(said, kind)
    if n is None:
        return None
    other, ref = _other(kind), None
    on_screen = snapshot.seen()
    if (
        on_screen is not None
        and on_screen.rows
        and kind in snapshot.kinds_of(on_screen.app)
    ):
        ref = snapshot.resolve(snapshot.numbered_list(), n, None)
    if ref is None:
        ref = snapshot.resolve(snapshot.numbered_list(kind), n, None)
    if ref is None or ref.kind != other:
        return None
    if _row(n, other) == ref:
        return {"number": n}
    if other == REMINDER:
        return {"reminder_id": reminders_view.reminder_id(ref.id)}
    return {"event_id": calendar_view.event_id(ref.id)}


def shown_id(n: int, kind: str) -> bool:
    """Whether a result of the chat showed the id `n` of a thing of `kind`."""
    mark = re.compile(rf"#{n}\b")
    return any(mark.search(told) for told in snapshot.results_of(_KINDS[kind].shows))


# ---------- a question still waiting ----------


@dataclass(frozen=True)
class Corrects:
    """The tool `name` changes a stored thing of `kind`, named by its argument `id` or,
    with `numbers`, by a row's number; the tools of `adds` add one. While a question of
    theirs waits, a change that names no stored thing corrects that question: it is
    settled into the same adding request with the new `fields` in place of the old."""

    name: str
    adds: tuple[str, ...]
    kind: str
    id: str
    fields: tuple[str, ...]
    other: tuple[str, ...] = ()  # arguments that say nothing about a thing not added
    numbers: bool = True

    def waits(self, waiting: dict | None) -> bool:
        """Whether the question `waiting` adds a thing of this kind."""
        return waiting is not None and waiting["name"] in self.adds

    def _stored(self, value: object) -> bool:
        table = {EVENT: "events", REMINDER: "reminders", DRAFT: "drafts"}[self.kind]
        store.ensure_ready()  # settled before the checks that make the tables
        with store.connect() as conn:
            found = conn.execute(
                f"SELECT 1 FROM {table} WHERE CAST(id AS TEXT)=?", (str(value).strip(),)
            ).fetchone()
        return found is not None

    def settle(self, args: dict, waiting: dict | None) -> tuple[str, dict]:
        """The request as recorded: the waiting adding request corrected, or, for a
        change of something stored, one whose number can not be read and one with an
        argument the tool does not take, itself, for `check` to take or refuse. A
        number names a thing when it is a row of the list of that kind in view
        (`snapshot.numbered_list`); it wins over an id."""
        takes = {*self.fields, *self.other, self.id, *(("number",) * self.numbers)}
        if waiting is None or not self.waits(waiting) or not set(args) <= takes:
            return self.name, args
        if args.get("number") is not None:
            n = numbered(args["number"])
            if n is None or _row(n, self.kind) is not None:
                return self.name, args
        elif args.get(self.id) is not None and self._stored(args[self.id]):
            return self.name, args
        corrected = dict(waiting["arguments"])
        for key in self.fields:
            if args.get(key) is not None:
                corrected[key] = args[key]
        if isinstance(corrected.get("time"), str) and not corrected["time"].strip():
            del corrected["time"]  # an empty time removes it
        return waiting["name"], corrected


EVENT_CHANGE = Corrects(
    "update_event",
    ("add_event", "create_calendar_event"),
    EVENT,
    "event_id",
    ("title", "date", "time", "duration_min"),
)
REMINDER_CHANGE = Corrects(
    "update_reminder",
    ("add_reminder",),
    REMINDER,
    "reminder_id",
    ("text", "date", "time", "note"),
    other=("done",),  # a reminder not yet added is not done
)
DRAFT_CHANGE = Corrects(
    "update_draft",
    ("draft_email",),
    DRAFT,
    "draft_id",
    ("to", "subject", "body"),
    numbers=False,
)
_CHANGES = {EVENT: EVENT_CHANGE, REMINDER: REMINDER_CHANGE, DRAFT: DRAFT_CHANGE}


def _asked_about(kind: str, waiting: dict) -> Thing:
    """The thing the question `waiting` would add, to compare words with."""
    args = waiting["arguments"]
    title = args.get("title") or args.get("text") or args.get("subject") or ""
    more = f"{args.get('participants') or ''} {args.get('to') or ''}"
    try:
        day = when.day(args["date"])
        at = when.time_of_day(args["time"]) if args.get("time") else None
    except (KeyError, Failure):
        day = at = None
    return Thing("", str(title), more, day, at)


def named(said: object, kind: str, waiting: dict | None) -> dict:
    """The arguments that name the stored thing of `kind` that `said` means: its row's
    number, or its id. Empty when it means the one the question `waiting` in the chat
    would add: `said` fits that one at least as well as anything stored, or fits
    nothing stored. Several or none is a `Failure`."""
    change = _CHANGES[kind]
    text = " ".join(str(said).split())
    if not text:
        raise Failure(f"Nothing changed: say which {kind}, by words of it.")
    n = numbered(said, kind)
    if n is not None:
        if _row(n, kind) is None and shown_id(n, kind):
            return {change.id: n}
        if change.numbers:
            return {"number": n}  # its own check refuses one that names nothing
        if change.waits(waiting):
            return {}
        return {change.id: int(snapshot.number(n, kind).id.rpartition("-")[2])}
    things = ahead(kind)
    if waiting is not None and change.waits(waiting):
        words = _KINDS[kind].words
        asked = _asked_about(kind, waiting)
        found, held = fitting(text, things, words)
        mine, holds = fitting(text, [asked], words)
        if not found or (mine and holds >= held):
            return {}
    return {change.id: _one(text, kind, things).id}


# ---------- a name's address ----------

PEOPLE_CLOSED = (
    "Nothing written: this is a private chat, so their people and mail are closed "
    "here. Ask for the address."
)
NO_ADDRESS = 'Nothing written: no address for "{name}". Ask them for it.'
ADDRESSES = (
    'Nothing written: "{name}" fits more than one address: {found}. Ask again with the '
    "right address if their words say which. Otherwise ask them."
)
FROM_AN_EMAIL = "Address from an email they sent you."


def _saved(name: str) -> list[tuple[str, str]]:
    """The email addresses of the saved people `name` names (`closest`), with their
    names."""
    from assistant.people import store as people

    ids = [pid for pid, _ in people.find(name)]
    cards = [card for pid in ids if (card := people.get(pid)) is not None]
    return [
        (handle["original"].strip(), card["display_name"])
        for card in closest(name, cards)
        for handle in card["handles"]
        if "@" in handle["original"]
    ]


def closest(name: str, cards: list[dict]) -> list[dict]:
    """Of the people's `cards` that `name` fits, those called exactly that, else those
    with a name or label holding all its words ("Ann" is Ann Lee, never Joanna)."""
    wanted = _tokens(name)

    def called(card: dict) -> list[list[str]]:
        texts = [card["display_name"], *(each["text"] for each in card["names"])]
        return [_tokens(text) for text in texts]

    exact = [card for card in cards if wanted in called(card)]
    return exact or [
        card for card in cards if any(set(wanted) <= set(text) for text in called(card))
    ]


def _wrote(name: str) -> list[tuple[str, str]]:
    """The senders in the copy of the mailbox whose name holds every word of `name`."""
    from assistant import mail_copy

    door = mail_copy.door()
    if door is None or not door.signed_in():
        return []
    wanted = set(_tokens(name))
    return [
        (address, called or address)
        for address, called in mail_copy.senders(door)
        if wanted and wanted <= set(_tokens(called))
    ]


def address(said: str, *, closed: bool = False) -> str:
    """The address `said` stands for: itself when it holds one, else a saved person's,
    else the one somebody of that name wrote from. Several or none is a `Failure`;
    with `closed` (a private chat without the person's Knowledge) nobody is looked up."""
    said = " ".join(str(said).split())
    if "@" in said:
        return said
    if closed:
        raise Failure(PEOPLE_CLOSED)
    for look, others in ((_saved, False), (_wrote, True)):
        found = {mail.lower(): (mail, called) for mail, called in look(said)}
        if len(found) == 1:
            return next(iter(found.values()))[0]
        if found:
            who = [f"{called} <{mail}>" for mail, called in found.values()]
            raise Failure(
                ADDRESSES.format(name=said, found="; ".join(who[:MOST])),
                outside_text=others,
            )
    raise Failure(NO_ADDRESS.format(name=said))


def address_note(said: str, to: str) -> str | None:
    """The line a question carries when an address it writes to (in `to`) was taken from
    the mailbox: it is not in what the model wrote (`said`), nor a saved person's."""
    from assistant import mail_copy

    given = set(security.addresses(said))
    looked_up = [each for each in security.addresses(to) if each not in given]
    if not looked_up:
        return None
    from assistant.people import store as people

    unsaved = [each for each in looked_up if people.resolve_handle(each) is None]
    door = mail_copy.door() if unsaved else None
    if door is None or not door.signed_in():
        return None
    wrote = {mail for mail, _ in mail_copy.senders(door)}
    return FROM_AN_EMAIL if wrote & set(unsaved) else None
