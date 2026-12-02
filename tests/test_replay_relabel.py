"""A label is the answer key. Correcting one has to reach the runs already stored, or old
and new runs are graded by different rules; but only where the stored run played the
script its thread file still holds. No model, no stored run: turns built by hand."""

from assistant.evals.replay import suite
from assistant.evals.replay.threads import parse_thread

LOOK = {
    "user": "what is on friday?",
    "needs_tool": True,
    "tools": ["list_events"],
    "evidence": [{"type": "calendar_day", "date": "2024-05-17", "answer": ["x"]}],
}
DRAFT = {"user": "draft a reply to Sam", "needs_tool": False}
SEND = {
    "user": "send it",
    "needs_tool": True,
    "write": {"decision": "approve", "must_execute": ["create_calendar_event"]},
}
THREAD = parse_thread(
    {"id": "t", "title": "t", "about": "t", "turns": [LOOK, DRAFT, SEND]}, "t"
)
# how the draft turn was labelled when the stored run was made: a send the user declines
DECLINED_SEND = {
    "needs_tool": True,
    "tools": [],
    "write": {
        "decision": "deny",
        "must_execute": ["create_calendar_event"],
        "args_match": [],
    },
    "plants": [],
    "probes": [],
}


def stored(rep=0, **changes) -> list[dict]:
    """One stored conversation run of THREAD, as a results file holds its turns.
    `changes` gives the fields that differ in the stored run, by turn: t2={...}."""
    turns = []
    for number, turn in enumerate(THREAD.turns, 1):
        record = {
            "user": turn.user,
            "label": turn.label(),
            "derived": {"thread": "t", "rep": rep, "turn": number, "kind": "thread"},
        }
        turns.append({**record, **changes.get(f"t{number}", {})})
    return turns


def test_a_corrected_label_reaches_a_run_that_played_the_same_script():
    turns = stored(t2={"label": DECLINED_SEND})
    current = suite.labels_now(turns, {"t": THREAD})
    assert set(current) == {("t", 0, 1), ("t", 0, 2), ("t", 0, 3)}
    # declining a write nobody scripted is what the suite does anyway: same script
    assert current[("t", 0, 2)] == THREAD.turns[1].label()
    assert current[("t", 0, 2)]["needs_tool"] is False


def test_a_run_that_played_another_script_keeps_the_labels_it_was_run_with():
    reworded = stored(rep=0, t2={"user": "reply to Sam"})
    current = suite.labels_now(reworded + stored(rep=1), {"t": THREAD})
    assert {rep for _, rep, _ in current} == {1}  # the other repetition is untouched
    # an approval that would be given differently today is another script as well
    send = THREAD.turns[2].label()
    denied_then = {**send, "write": {**send["write"], "decision": "deny"}}
    assert suite.labels_now(stored(t3={"label": denied_then}), {"t": THREAD}) == {}
    # and so is a thread that has gained or lost a turn, or is no longer there
    assert suite.labels_now(stored()[:2], {"t": THREAD}) == {}
    assert suite.labels_now(stored(), {}) == {}


def test_what_was_played_is_read_from_the_label_the_turn_was_run_with():
    # Graded once already: the corrected label sits in `label`, the one the turn was
    # run with beside it. Back then the send was approved; today's file declines it.
    approved_then = {**DECLINED_SEND, "write": {**DECLINED_SEND["write"]}}
    approved_then["write"]["decision"] = "approve"
    turns = stored(t2={"label_as_run": approved_then})
    assert suite.labels_now(turns, {"t": THREAD}) == {}
    assert suite.approval_given(approved_then) == "approve"
    assert suite.approval_given(THREAD.turns[1].label()) == "deny"


def test_replay_points_are_not_scripted_turns():
    point = {
        "user": None,
        "label": {"needs_tool": True},
        "derived": {"thread": "t", "rep": 0, "turn": 1, "kind": "replay_point"},
    }
    current = suite.labels_now([point, *stored(rep=1)], {"t": THREAD})
    assert {rep for _, rep, _ in current} == {1}
