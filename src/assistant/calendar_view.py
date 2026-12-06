"""Calendar as an app on the chat's screen (`assistant.app_view`): the user's events in a
numbered list, held by code.

Its tabs: Today, Tomorrow and This week (the next 7 days, today first). Its rows are the
user's own calendar, trusted as `list_events`' result is: not fenced, and never counted
as a stranger's. `list_events` shows its list as the chat's view when it is the only
tool of the turn that makes a list and it finds an event (`show`); a list asked with a
tab's arguments is that tab's list. A list shows `MOST` rows at most and says how many
matched when there are more (`View.total`). The model points at a row by its number to
change or delete that event (`numbered`: a row of the list its reply was written
from). The user has no clicks on a row. After any change the view is listed again as
it was asked (`refresh`): a new version of the same list. A change made while the list
is on the screen names its event by its title, never by an id the model could take for
a row's number, and brings its fact line, which the model reads as the turn's reply
once the user said yes to it (`said`).
"""

import datetime as dt
from dataclasses import dataclass, replace
from datetime import date as Day
from datetime import timedelta

from assistant import app_view, clock
from assistant.tools import store, when
from assistant.tools.tool import Failure, ToolResult

LIST_TOOL = "list_events"
MOST = 20  # rows a list shows at most: as many as `list_events` gives back whole

# The tabs along the top of the list, in order: each one's id and its label.
TABS = {"today": "Today", "tomorrow": "Tomorrow", "week": "This week"}
# What each tab's list is, in plain words for the model.
WHAT = {"today": "today", "tomorrow": "tomorrow", "week": "this week"}

# The lines around the rows for the model (`context.builder`). Provisional: to be
# sampled on the model.
ROWS_HEAD = (
    "Calendar is open on the screen. The user is looking at this list ({count}):"
)
ROWS_TAIL = (
    "The user can see this list: do not repeat it, say one short line. To change an "
    "event, give its number."
)
# What the model reads once the list on the screen is empty (every event on it was
# moved away or deleted, or the user's tab has none). Not sampled.
EMPTY = "Calendar is open on the screen. Its list ({what}) is empty."
# The turn's answer when a list was shown (the result's ``answer``): code writes this
# one line and ends the turn. Provisional. A list cut at `MOST` rows says how many
# matched (`{count}`) and how many it shows (`LISTED_CUT`).
LISTED = "You have {count} {what}."
LISTED_CUT = "You have {count} {what}. Showing the first {shown}."
# A change made while the list is on the screen (`said`), by kind: what the model reads
# of it, with no id that could pass for a row's number, and the fact line the model
# reads as the turn's reply once the user said yes, naming the event as its question
# did (the person is shown an acknowledgement: `engine.ACKNOWLEDGEMENTS`). `{when}` is the
# event's time as the question showed it, `{stored}` as the model reads times.
CHANGED = ('Changed "{title}" ({changes}).', 'Changed: "{title}", now {when}.')
DELETED = ('Deleted "{title}".', 'Deleted: "{title}".')
ADDED = ('Added "{title}" on {stored}.', 'Added: "{title}", {when}.')
INVITED = (
    'Created "{title}" on {stored} with {participants}.',
    'Added: "{title}", {when}.',
)

# By start, then by id as a number (#9 before #10), as `list_events` lists them.
_ORDER = "ORDER BY start, CAST(id AS INTEGER), id"


@dataclass(frozen=True)
class Row:
    """One event of the list: its number, its id (backend only), its title, when it is
    (as the person reads it) and where, or None."""

    n: int
    event_id: str
    title: str
    when: str
    where: str | None

    def line(self) -> str:
        """The row as the model reads it: `2. Dentist | 2:00–3:00 PM | Main St`."""
        parts = [f"{self.n}. {self.title}", self.when]
        if self.where:
            parts.append(self.where)
        return " | ".join(parts)

    def page(self) -> dict:
        return {
            "n": self.n,
            "title": self.title,
            "when": self.when,
            "where": self.where,
        }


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


def _tab_arguments(tab: str) -> dict:
    """The `list_events` arguments that make the list of `tab` (`TABS`)."""
    asked = _tab_asked(tab)
    arguments = {"date": asked.first.isoformat()}
    if asked.last != asked.first:
        arguments["until"] = asked.last.isoformat()
    return arguments


def _tab(asked: _Asked) -> str | None:
    """The tab whose list `asked` is, or None."""
    return next((tab for tab in TABS if _tab_asked(tab) == asked), None)


def _when(start: dt.datetime, end: dt.datetime, one_day: bool) -> str:
    """When an event is, as the person reads it: its times alone in a list of one day
    ("9:00–9:30 AM"), with its day in a list of several days or when it ends on
    another day ("Tuesday, December 8, 9:00–9:30 AM")."""
    if one_day and start.date() == end.date():
        return when.clock_span(start, end)
    return when.span_in_words(start, end)


def _rows(asked: _Asked) -> tuple[tuple[Row, ...], int]:
    """The events of the list (`MOST` at most), in calendar order, and how many
    matched."""
    with store.connect() as conn:
        found = conn.execute(
            "SELECT id,title,start,end,location FROM events "
            f"WHERE substr(start, 1, 10) BETWEEN ? AND ? {_ORDER}",
            (asked.first.isoformat(), asked.last.isoformat()),
        ).fetchall()
    one_day = asked.first == asked.last
    rows = tuple(
        Row(
            n=n,
            event_id=str(r["id"]),
            title=r["title"],
            when=_when(
                dt.datetime.fromisoformat(r["start"]),
                dt.datetime.fromisoformat(r["end"]),
                one_day,
            ),
            where=r["location"] or None,
        )
        for n, r in enumerate(found[:MOST], start=1)
    )
    return rows, len(found)


def _what(asked: _Asked, tab: str | None) -> str:
    """The list in plain words: "today", "on Tuesday, December 8"."""
    if tab is not None:
        return WHAT[tab]
    first = when.in_words(asked.first)
    if asked.last == asked.first:
        return f"on {first}"
    return f"from {first} to {when.in_words(asked.last)}"


def _as_of() -> str:
    return clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")


def show(date: str, until: str | None = None) -> "View | None":
    """Show the events `list_events` was asked for (its arguments) as the chat's view
    (`app_view.current`): the tab's list when they are a tab's arguments, the version
    after the chat's latest, no question. Nothing is shown when no chat's view is held,
    when another tool of the turn makes a list (`Screen.lists`), or when the model's
    list finds no event (the user's click shows an empty list). The view shown, or
    None."""
    screen = app_view.current.get()
    if screen is None or not screen.lists <= {LIST_TOOL}:
        return None
    asked = _asked(date, until)
    tab = _tab(asked)
    rows, total = _rows(asked)
    if not rows and screen.request_id is not None:
        return None
    what = _what(asked, tab)
    given = {"date": date, "until": until}
    view = View(
        version=screen.version + 1,
        title=TABS[tab] if tab is not None else what[:1].upper() + what[1:],
        what=what,
        as_of=_as_of(),
        rows=rows,
        total=total,
        request_id=screen.request_id,
        tab=tab,
        arguments=None
        if tab is not None
        else {key: value for key, value in given.items() if value is not None},
    )
    screen.show(view)
    return view


def receipt(view: "View") -> ToolResult:
    """What `list_events` tells the model after showing `view` with rows
    (`app_view.SHOWN`: how many matched too, when the list was cut), with the turn's
    one-line answer (``data["answer"]``) and the rows with details for a question about
    the list (``data["details"]``, `_details`)."""
    shown = len(view.rows)
    total = view.total if view.total is not None else shown
    if total > shown:
        answer = LISTED_CUT.format(count=APP.count(total), what=view.what, shown=shown)
    else:
        answer = LISTED.format(count=APP.count(shown), what=view.what)
    return ToolResult(
        APP.shown(shown, view.what, view.total),
        data={"answer": answer, "details": _details(view)},
    )


def _details(view: "View") -> str:
    """The rows of `view` as the model reads them (`Row.line`: number, title, when and
    where), each followed by who is invited and the event's note when it has them, read
    from the calendar now. No ids."""
    ids = [row.event_id for row in view.rows]
    with store.connect() as conn:
        found = conn.execute(
            "SELECT id,participants,description FROM events "
            f"WHERE id IN ({','.join('?' * len(ids))})",
            ids,
        ).fetchall()
    extra = {str(r["id"]): r for r in found}
    lines = []
    for row in view.rows:
        lines.append(row.line())
        event = extra.get(row.event_id)
        if event is not None and event["participants"]:
            lines.append(f"   with: {event['participants']}")
        if event is not None and event["description"]:
            lines.append(f"   note: {event['description']}")
    return "\n".join(lines)


def refresh() -> None:
    """After a change to the events: the Calendar view held, when there is one, listed
    again as it was asked (its tab's list on the day it is now), as the next version of
    the same list, with no question waiting (`Screen.refresh`: the model reads it as a
    new list at the newest point)."""
    screen = app_view.current.get()
    view = app_view.shown(APP)
    if screen is None or not isinstance(view, View):
        return
    asked = (
        _tab_asked(view.tab) if view.tab is not None else _asked(**view.arguments or {})
    )
    rows, total = _rows(asked)
    screen.refresh(
        replace(
            view,
            version=screen.version + 1,
            as_of=_as_of(),
            rows=rows,
            total=total,
            asking=None,
        )
    )


def numbered(n: int) -> Row:
    """The row numbered `n` in the Calendar list the request's numbers name
    (`app_view.seen`: the list its reply was written from), with the id and the title
    of its event as they were then. A number that names none is a `Failure` that says
    what is on that list."""
    view = app_view.seen(APP)
    row = view.row(n) if view is not None else None
    if row is None:
        raise Failure(f"There is no event {n}. {APP.on_screen(view)}")
    return row


def ask(event_id: str) -> None:
    """Mark the row showing the event `event_id`, when it is on the screen, as the one
    a question is about (the view's `asking`)."""
    screen = app_view.current.get()
    view = app_view.shown(APP)
    if screen is not None and isinstance(view, View):
        n = view.numbered(event_id)
        if n is not None:
            screen.ask(n)


def said(kind: tuple[str, str], title: str, **facts: str) -> ToolResult | None:
    """The result of a change to the event whose title is `title`, when a Calendar list
    is on the screen: its words of `kind` (`CHANGED`, `DELETED`, `ADDED`, `INVITED`)
    with `facts` filled in, the title as `app_view.plain` quotes it. None when no
    Calendar list is on the screen: the tool says it its own way."""
    if app_view.shown(APP) is None:
        return None
    result, answer = kind
    title = app_view.plain(title)
    return ToolResult(
        result.format(title=title, **facts),
        data={"answer": answer.format(title=title, **facts)},
    )


def _act(action: str, n: int) -> None:
    """Calendar has no click on a row (`App.row_actions` is empty)."""


def _event_line(event: dict) -> None:
    """No click on a row of Calendar, so no line for one."""


APP = app_view.App(
    name="calendar",
    title="Calendar",
    noun="event",
    nouns="events",
    list_tool=LIST_TOOL,
    tabs=TABS,
    tab_arguments=_tab_arguments,
    rows_head=ROWS_HEAD,
    rows_tail=ROWS_TAIL,
    outside_text=False,  # the user's own calendar, as `list_events`' result is trusted
    always_shows=False,
    row_actions=(),
    act=_act,
    event_line=_event_line,
    empty=EMPTY,
)


@dataclass(frozen=True)
class View(app_view.View):
    """The chat's view while it is Calendar's. `arguments` are the `list_events`
    arguments that made a list that is no tab's (None for a tab's list): it is listed
    again by them."""

    arguments: dict | None = None

    app = APP
    row_type = Row

    def numbered(self, event_id: str) -> int | None:
        """The number of the row showing the event `event_id`, or None."""
        return next((row.n for row in self.rows if row.event_id == event_id), None)
