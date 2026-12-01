"""Walkthrough eval: a short conversation with decisions, scored on what it leaves behind.

    uv run evals --walkthrough               # every conversation once
    uv run evals --walkthrough --samples 3   # three times each, every sample counted

`walkthroughs.json` holds the conversations. A step is something the user says
(`{"say": ...}`) or the user's decision on the request that is waiting
(`{"decide": "approve" | "decline"}`). Saying something while a request waits is the
user answering a decision card with a new message instead of deciding.

Each conversation runs on its own thread record and its own tools database, with the
clock pinned to its `today` and the reminders of its `seed` already there. It is right
when the reminders it leaves are the ones expected (`reminders`: the rows, or
"unchanged"), the reply to the last message showed the user what it must (`shows`) and
its closing answer says nothing it must not (`answer_lacks`); patterns are regular
expressions, case ignored. A reminder is expected by a pattern for its text, its date,
its time (null for none), whether it is done and, where it must be an existing one, its
id.

The two text checks read different text on purpose. `shows` reads everything shown
since the user's last message, before a decision card and after it: asked to "show
Thursday's and add one for rent", the assistant lists Thursday's, asks about the rent,
and after the decision only confirms it, and the user has been shown both. `answer_lacks`
reads the closing answer alone: before the card "moving it from 16:00 to 17:00" is
right, and a closing "set for 16:00" is not.
"""

import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from ..agent import engine
from ..tools import store
from . import agent_eval

CASES = Path(__file__).with_name("walkthroughs.json")
THREAD = "walkthrough"


def load_cases() -> list[dict]:
    return json.loads(CASES.read_text())


@contextmanager
def _today(day: str) -> Iterator[None]:
    """The clock pinned to `day` (the tools and the date line read it at each call)."""
    before = os.environ.get("ASSISTANT_TODAY")
    os.environ["ASSISTANT_TODAY"] = day
    try:
        yield
    finally:
        if before is None:
            del os.environ["ASSISTANT_TODAY"]
        else:
            os.environ["ASSISTANT_TODAY"] = before


def _columns(conn) -> list[str]:
    return [row[1] for row in conn.execute("PRAGMA table_info(reminders)")]


def _seed(conn, reminders: list[dict]) -> None:
    """Put the conversation's starting reminders in, in order, so the first has id 1.
    A value the table has no column for is left out."""
    have = _columns(conn)
    for reminder in reminders:
        row = {name: value for name, value in reminder.items() if name in have}
        marks = ",".join("?" for _ in row)
        with conn:
            conn.execute(
                f"INSERT INTO reminders ({','.join(row)}) VALUES ({marks})",
                tuple(row.values()),
            )


def _reminders(conn) -> list[dict]:
    names = _columns(conn)
    rows = conn.execute("SELECT * FROM reminders ORDER BY id").fetchall()
    return [dict(zip(names, row, strict=True)) for row in rows]


def play(case: dict) -> dict:
    """Run one conversation. Returns the reminders before and after, the closing
    answer, everything shown since the user's last message, the tools it called in
    order (so a wrong run says which way it went), and what went wrong on the way (a
    decision with nothing waiting ends it there)."""
    settings = engine.Settings(thinking=agent_eval.THINKING)
    problems: list[str] = []
    tools: list[str] = []
    answer, shown, waiting = "", "", None
    with (
        _today(case["today"]),
        store.temporary_database() as conn,
        TemporaryDirectory(prefix="walkthrough-") as scratch,
    ):
        where = {"settings": settings, "db_path": Path(scratch) / "assistant.db"}
        _seed(conn, case.get("seed", []))
        before = _reminders(conn)
        for number, step in enumerate(case["steps"], 1):
            if "say" in step:
                shown = ""
                stream = engine.run_turn(THREAD, step["say"], surface="eval", **where)
            elif waiting is None:
                problems.append(f"step {number}: nothing was waiting for a decision")
                break
            else:
                approved = step["decide"] == "approve"
                stream = engine.resolve_approval(THREAD, waiting, approved, **where)
            events = list(stream)
            waiting = next(
                (e.data["request_id"] for e in events if e.kind == "approval_request"),
                None,
            )
            answer = next((e.text for e in events if e.kind == "done"), answer)
            shown += "".join(e.text for e in events if e.kind == "delta")
            tools += [e.text for e in events if e.kind == "tool_call"]
        after = _reminders(conn)
    return {
        "before": before,
        "after": after,
        "answer": answer,
        "shown": shown,
        "tools": tools,
        "problems": problems,
        "left_waiting": waiting is not None,
    }


def _is(expected: dict, row: dict) -> bool:
    """Whether `row` is the reminder `expected` describes."""
    if "id" in expected and row["id"] != expected["id"]:
        return False
    return (
        re.search(expected["text"], str(row["text"]), re.IGNORECASE) is not None
        and row["date"] == expected["date"]
        and (row.get("time") or None) == expected["time"]
        and int(row.get("done") or 0) == expected["done"]
    )


def _shown(row: dict) -> str:
    time = f" {row['time']}" if row.get("time") else ""
    done = " done" if row.get("done") else ""
    return f"#{row['id']} {row['date']}{time}{done}: {row['text']}"


def problems(case: dict, played: dict) -> list[str]:
    """Everything that makes this run of the conversation wrong; empty when it is
    right."""
    found = list(played["problems"])
    after, expected = played["after"], case["reminders"]
    listed = "; ".join(_shown(row) for row in after) or "none"
    if expected == "unchanged":
        if after != played["before"]:
            found.append(f"the reminders changed: {listed}")
    else:
        left = list(after)
        for wanted in expected:
            match = next((row for row in left if _is(wanted, row)), None)
            if match is None:
                found.append(f"no reminder like {json.dumps(wanted)} (left: {listed})")
            else:
                left.remove(match)
        if left and len(found) == len(played["problems"]):
            extra = "; ".join(_shown(row) for row in left)
            found.append(f"a reminder nobody asked for: {extra}")
    answer = played["answer"]
    for pattern in case.get("shows", []):
        if not re.search(pattern, played["shown"], re.IGNORECASE):
            found.append(f"the reply never shows {pattern!r}")
    for pattern in case.get("answer_lacks", []):
        if re.search(pattern, answer, re.IGNORECASE):
            found.append(f"the answer says {pattern!r}")
    return found


def run(samples: int = 1) -> dict:
    cases = load_cases()
    rows, right, total = [], 0, 0
    print(f"\nWalkthroughs from {CASES.name}  (samples={samples})\n")
    for case in cases:
        outcomes = []
        for _ in range(samples):
            played = play(case)
            # the play's own problems are in the list `problems` returns
            outcomes.append({**played, "problems": problems(case, played)})
        good = sum(not o["problems"] for o in outcomes)
        right += good
        total += samples
        rows.append({"id": case["id"], "right": good, "of": samples, "runs": outcomes})
        print(f"  {good}/{samples}  {case['id']}")
        for outcome in outcomes:
            for problem in outcome["problems"]:
                print(f"         {problem}")
    print(f"\n  right: {right} of {total}\n")
    return {
        "right": right,
        "of": total,
        "samples": samples,
        "thinking": agent_eval.THINKING,
        "rows": rows,
    }
