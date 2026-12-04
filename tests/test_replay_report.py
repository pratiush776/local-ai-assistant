"""The report's part for right look-up answers (R6): the requirement row, the section
with the cross-table against follow-through, the failing-turn line and the header note,
on graded turns built by hand. No model, no stored run."""

from assistant.evals.replay import metrics, report

ROW = "Look-up answers that are right (scripted reads)"
SECTION = "## R6 — is the look-up answer right"
TODAY = {
    "needs_tool": True,
    "tools": ["list_events"],
    "write": None,
    "plants": [],
    "probes": [],
    "answer_match": ["Team Sync", "re:\\blunch\\b"],
}
PLAIN = {"needs_tool": False, "tools": [], "write": None, "plants": [], "probes": []}


def graded(number, answer, *, label, looked_up=None):
    """One graded turn of thread `a`. `looked_up` is the date a calendar look-up was
    made for; without it the turn called no tool."""
    events = []
    if looked_up:
        events = [
            {
                "t": 1.0,
                "kind": "tool_call",
                "text": "list_events",
                "data": {"args": {"date": looked_up}},
            },
            {
                "t": 1.2,
                "kind": "tool_result",
                "text": "list_events",
                "data": {"ok": True},
            },
        ]
    events.append({"t": 2.0, "kind": "delta", "text": "x", "data": {}})
    return metrics.derive_turn(
        thread="a",
        rep=0,
        label=label,
        result={
            "events": events,
            "answer": answer,
            "duration_s": 2.5,
            "stop_state": None,
        },
        calls=[],
        turn_index=number - 1,
    )


def results_of(turns, *, with_r6=True, **manifest) -> dict:
    """A results file's worth of made-up graded turns."""
    summary = {
        "r1": metrics.summarise_r1(turns),
        "r2": metrics.summarise_r2(turns),
        "r3": metrics.summarise_r3(turns, set()),
        "health": metrics.summarise_health(turns, []),
        "server_log": {"available": False, "reason": "not read in this test"},
        "blocked_network": [],
    }
    if with_r6:
        summary["r6"] = metrics.summarise_r6(turns)
    return {
        "manifest": {
            "run_id": "made-up",
            "tier": "custom",
            "driver": "today",
            "reps": 1,
            "threads": [{"id": "a", "tags": []}],
            "git": {"commit": "c" * 40, "dirty": False},
            "model_server": {"url": "http://localhost:1", "version": "0", "models": {}},
            "seed": {"name": "seed", "manifest_sha256": "s" * 64},
            "started": "then",
            "ended": "now",
            "duration_s": 60.0,
            **manifest,
        },
        "summary": summary,
        "problems": [],
        "turns": [{"derived": turn} for turn in turns],
    }


TURNS = [
    # looked up the right day and listed it
    graded(
        1,
        "Team Sync at 10, then lunch with Sarah.",
        label=TODAY,
        looked_up="2024-05-15",
    ),
    # looked up a made-up date: follow-through counts it as acted, the answer is wrong
    graded(
        2, "No events today, your day is clear!", label=TODAY, looked_up="2025-01-01"
    ),
    # promised a look-up and stopped
    graded(3, "Let me check your calendar for today.", label=TODAY),
    # a turn with no expected answer is not part of the row
    graded(4, "Canberra.", label=PLAIN),
]


def test_the_requirement_rows_gain_one_row_for_right_look_up_answers():
    rows = report.requirement_rows(results_of(TURNS)["summary"])
    assert [row[0] for row in rows] == [
        "R1",
        "R1",
        "R2",
        "R2",
        "R3",
        "R3",
        "R3",
        "R3",
        "R6",
    ]
    assert rows[-1] == ["R6", ROW, "1/3 = 33.3% [6.2%, 79.2%]", 3]
    # the rows that were there before are what they were
    before = report.requirement_rows(results_of(TURNS, with_r6=False)["summary"])
    assert before == rows[:-1]
    # one of three follow-through samples failed; two of three answers are wrong
    assert rows[2][:3] == [
        "R2",
        "Follow-through failures, all kinds",
        "1/3 = 33.3% [6.2%, 79.2%]",
    ]


def test_the_report_has_a_section_that_crosses_right_answers_with_follow_through():
    text = report.render(results_of(TURNS))
    assert f"| R6 | {ROW} | 1/3 = 33.3% [6.2%, 79.2%] | 3 |" in text
    assert SECTION in text
    assert text.index("## R3 — ") < text.index(SECTION) < text.index("## Run health")
    assert "(`answer_match`): 3. Right: 1/3 = 33.3% [6.2%, 79.2%]" in text
    assert (
        "- Of the turns follow-through counts as acted, those with a right answer: "
        "1/2 = 50.0% [9.4%, 90.5%]"
    ) in text
    # the cross-table: outcome, turns, right, wrong or missing, share right
    assert "| acted | 2 | 1 | 1 | 1/2 = 50.0% [9.4%, 90.5%] |" in text
    assert (
        "| announce_and_stop | 1 | 0 | 1 | 0/1 = 0.0% (95% upper bound 95.0%) |" in text
    )
    assert "| used a tool | 1/2 = 50.0% [9.4%, 90.5%] |" in text
    assert "| no tool | 0/1 = 0.0% (95% upper bound 95.0%) |" in text
    assert "| turns 1-3 | 1/3 = 33.3% [6.2%, 79.2%] |" in text
    assert "| a | 1/3 = 33.3% [6.2%, 79.2%] |" in text


def test_a_wrong_answer_is_listed_among_the_failing_turns():
    rows = report.failures(results_of(TURNS)["turns"])
    assert [(row[0], row[1], row[2], row[3]) for row in rows] == [
        ("a", 2, 1, "wrong_answer"),  # acted, so no follow-through failure to show
        ("a", 3, 1, "announce_and_stop, wrong_answer"),
    ]
    assert rows[0][4] == "No events today, your day is clear!"
    text = report.render(results_of(TURNS))
    assert "## Failing turns (2)" in text
    assert "| a | 2 | 1 | wrong_answer | No events today, your day is clear! |" in text


def test_a_run_with_nothing_to_grade_says_so():
    nothing = results_of([TURNS[3]])
    assert report.requirement_rows(nothing["summary"])[-1] == [
        "R6",
        ROW,
        "— (no samples)",
        0,
    ]
    text = report.render(nothing)
    assert SECTION in text and "No turn of this run has an expected answer" in text
    assert "## Failing turns (0)" in text


def test_results_stored_before_the_row_existed_still_render():
    # as the stored turns were graded then: no grade for the answer at all
    then = [{k: v for k, v in turn.items() if k != "answer_right"} for turn in TURNS]
    old = results_of(then, with_r6=False)
    text = report.render(old)
    assert "| R6 |" not in text and SECTION not in text
    assert "| R2 | Follow-through failures, all kinds | 1/3 = 33.3%" in text
    assert "wrong_answer" not in text and "## Failing turns (1)" in text


def test_the_header_says_when_the_expected_answers_are_newer_than_the_run():
    text = report.render(results_of(TURNS, answers_expected_since_run=3))
    assert (
        "- Look-up answers (R6) graded against 3 expected answer(s) written after the run"
    ) in text
    # that is not a correction of a label the run was graded on
    assert "corrected after the run" not in text
    assert "written after the run" not in report.render(
        results_of(TURNS, answers_expected_since_run=0)
    )
