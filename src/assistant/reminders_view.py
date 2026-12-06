"""Reminders as an app on the chat's screen (`assistant.app_view`): the user's reminders
in a numbered list, held by code.

Its tabs: Today (due today, and the overdue ones: not done, of a day before today), This
week (the next 7 days, today first), Later (after them) and Done. Its rows are the
user's own text, trusted as `list_reminders`' result is: not fenced, and never counted
as a stranger's. `list_reminders` shows its list as the chat's view when it is the only
tool of the turn that makes a list and it finds a reminder (`show`); a list asked with
a tab's arguments is that tab's list, so the model's list of today holds the overdue
ones too. A list shows `BATCH` rows first, and `BATCH` more each time the user asks
for more (`APP.more`, by place in the list's own order), and says how many matched
when there are more (`View.total`). The model points at a row by its number to change
or delete that reminder (`numbered`: a row of the list its reply was written from); the
user's click marks a row done or not done at once (`APP.act`). After any change the
view is listed again as it was asked, as many rows as it held (`refresh`): a new
version of the same list. A change made while
the list is on the screen names its reminder by its text, never by an id the model
could take for a row's number, and brings its fact line, which the model reads as the
turn's reply once the user said yes to it (`said`).
"""

import logging
from dataclasses import dataclass, replace
from datetime import date as Day
from datetime import timedelta

from assistant import app_view, clock
from assistant.tools import store, when
from assistant.tools.tool import Failure, ToolResult

log = logging.getLogger(__name__)

LIST_TOOL = "list_reminders"
BATCH = 25  # rows a list shows first, and adds each time the user asks for more
LAST_DAY = (
    "9999-12-31"  # where the Later tab's range ends, as `list_reminders` reads it
)

# The tabs along the top of the list, in order: each one's id and its label.
TABS = {"today": "Today", "week": "This week", "later": "Later", "done": "Done"}
# What each tab's list is, in plain words for the model.
WHAT = {
    "today": "due today or overdue",
    "week": "for the next 7 days",
    "later": "after the next 7 days",
    "done": "done",
}

# The lines around the rows for the model (`context.builder`). Provisional: to be
# sampled on the model.
ROWS_HEAD = (
    "Reminders is open on the screen. The user is looking at this list ({count}):"
)
ROWS_TAIL = (
    "The user can see this list: do not repeat it, say one short line. To change a "
    "reminder, give its number."
)
# The lines around the rows on the person's screen when the list holds more
# (`app_view.App.window_head`, `window_tail`). Provisional: to be sampled.
WINDOW_HEAD = (
    "Reminders is open on the screen. The user is looking at a list of {loaded} "
    "reminders. Rows {first} to {last} are on their screen now:"
)
WINDOW_TAIL = (
    "The other rows are a scroll away: the user may name any of the {loaded} by its "
    "number."
)
# What the model reads once the list on the screen is empty (every reminder on it was
# done or deleted, or the user's tab has none). Not sampled.
EMPTY = "Reminders is open on the screen. Its list ({what}) is empty."
# The turn's answer when a list was shown (the result's ``answer``): code writes this
# one line and ends the turn. A list cut at `BATCH` rows says how many matched
# (`{count}`) and how many it shows (`*_CUT`, not sampled).
LISTED_TODAY = "You have {count} today."
LISTED = "Here are {count} ({what})."
LISTED_ONE = "Here is 1 reminder ({what})."
LISTED_TODAY_CUT = "You have {count} today. Showing the first {shown}."
LISTED_CUT = "You have {count} ({what}). Showing the first {shown}."
# A change made while the list is on the screen (`said`), by kind: what the model reads
# of it, with no id that could pass for a row's number, and the fact line the model
# reads as the turn's reply once the user said yes, naming the reminder as its question
# did (the person is shown an acknowledgement: `engine.ACKNOWLEDGEMENTS`). `{when}` is
# the day as the question showed it, `{stored}` as the model reads days.
MARKED_DONE = ('Changed "{text}" ({changes}).', 'Done: "{text}".')
CHANGED = ('Changed "{text}" ({changes}).', 'Changed: "{text}", now {when}.')
DELETED = ('Deleted "{text}".', 'Deleted: "{text}".')
ADDED = ('Added "{text}" for {stored}.', 'Added: "{text}", {when}.')


@dataclass(frozen=True)
class Row:
    """One reminder of the list: its number, its id (backend only), its text, when it
    is (as the person reads it), whether it is done, and whether it is overdue."""

    n: int
    reminder_id: int
    text: str
    when: str
    done: bool
    overdue: bool

    def line(self) -> str:
        """The row as the model reads it: `2. Call the bank | Friday, December 4 at
        5:00 PM | overdue`."""
        parts = [f"{self.n}. {self.text}", self.when]
        if self.overdue:
            parts.append("overdue")
        if self.done:
            parts.append("done")
        return " | ".join(parts)

    def page(self) -> dict:
        return {
            "n": self.n,
            "text": self.text,
            "when": self.when,
            "done": self.done,
            "overdue": self.overdue,
        }


@dataclass(frozen=True)
class _Asked:
    """What a list asks for: its first and last day (None: any day), and whether it
    lists the done reminders or the others."""

    first: Day | None
    last: Day | None
    done: bool


def _today() -> Day:
    return Day.fromisoformat(clock.today())


def _asked(date: str | None = None, until: str | None = None, done=None) -> _Asked:
    """`list_reminders`' arguments, read as it reads them."""
    first = when.day(date) if date is not None else None
    last = when.day(until) if until is not None else first
    return _Asked(first, last, done is True)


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


def _tab_arguments(tab: str) -> dict:
    """The `list_reminders` arguments that make the list of `tab` (`TABS`)."""
    asked = _tab_asked(tab)
    arguments: dict = {}
    if asked.first is not None:
        arguments["date"] = asked.first.isoformat()
    if asked.last is not None and asked.last != asked.first:
        arguments["until"] = asked.last.isoformat()
    if asked.done:
        arguments["done"] = True
    return arguments


def _tab(asked: _Asked) -> str | None:
    """The tab whose list `asked` is, or None."""
    return next((tab for tab in TABS if _tab_asked(tab) == asked), None)


def _rows(
    asked: _Asked, tab: str | None, start: int = 0, most: int = BATCH
) -> tuple[tuple[Row, ...], int]:
    """The reminders of the list from place `start` on (`most` at most, numbered from
    `start` + 1), by day, then time (none first), then id; Today's has the overdue
    ones before today's. And how many matched."""
    today = _today().isoformat()
    where, params = ["done = ?"], [1 if asked.done else 0]
    if tab == "today":
        where.append("date <= ?")
        params.append(today)
    elif asked.first is not None and asked.last is not None:
        where.append("date BETWEEN ? AND ?")
        params += [asked.first.isoformat(), asked.last.isoformat()]
    with store.connect() as conn:
        found = conn.execute(
            f"SELECT id,text,date,time,done FROM reminders WHERE {' AND '.join(where)} "
            "ORDER BY date,time,id",
            params,
        ).fetchall()
    rows = tuple(
        Row(
            n=n,
            reminder_id=r["id"],
            text=r["text"],
            when=when.in_words(Day.fromisoformat(r["date"]), r["time"]),
            done=bool(r["done"]),
            overdue=not r["done"] and r["date"] < today,
        )
        for n, r in enumerate(found[start : start + most], start=start + 1)
    )
    return rows, len(found)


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
    if asked.done:
        return f"done {days}".strip()
    return days or "not done"


def _as_of() -> str:
    return clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")


def show(date: str | None = None, until: str | None = None, done=None) -> "View | None":
    """Show the reminders `list_reminders` was asked for (its arguments) as the chat's
    view (`app_view.current`): the tab's list when they are a tab's arguments, the
    version after the chat's latest, no question. Nothing is shown when no chat's view
    is held, when another tool of the turn makes a list (`Screen.lists`), or when the
    model's list finds no reminder (the user's click shows an empty list). The view
    shown, or None."""
    screen = app_view.current.get()
    if screen is None or not screen.lists <= {LIST_TOOL}:
        return None
    asked = _asked(date, until, done)
    tab = _tab(asked)
    rows, total = _rows(asked, tab)
    if not rows and screen.request_id is not None:
        return None
    what = _what(asked, tab)
    given = {"date": date, "until": until, "done": done}
    view = View(
        version=screen.version + 1,
        title=TABS[tab] if tab is not None else what[:1].upper() + what[1:],
        what=what,
        as_of=_as_of(),
        rows=rows,
        total=total,
        request_id=screen.request_id,
        tab=tab,
        more=app_view.has_more(len(rows), total),
        arguments=None
        if tab is not None
        else {key: value for key, value in given.items() if value is not None},
    )
    screen.show(view)
    return view


def receipt(view: "View") -> ToolResult:
    """What `list_reminders` tells the model after showing `view` with rows
    (`app_view.SHOWN`: how many matched too, when the list was cut), with the turn's
    one-line answer (``data["answer"]``) and the rows on the person's screen as the
    model reads them for a question about the list (``data["details"]``: they are the
    details)."""
    count = len(view.rows)
    total = view.total if view.total is not None else count
    if total > count and view.tab == "today":
        answer = LISTED_TODAY_CUT.format(count=APP.count(total), shown=count)
    elif total > count:
        answer = LISTED_CUT.format(count=APP.count(total), what=view.what, shown=count)
    elif view.tab == "today":
        answer = LISTED_TODAY.format(count=APP.count(count))
    elif count == 1:
        answer = LISTED_ONE.format(what=view.what)
    else:
        answer = LISTED.format(count=APP.count(count), what=view.what)
    details = "\n".join(row.line() for row in view.in_window())
    return ToolResult(
        APP.shown(count, view.what, view.total),
        data={"answer": answer, "details": details},
    )


def _asked_of(view: "View") -> _Asked:
    """What the list of `view` asks for: its tab's list on the day it is now, or the
    arguments that made it."""
    if view.tab is not None:
        return _tab_asked(view.tab)
    return _asked(**view.arguments or {})


def refresh() -> None:
    """After a change to the reminders: the Reminders view held, when there is one,
    listed again as it was asked (`_asked_of`), as many rows as it held (`BATCH` at
    least, `app_view.CEILING` at most), as the next version of the same list, with no
    question waiting (`Screen.refresh`: the model reads it as a new list at the newest
    point)."""
    screen = app_view.current.get()
    view = app_view.shown(APP)
    if screen is None or not isinstance(view, View):
        return
    most = min(max(BATCH, len(view.rows)), app_view.CEILING)
    rows, total = _rows(_asked_of(view), view.tab, most=most)
    screen.refresh(
        replace(
            view,
            version=screen.version + 1,
            as_of=_as_of(),
            rows=rows,
            total=total,
            asking=None,
            more=app_view.has_more(len(rows), total),
        )
    )


def _more() -> bool:
    """The next `BATCH` reminders of the list held added to it, by place in its order
    (`app_view.App.more`), numbered on from its last row and never past
    `app_view.CEILING`: the next version of the same list. Whether they were (False
    when no Reminders list that can load more is held)."""
    screen = app_view.current.get()
    view = app_view.shown(APP)
    if screen is None or not isinstance(view, View) or not view.more:
        return False
    held = len(view.rows)
    rows, total = _rows(
        _asked_of(view),
        view.tab,
        start=held,
        most=min(BATCH, app_view.CEILING - held),
    )
    grown = view.rows + rows
    screen.show(
        replace(
            view,
            version=screen.version + 1,
            rows=grown,
            total=total,
            more=app_view.has_more(len(grown), total),
        )
    )
    return True


def numbered(n: int) -> Row:
    """The row numbered `n` in the Reminders list the request's numbers name
    (`app_view.seen`: the list its reply was written from), with the id and the text
    of its reminder as they were then. A number that names none is a `Failure` that
    says what is on that list."""
    view = app_view.seen(APP)
    row = view.row(n) if view is not None else None
    if row is None:
        raise Failure(f"There is no reminder {n}. {APP.on_screen(view)}")
    return row


def ask(reminder_id: int) -> None:
    """Mark the row showing the reminder `reminder_id`, when it is on the screen, as the
    one a question is about (the view's `asking`)."""
    screen = app_view.current.get()
    view = app_view.shown(APP)
    if screen is not None and isinstance(view, View):
        n = view.numbered(reminder_id)
        if n is not None:
            screen.ask(n)


def _act(action: str, n: int) -> dict | None:
    """The user's click on row `n` of the list held: "done" marks that reminder done,
    "undone" not done, at once (the click is the yes), and the list is listed again
    (`refresh`). The screen event's data, or None when the reminder is gone."""
    view = app_view.shown(APP)
    row = view.row(n) if view is not None else None
    if row is None:
        return None
    store.ensure_ready()
    with store.connect() as conn:
        changed = conn.execute(
            "UPDATE reminders SET done=? WHERE id=?",
            (1 if action == "done" else 0, row.reminder_id),
        ).rowcount
    if not changed:
        log.warning("reminder %s of a reminders view is no longer stored", n)
        return None
    refresh()
    return {"event": action, "n": n, "text": row.text}


def said(kind: tuple[str, str], text: str, **facts: str) -> ToolResult | None:
    """The result of a change to the reminder whose text is `text`, when a Reminders
    list is on the screen: its words of `kind` (`MARKED_DONE`, `CHANGED`, `DELETED`,
    `ADDED`) with `facts` filled in, the text as `app_view.plain` quotes it. None when
    no Reminders list is on the screen: the tool says it its own way."""
    if app_view.shown(APP) is None:
        return None
    result, answer = kind
    text = app_view.plain(text)
    return ToolResult(
        result.format(text=text, **facts),
        data={"answer": answer.format(text=text, **facts)},
    )


def _event_line(event: dict) -> str | None:
    """The model's line for the user's click on a row, the reminder's text as
    `app_view.plain` quotes it."""
    happened = event.get("event")
    if happened not in ("done", "undone"):
        return None
    text = app_view.plain(event["text"])
    state = "done" if happened == "done" else "not done"
    return (
        f'[On the screen: the user marked reminder {event["n"]} as {state}: "{text}".]'
    )


APP = app_view.App(
    name="reminders",
    title="Reminders",
    noun="reminder",
    nouns="reminders",
    list_tool=LIST_TOOL,
    tabs=TABS,
    tab_arguments=_tab_arguments,
    rows_head=ROWS_HEAD,
    rows_tail=ROWS_TAIL,
    window_head=WINDOW_HEAD,
    window_tail=WINDOW_TAIL,
    outside_text=False,  # the user's own text, as `list_reminders`' result is trusted
    always_shows=False,
    row_actions=("done", "undone"),
    act=_act,
    event_line=_event_line,
    more=_more,
    empty=EMPTY,
)


@dataclass(frozen=True)
class View(app_view.View):
    """The chat's view while it is Reminders'. `arguments` are the `list_reminders`
    arguments that made a list that is no tab's (None for a tab's list): it is listed
    again by them."""

    arguments: dict | None = None

    app = APP
    row_type = Row

    def numbered(self, reminder_id: int) -> int | None:
        """The number of the row showing the reminder `reminder_id`, or None."""
        return next(
            (row.n for row in self.rows if row.reminder_id == reminder_id), None
        )
