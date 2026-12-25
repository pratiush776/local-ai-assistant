"""Reminders as an app the island holds (`assistant.app_view`): the user's reminders,
read by reference.

Its tabs: Today (due today, and the overdue ones: not done, of a day before today), This
week (the next 7 days, today first), Later (after them) and Done. Its rows are the
user's own text, trusted as `list_reminders`' result is: not fenced, and never counted
as a stranger's; one is named ``reminder-<id>`` (`reminder_ref`, `reminder_id`), on
Calendar and Clock too. The page reads them through `PROVIDER` (a tab's list in batches of
`BATCH`, by a cursor that holds the last row's place in the list's order, so a reminder
added or removed between batches is neither skipped nor shown twice; reminders by id; a
reminder marked done or not done, edited or deleted by hand). A list `list_reminders` finds in a chat turn
is shown to the person (`receipt`: the result's ``shown``), also when it is empty, and
the model is told only how many (none: what it asked for found nothing); a list asked with a tab's arguments is that tab's list, so the model's list of
today holds the overdue ones too. A change made in a chat turn names its reminder by its
text, never by an id the model could take for a row's number, and brings its fact line,
which the model reads as the turn's reply once the user said yes to it (`said`).
"""

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date as Day
from datetime import timedelta

from assistant import app_view, clock
from assistant.app_view import BadRequest, Conflict, Item, Listed, NotFound, Ref, What
from assistant.tools import store, when
from assistant.tools.tool import Failure, ToolResult

LIST_TOOL = "list_reminders"
KIND = "reminder"
BATCH = 25  # rows a list gives at once
LAST_DAY = (
    "9999-12-31"  # where the Later tab's range ends, as `list_reminders` reads it
)

# The tabs along the top of the list, in order: each one's id and its label.
TABS = {"today": "Today", "week": "This week", "later": "Later", "done": "Done"}
# Each tab's list as the page and a message's screen name it (`What.label`).
LABELS = {tab: label.lower() for tab, label in TABS.items()}
# What each tab's list is, in plain words for the model, when a tool lists it.
WHAT = {
    "today": "due today or overdue",
    "week": "for the next 7 days",
    "later": "after the next 7 days",
    "done": "done",
}

# The lines around the rows for the model (`agent.snapshot.render`). Provisional: to be
# sampled on the model.
ROWS_HEAD = (
    "Reminders is open on the screen. The user is looking at this list ({count}):"
)
ROWS_TAIL = (
    "The user can see this list: if they asked you to read it out, say all of it from "
    "here; else do not. A reminder can be changed, or "
    "opened for its whole note, by its number."
)
# What the model reads once the list on the screen is empty (every reminder on it was
# done or deleted, or the user's tab has none). Not sampled.
EMPTY = "Reminders is open on the screen. Its list ({what}) is empty."
# The turn's answer when a list was shown (the result's ``answer``): code writes this
# one line and ends the turn, unless the model's next reply asks for a tool (the rest of
# the request) or says more in words (`engine._shown_after_step`). A list cut at `BATCH`
# rows says how many matched (`{count}`) and how many it shows (`*_CUT`, not sampled).
LISTED_TODAY = "You have {count} today."
LISTED = "Here are {count} ({what})."
LISTED_ONE = "Here is 1 reminder ({what})."
LISTED_TODAY_CUT = "You have {count} today. Showing the first {shown}."
LISTED_CUT = "You have {count} ({what}). Showing the first {shown}."
# A change made in a chat turn (`said`), by kind: what the model reads of it, with no id
# that could pass for a row's number, and the fact line the model reads once the user
# said yes, naming the reminder as its question did (as the turn's reply, or after the
# change's result when the turn went on; the person is shown the receipt:
# `engine.CONFIRMED`). `{when}` is the day as the
# question showed it, `{stored}` as the model reads days.
MARKED_DONE = ('Changed "{text}" ({changes}).', 'Done: "{text}".')
CHANGED = ('Changed "{text}" ({changes}).', 'Changed: "{text}", now {when}.')
DELETED = ('Deleted "{text}".', 'Deleted: "{text}".')
ADDED = ('Added "{text}" for {stored}.', 'Added: "{text}", {when}.')

_COLUMNS = "id,text,date,time,done,note"
_ID = re.compile(rf"{KIND}-([1-9][0-9]*)")  # a ref's id (`reminder_ref`)

# The changes by hand besides a tick (`Reminders.act`), and the fields of an edit (its
# note may be left out: then it is not changed).
EDIT, DELETE = "edit", "delete"
FIELDS = ("text", "date", "time")
NOTE = "note"
# A reminder as it was read: the write that changes it by hand holds only while it is so.
_AS_READ = "text IS ? AND date IS ? AND time IS ? AND done IS ? AND note IS ?"


@dataclass(frozen=True)
class _Asked:
    """What a list asks for: its first and last day (None: any day), and whether it
    lists the done reminders or the others, and the words they must hold (None: any)."""

    first: Day | None
    last: Day | None
    done: bool
    words: str | None = None


def _today() -> Day:
    return Day.fromisoformat(clock.today())


def _asked(
    date: str | None = None, until: str | None = None, done=None, words=None
) -> _Asked:
    """`list_reminders`' arguments, read as it reads them."""
    first = when.day(date) if date is not None else None
    last = when.day(until) if until is not None else first
    return _Asked(first, last, done is True, words)


def _tab_asked(tab: str) -> _Asked:
    today = _today()
    week_end = today + timedelta(days=6)
    return {
        "today": _Asked(today, today, False),
        "week": _Asked(today, week_end, False),
        "later": _Asked(
            week_end + timedelta(days=1), Day.fromisoformat(LAST_DAY), False
        ),
        "done": _Asked(None, None, True),
    }[tab]


def _tab(asked: _Asked) -> str | None:
    """The tab whose list `asked` is, or None."""
    return next((tab for tab in TABS if _tab_asked(tab) == asked), None)


def _place(row: sqlite3.Row) -> tuple[str, str, int]:
    """Where `row` sits in a list's order: by day, then time (none first), then id."""
    return (row["date"], row["time"] or "", row["id"])


def _found(asked: _Asked, tab: str | None) -> list[sqlite3.Row]:
    """The reminders of the list, in its order (`_place`); Today's has the overdue ones
    before today's."""
    where, params = ["done = ?"], [1 if asked.done else 0]
    if tab == "today":
        where.append("date <= ?")
        params.append(_today().isoformat())
    elif asked.first is not None and asked.last is not None:
        where.append("date BETWEEN ? AND ?")
        params += [asked.first.isoformat(), asked.last.isoformat()]
    store.ensure_ready()
    with store.connect() as conn:
        found = conn.execute(
            f"SELECT {_COLUMNS} FROM reminders WHERE {' AND '.join(where)}", params
        ).fetchall()
    if asked.words is not None:
        from assistant.tools import which  # it reads what the apps show: not at import

        found = [
            row
            for row in found
            if which.about(asked.words, f"{row['text']} {row['note'] or ''}")
        ]
    return sorted(found, key=_place)


def due(first: Day, last: Day, *, overdue: bool) -> list[sqlite3.Row]:
    """The reminders not done of the days from `first` to `last`, in a list's order
    (`_place`); with `overdue`, those of the days before too."""
    asked = _Asked(Day.min if overdue else first, last, False)
    return _found(asked, None)


def under(row: sqlite3.Row, *, whole: bool = False) -> str:
    """The note of the reminder `row`, under its row for the model
    (`app_view.under`)."""
    return app_view.under(None, row["note"], others=False, whole=whole)


def item(row: sqlite3.Row, *, whole: bool = False) -> Item:
    """A stored reminder as a list shows it: its text, when it is (as the person reads
    it, and as stored, its day and time, for the form that edits it), whether it is
    done and whether it is overdue, and its note (None for none); its line for the
    model is `Call the bank | Friday, December 4 at 5:00 PM | overdue`, its note under
    it (`under`, `whole`)."""
    text = row["text"]
    at = when.in_words(Day.fromisoformat(row["date"]), row["time"])
    done = bool(row["done"])
    overdue = not done and row["date"] < _today().isoformat()
    parts = [text, at]
    if overdue:
        parts.append("overdue")
    if done:
        parts.append("done")
    return Item(
        reminder_ref(row["id"]),
        {
            "text": text,
            "when": at,
            "date": row["date"],
            "time": row["time"],
            "done": done,
            "overdue": overdue,
            "note": row["note"],
        },
        " | ".join(parts),
        more=under(row, whole=whole),
    )


def _what(asked: _Asked, tab: str | None) -> str:
    """The list in plain words: "due today or overdue", "on Thursday, December 10"."""
    if tab is not None:
        return WHAT[tab]
    days = ""
    if asked.first is not None and asked.last is not None:
        first = when.in_words(asked.first)
        days = (
            f"on {first}"
            if asked.last == asked.first
            else f"from {first} to {when.in_words(asked.last)}"
        )
    what = f"done {days}".strip() if asked.done else days or "not done"
    if asked.words is None:
        return what
    return f'{what}, about "{app_view.plain(asked.words)}"'


def reminder_ref(rid: int) -> Ref:
    """The ref of the stored reminder `rid`: ``reminder-42``."""
    return Ref(KIND, f"{KIND}-{rid}")


def reminder_id(id: str) -> int | None:
    """A reminder's id as stored, from its ref's id ("reminder-42"); None for one written
    any other way ("42" and "reminder-042" name nothing)."""
    found = _ID.fullmatch(id)
    return None if found is None else int(found[1])


def stored(ids: Sequence[str]) -> dict[str, sqlite3.Row]:
    """The stored reminders of `ids` (refs' ids) still there, by the id as given."""
    wanted = {id: rid for id in ids if (rid := reminder_id(id)) is not None}
    if not wanted:
        return {}
    store.ensure_ready()
    with store.connect() as conn:
        found = conn.execute(
            f"SELECT {_COLUMNS} FROM reminders "
            f"WHERE id IN ({','.join('?' * len(wanted))})",
            list(wanted.values()),
        ).fetchall()
    by_id = {row["id"]: row for row in found}
    return {id: by_id[rid] for id, rid in wanted.items() if rid in by_id}


class Reminders:
    """Reminders' provider (`app_view.Provider`)."""

    app = "reminders"
    title = "Reminders"
    kinds = (KIND,)
    tabs = TABS
    labels = LABELS
    search = False
    actions = ("done", "undone", EDIT, DELETE)
    opens = False

    def list(self, tab: str | None, q: str | None, cursor: str | None) -> Listed:
        """One batch of a tab's list (the first tab with none), from the cursor's place
        on, numbered on from the batch before it; its label is the tab's."""
        if q is not None:
            raise BadRequest("query")
        tab = next(iter(TABS)) if tab is None else tab
        if tab not in TABS:
            raise BadRequest("tab")
        after, first = app_view.place(cursor, (str, str, int))
        found = _found(_tab_asked(tab), tab)
        if after is not None:
            found = [row for row in found if _place(row) > after]
        batch = found[:BATCH]
        more = len(found) > BATCH
        return Listed(
            tuple(item(row) for row in batch),
            app_view.cursor(_place(batch[-1]), first + len(batch)) if more else None,
            LABELS[tab],
            first=first,
        )

    def get(
        self, ids: Sequence[str], what: What | None = None, *, fetch: bool = True
    ) -> dict[str, Item]:
        """The reminders still there, by id (`what` and `fetch` change nothing: they
        are read from this Mac, the same in every list)."""
        return {id: item(row) for id, row in stored(ids).items()}

    def open(self, id: str) -> None:
        """Reminders has no open item."""

    def whole(self, id: str) -> Item | None:
        """The reminder `id` with its whole note; None when it is gone."""
        row = stored([id]).get(id)
        return None if row is None else item(row, whole=True)

    def act(
        self,
        id: str,
        action: str,
        text: str | None = None,
        fields: dict[str, str] | None = None,
        items: Sequence[str] | None = None,
    ) -> Sequence[Ref]:
        """Mark the reminder done ("done") or not done ("undone"); or edit it ("edit",
        with its `fields` ``text``, ``date`` and ``time``, all three, and ``note`` when
        it changes) or delete it ("delete"). An edit is checked by the reminder tools'
        own checks (`tools.reminders`): an empty text (`BadRequest` "text"), a day that
        is not YYYY-MM-DD ("date"), a time that can not be read ("time"; an empty one
        leaves the reminder with no time), the reminder as it is already ("unchanged");
        an empty note removes it; `fields` that are not those strings is "fields". An edit or a delete is
        refused when the reminder changed between its read here and the write
        (`Conflict` "changed"); `NotFound` when it is gone."""
        if action not in self.actions:
            raise BadRequest("action")
        rid = reminder_id(id)
        if rid is None:
            raise NotFound(id)
        if action in (EDIT, DELETE):
            return _by_hand(id, rid, action, fields)
        store.ensure_ready()
        with store.connect() as conn:
            changed = conn.execute(
                "UPDATE reminders SET done=? WHERE id=?",
                (1 if action == "done" else 0, rid),
            ).rowcount
        if not changed:
            raise NotFound(id)
        return [reminder_ref(rid)]


PROVIDER = Reminders()


def _by_hand(
    id: str, rid: int, action: str, fields: dict[str, str] | None
) -> Sequence[Ref]:
    """The reminder `rid` edited or deleted by hand (`Reminders.act`)."""
    from assistant.tools import reminders as tool  # the tools import this module

    row = stored([id]).get(id)
    if row is None:
        raise NotFound(id)
    as_read = [row["text"], row["date"], row["time"], row["done"], row["note"]]
    if action == DELETE:
        store.ensure_ready()
        with store.connect() as conn:
            gone = conn.execute(
                f"DELETE FROM reminders WHERE id=? AND {_AS_READ}", [rid, *as_read]
            ).rowcount
        if not gone:
            _not_written(id)
        return [reminder_ref(rid)]
    text, day, at, note = _edit_fields(fields)
    for word, check, value in (
        ("text", tool._text, text),
        ("date", when.day, day),
        ("time", tool._time, at),
    ):
        try:
            check(value)
        except Failure:
            raise BadRequest(word) from None
    try:
        _, columns, _ = tool._change(rid, None, text, day, at, None, note)
    except Failure:  # the checks above passed: it reads that way, or it is gone
        if not stored([id]):
            raise NotFound(id) from None
        raise BadRequest("unchanged") from None
    with store.connect() as conn:
        written = conn.execute(
            f"UPDATE reminders SET {', '.join(f'{c}=?' for c in columns)} "
            f"WHERE id=? AND {_AS_READ}",
            [*columns.values(), rid, *as_read],
        ).rowcount
    if not written:
        _not_written(id)
    return [reminder_ref(rid)]


def _edit_fields(
    fields: dict[str, str] | None,
) -> tuple[str, str, str, str | None]:
    """An edit's ``text``, ``date`` and ``time``, and its ``note`` (None when it is left
    out): exactly those, each a string; any other `fields` is a `BadRequest`
    ("fields")."""
    if not isinstance(fields, dict):
        raise BadRequest("fields")
    if set(fields) not in (set(FIELDS), {*FIELDS, NOTE}):
        raise BadRequest("fields")
    if not all(isinstance(value, str) for value in fields.values()):
        raise BadRequest("fields")
    return fields["text"], fields["date"], fields["time"], fields.get(NOTE)


def _not_written(id: str) -> None:
    """A change by hand wrote nothing: the reminder is gone (`NotFound`), or it changed
    since it was read here (`Conflict` "changed")."""
    if not stored([id]):
        raise NotFound(id)
    raise Conflict("changed")


def receipt(
    date: str | None = None,
    until: str | None = None,
    done=None,
    words: str | None = None,
    *,
    none: str,
) -> ToolResult:
    """What `list_reminders` tells the model in a chat turn (its arguments; the tab's
    list when they are a tab's): how many it shows (`app_view.SHOWN`: how many matched
    too, when the list was cut at `BATCH`), with one line that says so to the person
    (``data["answer"]``) and the list shown to them (``data["shown"]``).
    When it finds none, `none` (what the model is told) and the list shown empty."""
    asked = _asked(date, until, done, words)
    tab = _tab(asked)
    found = _found(asked, tab)
    items = [item(row) for row in found[:BATCH]]
    what = _what(asked, tab)
    shown = {
        "app": APP.name,
        "what": What(tab, None, what),
        "rows": [(each.ref, n) for n, each in enumerate(items, 1)],
        "open": None,
    }
    if not found:
        return ToolResult(none, data={"shown": shown})
    count, total = len(items), len(found)
    if total > count and tab == "today":
        answer = LISTED_TODAY_CUT.format(count=APP.count(total), shown=count)
    elif total > count:
        answer = LISTED_CUT.format(count=APP.count(total), what=what, shown=count)
    elif tab == "today":
        answer = LISTED_TODAY.format(count=APP.count(count))
    elif count == 1:
        answer = LISTED_ONE.format(what=what)
    else:
        answer = LISTED.format(count=APP.count(count), what=what)
    return ToolResult(
        APP.shown(count, what, total),
        data={"answer": answer, "shown": shown},
    )


def said(
    kind: tuple[str, str], text: str, changed: Sequence[Ref], **facts: str
) -> ToolResult:
    """The result of a change in a chat turn to the reminder whose text is `text`: its
    words of `kind` (`MARKED_DONE`, `CHANGED`, `DELETED`, `ADDED`) with `facts` filled
    in, the text as `app_view.plain` quotes it, and the refs it `changed`."""
    result, answer = kind
    text = app_view.plain(text)
    return ToolResult(
        result.format(text=text, **facts),
        data={"answer": answer.format(text=text, **facts), "changed": list(changed)},
    )


APP = app_view.App(
    name="reminders",
    title=PROVIDER.title,
    noun="reminder",
    nouns="reminders",
    list_tool=LIST_TOOL,
    tabs=TABS,
    rows_head=ROWS_HEAD,
    rows_tail=ROWS_TAIL,
    outside_text=False,  # the user's own text, as `list_reminders`' result is trusted
    empty=EMPTY,
)
