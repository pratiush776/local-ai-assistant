"""Local-minute arithmetic over invented constraints. No model, tools or clock."""

from dataclasses import replace
from datetime import date
from itertools import pairwise

import pytest

from assistant.agent.day_schedule import schedule
from assistant.agent.day_types import Block, Fixed, Plan, Schedule, Task

DAY = date(2031, 7, 9)


def test_restart_keeps_only_the_remaining_window_and_the_requested_break():
    plan = Plan(DAY, 820, 900, (Task("Sketch", 45), Task("Pause", 10, kind="break")))
    assert schedule(plan) == Schedule(
        (
            Block(820, 865, "Sketch", "work"),
            Block(865, 875, "Pause", "break"),
            Block(875, 900, "Open", "slack"),
        ),
        (),
    )


def test_partial_work_only_with_permission_and_a_minimum_that_fits():
    trip = (Fixed(1050, 1070, "Travel"), Fixed(1070, 1080, "Arrive early"))
    locked = Task("Exercise", 45)
    plan = Plan(DAY, 1025, 1080, (locked,), trip)
    result = schedule(plan)
    assert isinstance(result, Schedule)
    assert result.deferred == (locked,)
    assert result.blocks[0].kind == "slack"
    for minimum in (15, 25):
        flex = replace(locked, minimum=minimum)
        assert schedule(replace(plan, tasks=(flex,))) == Schedule(
            (
                Block(1025, 1050, "Exercise", "work"),
                Block(1050, 1070, "Travel", "fixed"),
                Block(1070, 1080, "Arrive early", "fixed"),
            ),
            (Task("Exercise", 20),),
        )
    too_long = replace(locked, minimum=26)
    assert schedule(replace(plan, tasks=(too_long,))).deferred == (too_long,)


def test_leave_room_for_the_next_task_instead_of_grabbing_the_longest_gap():
    # A greedy first choice of 45 minutes in the second gap loses the lab.
    plan = Plan(
        DAY,
        540,
        640,
        (Task("Read", 45, 20), Task("Lab", 50)),
        (Fixed(570, 590, "Call"),),
    )
    assert schedule(plan) == Schedule(
        (
            Block(540, 570, "Read", "work"),
            Block(570, 590, "Call", "fixed"),
            Block(590, 640, "Lab", "work"),
        ),
        (Task("Read", 15),),
    )


def test_expand_in_priority_order_and_account_for_every_minute():
    plan = Plan(DAY, 0, 55, (Task("Draw", 40, 10), Task("Edit", 30, 10)))
    assert schedule(plan) == Schedule(
        (
            Block(0, 40, "Draw", "work"),
            Block(40, 55, "Edit", "work"),
        ),
        (Task("Edit", 15),),
    )


def test_work_keeps_order_even_when_it_leaves_an_earlier_gap():
    plan = Plan(
        DAY, 0, 80, (Task("Learn", 30), Task("Apply", 15)), (Fixed(20, 35, "Call"),)
    )
    assert schedule(plan) == Schedule(
        (
            Block(0, 20, "Open", "slack"),
            Block(20, 35, "Call", "fixed"),
            Block(35, 65, "Learn", "work"),
            Block(65, 80, "Apply", "work"),
        ),
        (),
    )


def test_do_not_split_work_across_a_meeting_or_discard_a_break():
    plan = Plan(
        DAY,
        0,
        60,
        (Task("Workshop", 35), Task("Rest", 10, kind="break"), Task("Sketch", 25)),
        (Fixed(25, 30, "Call"),),
    )
    assert schedule(plan) == Schedule(
        (
            Block(0, 10, "Rest", "break"),
            Block(10, 25, "Open", "slack"),
            Block(25, 30, "Call", "fixed"),
            Block(30, 55, "Sketch", "work"),
            Block(55, 60, "Open", "slack"),
        ),
        (Task("Workshop", 35),),
    )


def test_requested_break_has_priority_over_overfilling_the_window():
    plan = Plan(DAY, 0, 50, (Task("Code", 45, 20), Task("Pause", 15, kind="break")))
    assert schedule(plan) == Schedule(
        (
            Block(0, 35, "Code", "work"),
            Block(35, 50, "Pause", "break"),
        ),
        (Task("Code", 10),),
    )


def test_carry_over_edges_adjacent_events_and_empty_windows():
    plan = Plan(
        DAY,
        60,
        150,
        (),
        (
            Fixed(120, 190, "Tea"),
            Fixed(0, 90, "Call"),
            Fixed(90, 120, "Class"),
            Fixed(150, 160, "Out"),
            Fixed(40, 60, "Earlier"),
        ),
    )
    assert schedule(plan) == Schedule(
        (
            Block(60, 90, "Call", "fixed"),
            Block(90, 120, "Class", "fixed"),
            Block(120, 150, "Tea", "fixed"),
        ),
        (),
    )
    assert schedule(replace(plan, fixed=())) == Schedule(
        (Block(60, 150, "Open", "slack"),), ()
    )
    assert schedule(replace(plan, tasks=(Task("Notes", 15),))).deferred == (
        Task("Notes", 15),
    )


def test_conflict_is_one_question_without_repeating_calendar_text():
    plan = Plan(
        DAY, 540, 660, (), (Fixed(560, 590, "External title"), Fixed(550, 565, "Other"))
    )
    assert (
        schedule(plan)
        == "Two fixed commitments overlap at 09:20. Which one should I plan around?"
    )


@pytest.mark.parametrize(
    "plan",
    [
        Plan(DAY, 0, 0, ()),
        Plan(DAY, 30, 10, ()),
        Plan(DAY, -1, 10, ()),
        Plan(DAY, 1300, 1441, ()),
        Plan(DAY, 1, 10, (), (Fixed(2, 2, "Call"),)),
        Plan(DAY, 0, 10, (Task("X", 0),)),
        Plan(DAY, 0, 10, (Task("X", 10, 11),)),
        Plan(DAY, 0, 10, (Task("X", 10, 0),)),
        Plan(DAY, 0, 10, (Task("X", True),)),
        Plan(DAY, 0, 10, (Task("X", 10, kind="unknown"),)),
        Plan(DAY, 0, 10, (Task("Pause", 11, kind="break"),)),
    ],
)
def test_bad_bounds_and_impossible_breaks_ask_one_question(plan):
    result = schedule(plan)
    assert isinstance(result, str)
    assert result.endswith("?") and result.count("?") == 1


def _possibilities(tasks, start, end, busy):
    """Brute-force reference. Visit every allowed length at every free start."""
    if not tasks:
        yield ()
        return
    head, *tail = tasks
    if head.kind != "break":
        for rest in _possibilities(tail, start, end, busy):
            yield ((0, 0), *rest)
    for n in range(head.minimum or head.minutes, head.minutes + 1):
        for at in range(start, end - n + 1):
            if busy.isdisjoint(range(at, at + n)):
                for rest in _possibilities(tail, at + n, end, busy):
                    yield ((n, at), *rest)


def _rank(choices):
    # First fit the high-priority tasks, then give them more time.
    return (
        tuple(n > 0 for n, _ in choices),
        tuple(n for n, _ in choices),
        tuple(-at for _, at in choices),
    )


def test_every_pattern_of_fixed_time_matches_exhaustive_ordered_placements():
    end = 7
    for mask in range(1 << end):
        busy = {i for i in range(end) if mask & (1 << i)}
        fixed = tuple(Fixed(i, i + 1, "Busy") for i in sorted(busy))
        tasks = (
            Task("A", 4, 1),
            Task("B", 1, kind="break"),
            Task("C", 3, 2),
            Task("D", 1),
        )
        expected = max(_possibilities(tasks, 0, end, busy), key=_rank, default=None)
        result = schedule(Plan(DAY, 0, end, tasks, fixed))
        if expected is None:
            assert isinstance(result, str)
            continue
        assert isinstance(result, Schedule)
        blocks = result.blocks
        assert blocks[0].start == 0 and blocks[-1].end == end
        assert all(a.end == b.start for a, b in pairwise(blocks))
        assert all(b.start < b.end for b in blocks)
        assert {b.start for b in blocks if b.kind == "fixed"} == busy
        actual = {
            b.label: (b.end - b.start, b.start)
            for b in blocks
            if b.kind in ("work", "break")
        }
        assert tuple(actual.get(t.label, (0, 0)) for t in tasks) == expected
        assert [(t.label, t.minutes) for t in result.deferred] == [
            (task.label, task.minutes - n)
            for task, (n, _) in zip(tasks, expected, strict=True)
            if n < task.minutes
        ]
