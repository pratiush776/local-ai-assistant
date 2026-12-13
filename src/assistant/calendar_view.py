"""Calendar as an app the island holds (`assistant.app_view`): the user's events, read by
reference.

Its tabs: Today, Tomorrow and This week (the next 7 days, today first). A calendar
holds the user's own events and invitations other people wrote: an invitation, and an
event Splash wrote after reading someone else's text, is others' text
(`written_by_others`, the one place that decides), its row fenced and counted as a
stranger's, as an email's is, and its line naming who invited; the user's own events
are neither. The page reads them through `PROVIDER` (a tab's list in batches of
`BATCH`, by a cursor that holds the last row's place in calendar order, so an event
added or removed between batches is neither skipped nor shown twice; events by id; an
event edited or deleted by hand). A list `list_events` finds in a chat turn is shown to the
person (`receipt`: the result's ``shown``), also when it is empty, and the model is told
only how many (none: what it asked for found nothing); a list
asked with a tab's arguments is that tab's list. A change made in a chat turn names its
event by its title, never by an id the model could take for a row's number, and brings
its fact line, which the model reads as the turn's reply once the user said yes to it
(`said`).
"""

import datetime as dt
import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date as Day
from datetime import timedelta

from assistant import app_view, clock
from assistant.app_view import BadRequest, Conflict, Item, Listed, NotFound, Ref, What
from assistant.tools import store, when
from assistant.tools.tool import Failure, ToolResult

LIST_TOOL = "list_events"
KIND = "event"
BATCH = 25  # rows a list gives at once

# The tabs along the top of the list, in order: each one's id and its label.
TABS = {"today": "Today", "tomorrow": "Tomorrow", "week": "This week"}
# Each tab's list as the page and a message's screen name it (`What.label`).
LABELS = {tab: label.lower() for tab, label in TABS.items()}
# What each tab's list is, in plain words for the model, when a tool lists it.
WHAT = {"today": "today", "tomorrow": "tomorrow", "week": "this week"}

# The lines around the rows for the model (`agent.snapshot.render`). Provisional: to be
# sampled on the model.
ROWS_HEAD = (
    "Calendar is open on the screen. The user is looking at this list ({count}):"
)
ROWS_TAIL = (
    "The user can see this list: do not read it out. To change an "
    "event, give its number."
)
# What the model reads once the list on the screen is empty (every event on it was
# moved away or deleted, or the user's tab has none). Not sampled.
EMPTY = "Calendar is open on the screen. Its list ({what}) is empty."
# The turn's answer when a list was shown (the result's ``answer``): code writes this
# one line and ends the turn, unless the model's next reply asks for a tool (the rest of
# the request) or says more in words (`engine._shown_after_step`). Provisional. A list
# cut at `BATCH` rows says how many matched (`{count}`) and how many it shows
# (`LISTED_CUT`).
LISTED = "You have {count} {what}."
LISTED_CUT = "You have {count} {what}. Showing the first {shown}."
# A change made in a chat turn (`said`), by kind: what the model reads of it, with no id
# that could pass for a row's number, and the fact line the model reads once the user
# said yes, naming the event as its question did (as the turn's reply, or after the
# change's result when the turn went on; the person is shown the receipt:
# `engine.CONFIRMED`); for an event that is others' text, the fact line names it by its
# number on the list, or how many events, never by its title (as Mail's names an email,
# never by its subject: this line is Splash's own). `{when}` is the event's time as the
# question showed it, `{stored}` as the model reads times. Not sampled: the last of each.
CHANGED = (
    'Changed "{title}" ({changes}).',
    'Changed: "{title}", now {when}.',
    "Changed: {event}, now {when}.",
)
DELETED = ('Deleted "{title}".', 'Deleted: "{title}".', "Deleted: {event}.")
ADDED = (
    'Added "{title}" on {stored}.',
    'Added: "{title}", {when}.',
    "Added: {event}, {when}.",
)
INVITED = (
    'Created "{title}" on {stored} with {participants}.',
    'Added: "{title}", {when}.',
    "Added: {event}, {when}.",
)
# Who wrote an invitation, in its line for the model. Not sampled.
INVITED_BY = "invited by {organizer}"

_COLUMNS = "id,title,start,end,location,participants,description,organizer,quotes"

# The changes by hand (`Calendar.act`), and the fields of an edit.
EDIT, DELETE = "edit", "delete"
FIELDS = ("title", "date", "start", "end")
# An event as it was read: the write that changes it by hand holds only while it is so.
_AS_READ = (
    "title IS ? AND start IS ? AND end IS ? AND location IS ? AND participants IS ? "
    "AND description IS ? AND organizer IS ? AND quotes IS ?"
)


def written_by_others(row: sqlite3.Row) -> bool:
    """Whether the stored event `row` is text written by others: an invitation (it
    names who invited, `organizer`), or an event Splash wrote in a turn that had read
    someone else's text (`quotes`). The one place that decides; the user's own events
    are neither."""
    return bool(row["organizer"]) or bool(row["quotes"])


@dataclass(frozen=True)
class _Asked:
    """What a list asks for: its first and last day."""

    first: Day
    last: Day


def _today() -> Day:
    return Day.fromisoformat(clock.today())


def _asked(date: str, until: str | None = None) -> _Asked:
    """`list_events`' arguments, read as it reads them."""
    first = when.day(date)
    return _Asked(first, when.day(until) if until is not None else first)


def _tab_asked(tab: str) -> _Asked:
    today = _today()
    return {
        "today": _Asked(today, today),
        "tomorrow": _Asked(today + timedelta(days=1), today + timedelta(days=1)),
        "week": _Asked(today, today + timedelta(days=6)),
    }[tab]


def _tab(asked: _Asked) -> str | None:
    """The tab whose list `asked` is, or None."""
    return next((tab for tab in TABS if _tab_asked(tab) == asked), None)


def _place(row: sqlite3.Row) -> tuple[str, int, str]:
    """Where `row` sits in calendar order: by start, then by id as a number (#9 before
    #10), then by id, as `list_events` lists them."""
    event_id = str(row["id"])
    return (row["start"], int(event_id) if event_id.isdigit() else 0, event_id)


def _found(asked: _Asked) -> list[sqlite3.Row]:
    """The events of the list, in calendar order (`_place`)."""
    store.ensure_ready()
    with store.connect() as conn:
        found = conn.execute(
            f"SELECT {_COLUMNS} FROM events WHERE substr(start, 1, 10) BETWEEN ? AND ?",
            (asked.first.isoformat(), asked.last.isoformat()),
        ).fetchall()
    return sorted(found, key=_place)


def _when(start: dt.datetime, end: dt.datetime, one_day: bool) -> str:
    """When an event is, as the person reads it: its times alone in a list of one day
    ("9:00–9:30 AM"), with its day otherwise or when it ends on another day
    ("Tuesday, December 8, 9:00–9:30 AM")."""
    if one_day and start.date() == end.date():
        return when.clock_span(start, end)
    return when.span_in_words(start, end)


def _item(row: sqlite3.Row, one_day: bool) -> Item:
    """A stored event as a list shows it: its title, when it is (`_when`: `one_day`, a
    list of one day; and as stored, its day and its start and end times, for the form
    that edits it), where (None when it does not say) and who invited it (the
    organizer's address; None for the person's own event); its line for the model is
    `Dentist | 2:00–3:00 PM | Main St`, and an invitation's names who invited
    (`INVITED_BY`). An event that is others' text says so (`written_by_others`)."""
    start = dt.datetime.fromisoformat(row["start"])
    end = dt.datetime.fromisoformat(row["end"])
    at = _when(start, end, one_day)
    where = row["location"] or None
    invited_by = row["organizer"] or None
    parts = [row["title"], at]
    if where:
        parts.append(where)
    if invited_by:
        parts.append(INVITED_BY.format(organizer=invited_by))
    return Item(
        Ref(KIND, str(row["id"])),
        {
            "title": row["title"],
            "when": at,
            "date": start.date().isoformat(),
            "start": f"{start:%H:%M}",
            "end": f"{end:%H:%M}",
            "where": where,
            "invited_by": invited_by,
        },
        " | ".join(parts),
        outside_text=written_by_others(row),
    )


def _what(asked: _Asked, tab: str | None) -> str:
    """The list in plain words: "today", "on Tuesday, December 8"."""
    if tab is not None:
        return WHAT[tab]
    first = when.in_words(asked.first)
    if asked.last == asked.first:
        return f"on {first}"
    return f"from {first} to {when.in_words(asked.last)}"


def _one_day(what: What | None) -> bool:
    """Whether the list `what` is of one day: one of the one-day tabs, or a list
    `list_events` made of one day (`_what` names it "on <day>")."""
    if what is None:
        return False
    if what.tab is not None:
        asked = _tab_asked(what.tab) if what.tab in TABS else None
        return asked is not None and asked.first == asked.last
    return what.q is None and what.label.startswith("on ")


def _cursor(row: sqlite3.Row, following: int) -> str:
    """The cursor of the batch after `row`, which starts at position `following`."""
    return json.dumps([*_place(row), following])


def _after(cursor: str | None) -> tuple[tuple[str, int, str] | None, int]:
    """The place a cursor of `_cursor` holds (None for no cursor) and the position
    its batch starts at. Any other is a `BadRequest` ("cursor")."""
    if cursor is None:
        return None, 1
    try:
        start, number, event_id, first = json.loads(cursor)
    except (ValueError, TypeError):
        raise BadRequest("cursor") from None
    if not (
        isinstance(start, str) and type(number) is int and isinstance(event_id, str)
    ):
        raise BadRequest("cursor")
    if type(first) is not int or first < 1:
        raise BadRequest("cursor")
    return (start, number, event_id), first


class Calendar:
    """Calendar's provider (`app_view.Provider`)."""

    app = "calendar"
    title = "Calendar"
    kinds = (KIND,)
    tabs = TABS
    labels = LABELS
    search = False
    actions = (EDIT, DELETE)
    opens = False

    def list(self, tab: str | None, q: str | None, cursor: str | None) -> Listed:
        """One batch of a tab's list (the first tab with none), from the cursor's place
        on, numbered on from the batch before it; its label is the tab's."""
        if q is not None:
            raise BadRequest("query")
        tab = next(iter(TABS)) if tab is None else tab
        if tab not in TABS:
            raise BadRequest("tab")
        after, first = _after(cursor)
        asked = _tab_asked(tab)
        found = _found(asked)
        if after is not None:
            found = [row for row in found if _place(row) > after]
        batch = found[:BATCH]
        more = len(found) > BATCH
        one_day = asked.first == asked.last
        return Listed(
            tuple(_item(row, one_day) for row in batch),
            _cursor(batch[-1], first + len(batch)) if more else None,
            LABELS[tab],
            first=first,
        )

    def get(
        self, ids: Sequence[str], what: What | None = None, *, fetch: bool = True
    ) -> dict[str, Item]:
        """The events of `ids` still there, as the list `what` shows them: in a list
        of one day (`_one_day`) by their times alone, else each with its day (`fetch`
        changes nothing: they are read from this Mac)."""
        one_day = _one_day(what)
        return {id: _item(row, one_day) for id, row in _stored(ids).items()}

    def open(self, id: str) -> None:
        """Calendar has no open item."""

    def act(
        self,
        id: str,
        action: str,
        text: str | None = None,
        fields: dict[str, str] | None = None,
    ) -> Sequence[Ref]:
        """Edit the event ("edit", with its `fields` ``title``, ``date``, ``start`` and
        ``end``, all four) or delete it ("delete"). An edit is checked by the calendar
        tools' own checks (`tools.calendar`): an empty title (`BadRequest` "title"), a
        day that is not YYYY-MM-DD ("date"), a start or an end that can not be read as a
        time of day ("start", "end"), an end not after the start ("end"), the event as it
        is already ("unchanged"); `fields` that are not those strings is "fields". An
        event that ends on a later day than it starts keeps that many days between them.
        Only its title and times change: who invited it, and whether it is others' text
        (``quotes``), stay as they are. An edit or a delete is refused when the event
        changed between its read here and the write (`Conflict` "changed"); `NotFound`
        when it is gone."""
        if action not in self.actions:
            raise BadRequest("action")
        row = _stored([id]).get(id)
        if row is None:
            raise NotFound(id)
        as_read = [row[column] for column in _COLUMNS.split(",")[1:]]
        if action == DELETE:
            store.ensure_ready()
            with store.connect() as conn:
                gone = conn.execute(
                    f"DELETE FROM events WHERE id=? AND {_AS_READ}", [id, *as_read]
                ).rowcount
            if not gone:
                _not_written(id)
            return [Ref(KIND, id)]
        title, start, end = _edit(row, fields)
        with store.connect() as conn:
            written = conn.execute(
                f"UPDATE events SET title=?, start=?, end=? WHERE id=? AND {_AS_READ}",
                [
                    title,
                    start.isoformat(timespec="minutes"),
                    end.isoformat(timespec="minutes"),
                    id,
                    *as_read,
                ],
            ).rowcount
        if not written:
            _not_written(id)
        return [Ref(KIND, id)]


PROVIDER = Calendar()


def _stored(ids: Sequence[str]) -> dict[str, sqlite3.Row]:
    """The stored events of `ids` still there, by id."""
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return {}
    store.ensure_ready()
    with store.connect() as conn:
        found = conn.execute(
            f"SELECT {_COLUMNS} FROM events "
            f"WHERE id IN ({','.join('?' * len(wanted))})",
            wanted,
        ).fetchall()
    return {str(row["id"]): row for row in found}


def _edit(
    row: sqlite3.Row, fields: dict[str, str] | None
) -> tuple[str, dt.datetime, dt.datetime]:
    """The title, start and end an edit by hand gives the event `row` (`Calendar.act`).
    Any other `fields` than the four strings is a `BadRequest` ("fields"); a field the
    calendar tools would refuse is one naming it; the event as it is already is
    "unchanged"."""
    from assistant.tools import calendar as tool  # the tools import this module

    if not isinstance(fields, dict) or set(fields) != set(FIELDS):
        raise BadRequest("fields")
    if not all(isinstance(value, str) for value in fields.values()):
        raise BadRequest("fields")
    for word, check, value in (
        ("title", tool._title, fields["title"]),
        ("date", when.day, fields["date"]),
        ("start", when.time_of_day, fields["start"]),
        ("end", when.time_of_day, fields["end"]),
    ):
        try:
            check(value)
        except Failure:
            raise BadRequest(word) from None
    title = tool._title(fields["title"])
    old_start = dt.datetime.fromisoformat(row["start"])
    old_end = dt.datetime.fromisoformat(row["end"])
    start = tool._at(fields["date"], fields["start"])
    end = tool._at(fields["date"], fields["end"]) + timedelta(
        days=(old_end.date() - old_start.date()).days
    )
    if end <= start:
        raise BadRequest("end")
    if (title, start, end) == (row["title"], old_start, old_end):
        raise BadRequest("unchanged")
    return title, start, end


def _not_written(id: str) -> None:
    """A change by hand wrote nothing: the event is gone (`NotFound`), or it changed
    since it was read here (`Conflict` "changed")."""
    if not _stored([id]):
        raise NotFound(id)
    raise Conflict("changed")


def receipt(date: str, until: str | None = None, *, none: str) -> ToolResult:
    """What `list_events` tells the model in a chat turn (its arguments; the tab's
    list when they are a tab's): how many it shows (`app_view.SHOWN`: how many matched
    too, when the list was cut at `BATCH`), with the turn's one-line answer
    (``data["answer"]``), the rows with details for a question about the list
    (``data["details"]``, `_details`), and the list shown to the person
    (``data["shown"]``). When it finds none, `none` (what the model is told) and the
    list shown empty. A result whose rows hold an invitation holds text written by
    others (`ToolResult.outside_text`), as a list of emails does."""
    asked = _asked(date, until)
    tab = _tab(asked)
    found = _found(asked)
    rows = found[:BATCH]
    one_day = asked.first == asked.last
    items = [_item(row, one_day) for row in rows]
    what = _what(asked, tab)
    listed = {
        "app": APP.name,
        "what": What(tab, None, what),
        "rows": [(item.ref, n) for n, item in enumerate(items, 1)],
        "open": None,
    }
    if not found:
        return ToolResult(none, data={"shown": listed})
    shown, total = len(items), len(found)
    if total > shown:
        answer = LISTED_CUT.format(count=APP.count(total), what=what, shown=shown)
    else:
        answer = LISTED.format(count=APP.count(shown), what=what)
    return ToolResult(
        APP.shown(shown, what, total),
        data={"answer": answer, "details": _details(rows, items), "shown": listed},
        outside_text=any(item.outside_text for item in items),
    )


def _details(rows: Sequence[sqlite3.Row], items: Sequence[Item]) -> str:
    """The rows as the model reads them (number, title, when and where, who invited),
    each followed by who is invited and the event's note when it has them: an
    invitation's note marked line by line as the inviter's words (`app_view.quoted`).
    No ids."""
    lines = []
    for n, (row, item) in enumerate(zip(rows, items, strict=True), 1):
        lines.append(f"{n}. {item.line}")
        if row["participants"]:
            lines.append(f"   with: {row['participants']}")
        if row["description"] and item.outside_text:
            lines.append("   note:")
            quoted = app_view.quoted(row["description"])
            lines += [f"   {line}" for line in quoted.split("\n")]
        elif row["description"]:
            lines.append(f"   note: {row['description']}")
    return "\n".join(lines)


def said(
    kind: tuple[str, str, str],
    title: str,
    changed: Sequence[Ref],
    *,
    others: bool,
    number: int | None = None,
    **facts: str,
) -> ToolResult:
    """The result of a change in a chat turn to the event whose title is `title`: its
    words of `kind` (`CHANGED`, `DELETED`, `ADDED`, `INVITED`) with `facts` filled in,
    the title as `app_view.plain` quotes it, and the refs it `changed`. For an event
    that is others' text (`others`, `written_by_others`) the result holds text written
    by others (`ToolResult.outside_text`), and its fact line names the event by the
    `number` the request gave it, else how many events, never by its title."""
    result, answer, unnamed = kind
    title = app_view.plain(title)
    if others:
        event = f"event {number}" if number is not None else APP.count(len(changed))
        line = unnamed.format(event=event, **facts)
    else:
        line = answer.format(title=title, **facts)
    return ToolResult(
        result.format(title=title, **facts),
        data={"answer": line, "changed": list(changed)},
        outside_text=others,
    )


APP = app_view.App(
    name="calendar",
    title=PROVIDER.title,
    noun="event",
    nouns="events",
    list_tool=LIST_TOOL,
    tabs=TABS,
    rows_head=ROWS_HEAD,
    rows_tail=ROWS_TAIL,
    # the user's own calendar; a row that is an invitation says so (`Item.outside_text`)
    outside_text=False,
    empty=EMPTY,
)
