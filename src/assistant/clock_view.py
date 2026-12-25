"""Clock as an app the island holds (`assistant.app_view`): the user's reminders still
to come today, read by reference.

Only the user opens it: the page opens Clock itself, draws the time itself, and reads
its list through `PROVIDER`. It has no tabs, no search, no change by hand, and gives
its whole list at once. Its rows are today's reminders that are not done and have a
time later than now (`MOST` at most), the user's own text, trusted as
`list_reminders`' result is; they are reminders (kind ``reminder``), so a number on
Clock names a reminder the reminder tools change. The model reads only the reminders:
the time stands in front of each message.
"""

import sqlite3
from collections.abc import Sequence
from datetime import date as Day
from datetime import time

from assistant import app_view, clock, reminders_view
from assistant.app_view import BadRequest, Item, Listed, Ref, What
from assistant.tools import store, when

KIND = reminders_view.KIND
MOST = 20  # rows it shows at most: it never gives more
WHAT = "still to come today"
TABS: dict[str, str] = {}  # it has none

# The lines around the rows for the model (`agent.snapshot.render`). Provisional: to be
# sampled on the model.
ROWS_HEAD = (
    "Clock is open on the screen. It shows the time and the user's reminders still to "
    "come today ({count}):"
)
ROWS_TAIL = "The user can see this."
# What the model reads while Clock is open with no reminder still to come today. Not
# sampled.
EMPTY = (
    "Clock is open on the screen. It shows the time; no reminders are still to come "
    "today."
)
# What the model reads while Clock is open: its screen draws the time alone, no list
# (the page's Clock has no "today" section since 2026-12-13). Not sampled.
FACE = "Clock is open on the screen. It shows the time."


def _item(row: sqlite3.Row) -> Item:
    """A stored reminder as Clock shows it: its text and its time of day as the person
    reads it (its day too, when it is not today or has no time); its line for the model
    is `Pick up the parcel | 5:00 PM`."""
    if row["date"] == clock.today() and row["time"] is not None:
        at = when.clock_time(time.fromisoformat(row["time"]))
    else:
        at = when.in_words(Day.fromisoformat(row["date"]), row["time"])
    return Item(
        reminders_view.reminder_ref(row["id"]),
        {"text": row["text"], "when": at},
        f"{row['text']} | {at}",
        more=reminders_view.under(row),
    )


class Clock:
    """Clock's provider (`app_view.Provider`)."""

    app = "clock"
    title = "Clock"
    kinds = (KIND,)
    tabs = TABS
    labels = TABS
    search = False
    actions: tuple[str, ...] = ()
    opens = False

    def list(self, tab: str | None, q: str | None, cursor: str | None) -> Listed:
        """Its whole list: the reminders of today that are not done and have a time
        later than now (`MOST` at most), by time, then id."""
        if tab is not None:
            raise BadRequest("tab")
        if q is not None:
            raise BadRequest("query")
        if cursor is not None:
            raise BadRequest("cursor")
        now = clock.local_now()
        store.ensure_ready()
        with store.connect() as conn:
            found = conn.execute(
                "SELECT id,text,date,time,note FROM reminders WHERE done = 0 AND date = ? "
                "AND time IS NOT NULL AND time > ? ORDER BY time,id LIMIT ?",
                (now.date().isoformat(), f"{now:%H:%M}", MOST),
            ).fetchall()
        return Listed(tuple(_item(row) for row in found), None, WHAT)

    def get(
        self, ids: Sequence[str], what: What | None = None, *, fetch: bool = True
    ) -> dict[str, Item]:
        """The reminders still there, by id, as Clock shows them (`what` and `fetch`
        change nothing: they are read from this Mac)."""
        return {id: _item(row) for id, row in reminders_view.stored(ids).items()}

    def open(self, id: str) -> None:
        """Clock has no open item."""

    def whole(self, id: str) -> Item | None:
        """The reminder `id` with its whole note, as Reminders gives it."""
        return reminders_view.PROVIDER.whole(id)

    def act(
        self,
        id: str,
        action: str,
        text: str | None = None,
        fields: dict[str, str] | None = None,
        items: Sequence[str] | None = None,
    ) -> Sequence[Ref]:
        """Clock takes no change by hand."""
        raise BadRequest("action")


PROVIDER = Clock()


APP = app_view.App(
    name="clock",
    title=PROVIDER.title,
    noun="reminder",
    nouns="reminders",
    list_tool="",  # no tool makes its list: only the page opens it
    tabs=TABS,
    rows_head=ROWS_HEAD,
    rows_tail=ROWS_TAIL,
    outside_text=False,  # the user's own reminders
    empty=EMPTY,
    face=FACE,
)
