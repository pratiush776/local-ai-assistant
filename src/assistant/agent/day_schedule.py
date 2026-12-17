"""Place an ordered proposal in one local day, without reads or writes.

A task occupies one contiguous span. The supplied order is both chronological
and priority order. Reserve breaks, admit work in order at its minimum, then
give time back to flexible tasks in that same order. Unused time stays open.
"""

from dataclasses import replace
from itertools import pairwise

from .day_types import Block, Plan, Schedule, Task

type Gap = tuple[int, int]


def _interval(start: int, end: int) -> bool:
    return type(start) is int and type(end) is int and 0 <= start < end <= 1440


def _minimum(task: Task) -> int:
    return task.minutes if task.minimum is None else task.minimum


def _gaps(start: int, end: int, blocks: list[Block]) -> list[Gap]:
    """Blocks are sorted, disjoint and clipped to the requested window."""
    free = []
    for block in blocks:
        if start < block.start:
            free.append((start, block.start))
        start = block.end
    if start < end:
        free.append((start, end))
    return free


def _deadlines(free: list[Gap], end: int, lengths: list[int]) -> list[int] | None:
    """Latest each task can finish while leaving room for its successors.

    Packing a suffix backwards as late as possible leaves the longest prefix
    available. A length of zero reserves no room for that task.
    """
    deadlines = [end] * len(lengths)
    for i in reversed(range(len(lengths))):
        deadlines[i] = end
        if not lengths[i]:
            continue
        for left, right in reversed(free):
            latest = min(right, end) - lengths[i]
            if latest >= left:
                end = latest
                break
        else:
            return None
    return deadlines


def _slot(
    free: list[Gap], start: int, end: int, minimum: int, wanted: int
) -> Gap | None:
    """Longest single allowed span, preferring the earliest equal fit."""
    best = None
    for left, right in free:
        if left >= end:
            break
        at = max(left, start)
        length = min(right, end, at + wanted) - at
        if length >= minimum and (best is None or length > best[1] - best[0]):
            best = (at, at + length)
            if length == wanted:
                break
    return best


def schedule(plan: Plan) -> Schedule | str:
    """Account for every minute or ask about a conflict. Never infer progress."""
    if not _interval(plan.start, plan.end):
        return "What start and end times should I use within a single day?"
    fixed = []
    for item in plan.fixed:
        if not _interval(item.start, item.end):
            return "What are the start and end times of the fixed commitment?"
        left, right = max(plan.start, item.start), min(plan.end, item.end)
        if left < right:
            fixed.append(Block(left, right, item.label, "fixed"))
    fixed.sort(key=lambda b: b.start)
    for previous, current in pairwise(fixed):
        if current.start < previous.end:
            h, m = divmod(current.start, 60)
            return (
                f"Two fixed commitments overlap at {h:02d}:{m:02d}. "
                "Which one should I plan around?"
            )

    for task in plan.tasks:
        if task.kind not in ("work", "break"):
            return "Which parts of the plan are work and which are breaks?"
        if (
            type(task.minutes) is not int
            or type(_minimum(task)) is not int
            or not 0 < _minimum(task) <= task.minutes
        ):
            return "How many minutes should I allow for each activity?"

    free = _gaps(plan.start, plan.end, fixed)
    lengths = [_minimum(t) if t.kind == "break" else 0 for t in plan.tasks]
    deadlines = _deadlines(free, plan.end, lengths)
    if deadlines is None:
        if sum(t.kind == "break" for t in plan.tasks) == 1:
            return "There isn’t room for the requested break. What other window could work?"
        return "The breaks won’t all fit in this window. Which break can move?"

    # Commit only to the minimum. Taking an entire early gap now could
    # needlessly push a later task beyond a meeting or the end of the day.
    cursor = plan.start
    for i, task in enumerate(plan.tasks):
        minimum = _minimum(task)
        slot = _slot(free, cursor, deadlines[i], minimum, minimum)
        if slot is not None:
            lengths[i] = minimum
            cursor = slot[1]

    # The first pass proved these lengths feasible. Keep that guarantee
    # while expanding each block, including across fragmented free time.
    deadlines = _deadlines(free, plan.end, lengths)
    assert deadlines is not None
    cursor = plan.start
    blocks = fixed.copy()
    deferred = []
    for task, minimum, end in zip(plan.tasks, lengths, deadlines, strict=True):
        if not minimum:
            deferred.append(task)
            continue
        slot = _slot(free, cursor, end, minimum, task.minutes)
        assert slot is not None
        start, cursor = slot
        blocks.append(Block(start, cursor, task.label, task.kind))
        remaining = task.minutes - (cursor - start)
        if remaining:
            deferred.append(replace(task, minutes=remaining, minimum=None))

    blocks.sort(key=lambda b: b.start)
    for a, b in _gaps(plan.start, plan.end, blocks):
        blocks.append(Block(a, b, "Open", "slack"))
    blocks.sort(key=lambda b: b.start)
    return Schedule(tuple(blocks), tuple(deferred))
