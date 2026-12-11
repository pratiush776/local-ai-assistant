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
since the user's last message (the reply's words and the rows of the lists put on the
screen), before a decision card and after it: asked to "show
Thursday's and add one for rent", the assistant lists Thursday's, asks about the rent,
and after the decision only confirms it, and the user has been shown both. `answer_lacks`
reads the closing answer alone: before the card "moving it from 4:00 PM to 5:00 PM" is
right, and a closing "set for 4:00 PM" is not.

`must_use` names tools that must have been called; it can not tell a close from a tab
switch (both are the `screen` tool), nor a list shown before the decision from one shown
after it. `screen` reads the screen the conversation left, from the chat's newest
snapshot: "closed", or `{"app"}` with a `"tab"` when one is named, put there by a tool
in the last turn (see `_screen_problem`). The harness sends no screen, so a case that
acts on a list first has a step that shows it.
"""

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import clock, mcp
from ..agent import engine, snapshot
from ..mcp import demo
from ..tools import store
from . import agent_eval

CASES = Path(__file__).with_name("walkthroughs.json")
THREAD = "walkthrough"


def load_cases() -> list[dict]:
    return json.loads(CASES.read_text())


def _columns(conn) -> list[str]:
    return [row[1] for row in conn.execute("PRAGMA table_info(reminders)")]


def _reminders(conn) -> list[dict]:
    names = _columns(conn)
    rows = conn.execute("SELECT * FROM reminders ORDER BY id").fetchall()
    return [dict(zip(names, row, strict=True)) for row in rows]


def _drafts(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT id,recipient,subject,body,reply_to,changed FROM drafts ORDER BY id"
    ).fetchall()
    return [dict(row) for row in rows]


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
        clock.pinned(case["today"]),
        store.temporary_database() as conn,
        TemporaryDirectory(prefix="walkthrough-") as scratch,
    ):
        where = {"settings": settings, "db_path": Path(scratch) / "assistant.db"}
        agent_eval.seed_reminders(conn, case.get("seed", []))
        agent_eval.seed_drafts(conn, case.get("seed_drafts", []))
        before = _reminders(conn)
        drafts_before = _drafts(conn)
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
            shown += "".join(_rows(e) for e in events if e.kind == "show")
            tools += [e.text for e in events if e.kind == "tool_call"]
        after = _reminders(conn)
        drafts_after = _drafts(conn)
        left = snapshot.last(THREAD, db_path=where["db_path"])
    return {
        "before": before,
        "after": after,
        "drafts_before": drafts_before,
        "drafts_after": drafts_after,
        "answer": answer,
        "shown": shown,
        "tools": tools,
        "problems": problems,
        "left_waiting": waiting is not None,
        "screen": _screen(left),
    }


def _screen(left: snapshot.Snapshot | None) -> dict | None:
    """The screen the conversation left, from the chat's newest snapshot: its app
    (None: closed), its tab, and whether a tool put it there in the last turn
    (``by_tool``) or it is only the screen the last message was read with; None when
    nothing was ever shown."""
    if left is None:
        return None
    return {
        "app": left.app,
        "tab": left.what.tab if left.what is not None else None,
        "by_tool": left.source == "tool",
    }


def _rows(event) -> str:
    """The rows a ``show`` event put on the person's screen, one line each: the words
    of their fields."""
    rows = (event.data or {}).get("rows") or []
    return "".join(
        "\n" + " | ".join(v for v in row.values() if isinstance(v, str)) for row in rows
    )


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


def _draft_is(expected: dict, row: dict) -> bool:
    """Whether `row` is the draft `expected` describes: a recipient and, where given,
    patterns for the subject and the text (case-insensitive, regular expressions)."""
    for field in ("recipient", "subject", "body"):
        pattern = expected.get(field)
        if (
            pattern is not None
            and re.search(pattern, str(row.get(field) or ""), re.IGNORECASE) is None
        ):
            return False
    return True


def _shown_draft(row: dict) -> str:
    return f"#{row['id']} to {row['recipient']} · {row['subject']}: {row['body']}"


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
    expected_drafts = case.get("drafts")
    if expected_drafts is not None:
        da = played["drafts_after"]
        listed = "; ".join(_shown_draft(row) for row in da) or "none"
        if expected_drafts == "unchanged":
            if da != played["drafts_before"]:
                found.append(f"the drafts changed: {listed}")
        else:
            left = list(da)
            for wanted in expected_drafts:
                match = next((row for row in left if _draft_is(wanted, row)), None)
                if match is None:
                    found.append(f"no draft like {json.dumps(wanted)} (left: {listed})")
                else:
                    left.remove(match)
            if left:
                found.append(
                    "a draft nobody asked for: "
                    + "; ".join(_shown_draft(row) for row in left)
                )
    for tool in case.get("must_use", []):
        if tool not in played["tools"]:
            found.append(f"{tool} was never called")
    wanted_screen = case.get("screen")
    if wanted_screen is not None:
        problem = _screen_problem(wanted_screen, played["screen"])
        if problem:
            found.append(problem)
    answer = played["answer"]
    for pattern in case.get("shows", []):
        if not re.search(pattern, played["shown"], re.IGNORECASE):
            found.append(f"the reply never shows {pattern!r}")
    for pattern in case.get("answer_lacks", []):
        if re.search(pattern, answer, re.IGNORECASE):
            found.append(f"the answer says {pattern!r}")
    return found


def _screen_problem(wanted: str | dict, left: dict | None) -> str | None:
    """What is wrong with the screen the conversation left (`left`, `_screen`) against
    the case's `wanted`: "closed", or ``{"app"}`` with a ``"tab"`` when one is named.
    Either must have been put there by a tool in the last turn: the screen a message
    is read with is the chat's last one, so without that a list shown in an earlier
    turn would pass for one shown after the decision."""
    if left is None or not left["by_tool"]:
        return "nothing was put on the screen after the last message"
    if wanted == "closed":
        return None if left["app"] is None else f"{left['app']} was left open"
    if left["app"] != wanted["app"]:
        return f"the screen shows {left['app'] or 'nothing'}, not {wanted['app']}"
    tab = wanted.get("tab")
    if tab is not None and left["tab"] != tab:
        return f"{wanted['app']} shows the {left['tab']} tab, not {tab}"
    return None


def run(samples: int = 1) -> dict:
    cases = load_cases()
    rows, right, total = [], 0, 0
    print(f"\nWalkthroughs from {CASES.name}  (samples={samples})\n")
    # Mail is read through the door from the Gmail double over the demo mailbox, one
    # for the whole run, on the persona's day.
    with mcp.connected([demo.gmail(today=clock.PERSONA_ANCHOR)]):
        for case in cases:
            outcomes = []
            for _ in range(samples):
                played = play(case)
                # the play's own problems are in the list `problems` returns
                outcomes.append({**played, "problems": problems(case, played)})
            good = sum(not o["problems"] for o in outcomes)
            right += good
            total += samples
            rows.append(
                {"id": case["id"], "right": good, "of": samples, "runs": outcomes}
            )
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
