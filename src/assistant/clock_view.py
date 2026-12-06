"""Clock as an app on the chat's screen (`assistant.app_view`): the time now, and the
user's reminders still to come today, held by code.

Only the user opens it (the web call's "start"): its list tool, `show_clock`, is one the
screen runs and the model is never offered (`tools.registry.SCREEN_ONLY`). It has no
tabs, no clicks on a row, and never loads more. Its rows are today's reminders that are not done and have
a time later than now (`MOST` at most, and how many there are when there are more:
`View.total`), the user's own text, trusted as `list_reminders`' result is. The
time it shows is the page's (`View.now`, set when the view is made); the model reads
only the reminders, and `current_time` stays where it reads the time.
"""

from dataclasses import dataclass
from datetime import datetime, time

from assistant import app_view, clock
from assistant.tools import store, when
from assistant.tools.tool import Failure, Tool, ToolResult

LIST_TOOL = "show_clock"
MOST = 20  # rows it shows at most: it never loads more
WHAT = "still to come today"

# The lines around the rows for the model (`context.builder`). Provisional: to be
# sampled on the model.
ROWS_HEAD = (
    "Clock is open on the screen. It shows the time and the user's reminders still to "
    "come today ({count}):"
)
ROWS_TAIL = "The user can see this."
# The lines around the rows on the person's screen when it holds more
# (`app_view.App.window_head`, `window_tail`). Provisional: to be sampled.
WINDOW_HEAD = (
    "Clock is open on the screen. The user is looking at a list of {loaded} "
    "reminders. Rows {first} to {last} are on their screen now:"
)
WINDOW_TAIL = (
    "The other rows are a scroll away: the user may name any of the {loaded} by its "
    "number."
)
# What the model reads while Clock is open with no reminder still to come today. Not
# sampled.
EMPTY = (
    "Clock is open on the screen. It shows the time; no reminders are still to come "
    "today."
)


@dataclass(frozen=True)
class Row:
    """One reminder still to come today: its number, its id (backend only), its text,
    and its time of day as the person reads it."""

    n: int
    reminder_id: int
    text: str
    when: str

    def line(self) -> str:
        """The row as the model reads it: `1. Pick up the parcel | 5:00 PM`."""
        return f"{self.n}. {self.text} | {self.when}"

    def page(self) -> dict:
        return {"n": self.n, "text": self.text, "when": self.when}


def _rows(now: datetime) -> tuple[tuple[Row, ...], int]:
    """The reminders of the day of `now` that are not done and have a time later than
    `now` (`MOST` at most), by time, then id, and how many there are."""
    with store.connect() as conn:
        found = conn.execute(
            "SELECT id,text,time FROM reminders WHERE done = 0 AND date = ? "
            "AND time IS NOT NULL AND time > ? ORDER BY time,id",
            (now.date().isoformat(), f"{now:%H:%M}"),
        ).fetchall()
    rows = tuple(
        Row(
            n=n,
            reminder_id=r["id"],
            text=r["text"],
            when=when.clock_time(time.fromisoformat(r["time"])),
        )
        for n, r in enumerate(found[:MOST], start=1)
    )
    return rows, len(found)


def _show_clock() -> ToolResult:
    """Show Clock as the chat's view (`app_view.current`): the time now and the
    reminders still to come today, the version after the chat's latest. Only the
    screen runs it; with no chat's view held it is a `Failure`."""
    screen = app_view.current.get()
    if screen is None:
        raise Failure("Clock opens only on the screen.")
    now = clock.local_now()
    rows, total = _rows(now)
    view = View(
        version=screen.version + 1,
        title="Clock",
        what=WHAT,
        as_of=clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
        rows=rows,
        total=total,
        request_id=screen.request_id,
        now=when.in_words(now.date(), f"{now:%H:%M}"),
    )
    screen.show(view)
    return ToolResult(APP.shown(len(rows), WHAT, total))


# The screen's, never the model's: `tools.registry.SCREEN_ONLY` holds it.
show_clock = Tool(
    name=LIST_TOOL,
    description="Show the time and the user's reminders still to come today.",
    parameters={"type": "object", "properties": {}, "required": []},
    run=_show_clock,
    asks=False,
)


def _act(action: str, n: int) -> None:
    """Clock has no click on a row (`App.row_actions` is empty)."""


def _event_line(event: dict) -> None:
    """No click on a row of Clock, so no line for one."""


APP = app_view.App(
    name="clock",
    title="Clock",
    noun="reminder",
    nouns="reminders",
    list_tool=LIST_TOOL,
    tabs={},
    tab_arguments=lambda tab: {},
    rows_head=ROWS_HEAD,
    rows_tail=ROWS_TAIL,
    window_head=WINDOW_HEAD,
    window_tail=WINDOW_TAIL,
    outside_text=False,  # the user's own reminders
    always_shows=True,  # every result of `show_clock` is Clock on the screen
    row_actions=(),
    act=_act,
    event_line=_event_line,
    empty=EMPTY,
)


@dataclass(frozen=True)
class View(app_view.View):
    """The chat's view while it is Clock's. `now` is the time and date when the view
    was made, as the person reads them ("Friday, December 4 at 2:30 PM"): the page's
    alone, never the model's (it would be stale by the next turn)."""

    now: str | None = None

    app = APP
    row_type = Row

    def page(self) -> dict:
        return {**super().page(), "now": self.now}
