"""Short voice answers from the same local lists the island shows."""

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, time

from assistant import calendar_view, reminders_view
from assistant.agent import snapshot
from assistant.tools import calendar, registry, reminders, when
from assistant.tools.tool import ToolResult

_QUESTION = re.compile(
    r"(?:please )?(?:(?P<calendar>what(?:'s| is) on my calendar|show me my calendar"
    r"|do i have (?:any )?calendar events)|what reminders do i have"
    r"|(?:what are|show me) my reminders|do i have (?:any )?reminders)"
    r" (?:for )?(?P<day>today|tomorrow)[.?!]*"
)
FAILED = "I couldn’t verify that list."


def _together(parts: list[str]) -> str:
    return ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else parts[0]


@dataclass(frozen=True)
class Check:
    name: str
    day: str
    date: str

    @property
    def request(self) -> dict:
        return {"name": self.name, "arguments": {"date": self.date}}

    def answer(self, shown: snapshot.Snapshot, result: ToolResult) -> str | None:
        """Use trusted, complete rows only. Leave complex lists to normal conversation."""
        events = self.name == "list_events"
        provider = calendar_view.PROVIDER if events else reminders_view.PROVIDER
        if shown.app != provider.app or shown.open or not shown.what:
            return None
        if not shown.rows:
            kind = "events" if events else "reminders"
            if result != f"No {kind} on {when.label(date.fromisoformat(self.date))}.":
                return None
            return (
                f"No calendar events start {self.day}."
                if events
                else f"No pending reminders are due {self.day}."
            )
        # Never shorten a list or read a note, an invitation or a stale title.
        if len(shown.rows) > 4:
            return None
        details = (result.data or {}).get("details")
        if not isinstance(details, str):
            return None
        lines = details.splitlines()
        try:
            items = provider.get(
                [ref.id for ref, _ in shown.rows], shown.what, fetch=False
            )
            due, late = [], []
            for ref, pos in shown.rows:
                item = items[ref.id]
                if (
                    item.ref != ref
                    or item.has_outside_text
                    or f"{pos}. {item.line}" not in lines
                ):
                    return None
                fields = item.fields
                title = fields["title" if events else "text"]
                if (
                    not re.fullmatch(r"[\w ’'.,:()&-]{1,80}", title)
                    or not title.strip()
                ):
                    return None
                label = f"“{title}”"
                if not events:
                    if fields["done"]:
                        return None
                    if (
                        fields["overdue"]
                        and self.day == "today"
                        and fields["date"] < self.date
                    ):
                        late.append(label)
                        continue
                if fields["date"] != self.date:
                    return None
                if events:
                    begin, end = map(
                        time.fromisoformat, (fields["start"], fields["end"])
                    )
                    if end <= begin or fields["when"] != when.clock_span(begin, end):
                        return None  # overnight or multiple days
                    due.append(f"{label} from {fields['when']}")
                elif fields["time"]:
                    due.append(
                        f"{label} at {when.clock_time(time.fromisoformat(fields['time']))}"
                    )
                else:
                    due.append(f"{label} with no set time")
        except (KeyError, TypeError, ValueError, sqlite3.Error):
            return None
        if events:
            return f"{self.day.title()}, you have {_together(due)}."
        line = f"No pending reminders are due {self.day}."
        if due:
            noun = "reminder is" if len(due) == 1 else "reminders are"
            line = f"{self.day.title()}’s {noun} {_together(due)}."
        if late:
            line += f" {_together(late)} {'is' if len(late) == 1 else 'are'} overdue."
        return line


def plan(text: str, scope: tuple[str, ...] | None) -> Check | None:
    words = " ".join(text.casefold().replace("’", "'").split())
    match = _QUESTION.fullmatch(words)
    if not match:
        return None
    tool = calendar.list_events if match["calendar"] else reminders.list_reminders
    if (scope is not None and tool.name not in scope) or registry.get(
        tool.name
    ) is not tool:
        return None
    day = match["day"]
    return Check(tool.name, day, when.spoken_day(day).isoformat())
