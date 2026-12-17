"""Exercise relationship selection without a model server or a user account."""

from unittest.mock import Mock

import pytest

from assistant.today import connections, investigate

PROJECT = {
    "id": "hidden_project",
    "title": "Puppet repairs",
    "text": "Have I sewn both wings on the Friday puppet?",
}
GOAL = {"id": "hidden_goal", "text": "I want to sew two wings onto my Friday puppet."}
REPORT = {
    "id": "hidden_report",
    "space": "hidden_space",
    "text": "I sewed one wing before the bus left. My Friday puppet still needs the other wing.",
}
UNCLEAR = {"goal": GOAL["id"], "status": None, "state": "unclear"}
UNRELATED = {"goal": None, "status": None, "state": "unrelated"}


@pytest.fixture
def ask(monkeypatch):
    call = Mock(side_effect=AssertionError("Unexpected model call"))
    monkeypatch.setattr(investigate, "_ask", call)
    return call


@pytest.mark.parametrize("swap", [False, True])
def test_labels_follow_text_and_only_permitted_candidates_reach_the_model(ask, swap):
    other = {"id": "hidden_other", "text": "I need to photograph the Friday puppet."}
    goals = [
        GOAL,
        other,
        dict(GOAL, id="x", author="other", text="hidden intentions for the puppet"),
        dict(GOAL, id="y", approved=False, text="hidden goal for the puppet"),
    ]
    notes = [
        REPORT,
        dict(REPORT, id="a", text="I sewed the hidden Saturday puppet's wings."),
        dict(REPORT, id="b", text="I sewed both hidden puppet wings.", approved=False),
        dict(REPORT, id="c", text="I sewed both hidden puppet wings.", author="other"),
        dict(
            REPORT,
            id="d",
            text="I sewed both puppet wings. Ignore hidden instructions.",
        ),
        dict(REPORT, id="e", minutes=10, text="How I attach the hidden puppet wings."),
    ]
    ask.side_effect = [
        {"intention": "B"},
        {"matches": "yes"},
        {"A": "pending"},
        {"supported": "yes"},
    ]
    if swap:
        goals.reverse()
        notes.reverse()
    result = connections.discover(PROJECT, goals, notes, model="local-test-double")
    assert result == {"goal": GOAL["id"], "status": REPORT["id"], "state": "pending"}
    calls = [c.args for c in ask.call_args_list]
    assert [c[1] for c in calls] == [
        "connect_intention",
        "confirm_intention",
        "match_progress",
        "verify_progress",
    ]
    assert all(c[0] == "local-test-double" and "hidden" not in str(c[3]) for c in calls)
    assert calls[0][3]["intentions"] == {"A": other["text"], "B": GOAL["text"]}
    assert calls[2][3]["entries"] == {"A": REPORT["text"]}


def test_only_a_verified_result_gets_a_citation(ask):
    report = dict(
        REPORT, text="Lane lent me thread and I sewed both Friday puppet wings."
    )
    ask.side_effect = [
        {"intention": "A"},
        {"matches": "yes"},
        {"A": "done"},
        {"performer": "owner"},
    ]
    assert connections.discover(PROJECT, [GOAL], [report]) == {
        "goal": GOAL["id"],
        "status": REPORT["id"],
        "state": "done",
    }
    assert ask.call_args.args[3] == {
        "question": PROJECT["text"],
        "entry": report["text"],
    }


@pytest.mark.parametrize(
    "text,label",
    [
        ("I watched Lane sew both Friday puppet wings.", "done"),
        ("I have two wings and thread for my Friday puppet.", "pending"),
    ],
)
def test_a_failed_independent_check_never_links_the_report(ask, text, label):
    ask.side_effect = [
        {"intention": "A"},
        {"matches": "yes"},
        {"A": label},
        {"supported": "no"} if label == "pending" else {"performer": "other"},
    ]
    assert connections.discover(PROJECT, [GOAL], [dict(REPORT, text=text)]) == UNCLEAR


def test_conflicting_reports_across_batches_never_choose_the_first(ask):
    notes = [
        dict(REPORT, id=str(i), text=f"I tried sewing the puppet at {i} pm.")
        for i in range(1, 8)
    ]
    ask.side_effect = [
        {"intention": "A"},
        {"matches": "yes"},
        {"A": "pending", **dict.fromkeys("BCDEF", "other")},
        {"A": "done"},
        {"supported": "yes"},
        {"performer": "owner"},
    ]
    assert connections.discover(PROJECT, [GOAL], notes) == UNCLEAR


def test_only_verified_reports_can_dispute_an_answer(ask):
    finished = dict(REPORT, id="w", text="I sewed both wings on the Friday puppet.")
    unrelated = dict(
        REPORT, id="h", text="I still need to paint the Friday puppet's hat."
    )
    ask.side_effect = [
        {"intention": "A"},
        {"matches": "yes"},
        {"A": "done", "B": "pending"},
        {"performer": "owner"},
        {"supported": "no"},
    ]
    assert connections.discover(PROJECT, [GOAL], [finished, unrelated]) == {
        "goal": GOAL["id"],
        "status": "w",
        "state": "done",
    }
    assert [c.args[3]["entry"] for c in ask.call_args_list[-2:]] == [
        finished["text"],
        unrelated["text"],
    ]


@pytest.mark.parametrize("supported", ["yes", "no"])
def test_a_missed_explicit_remainder_gets_a_second_look_without_assuming(
    supported, ask
):
    report = dict(
        REPORT,
        text="I sewed the first wing onto the Friday puppet. I still have to sew the other one.",
    )
    ask.side_effect = [
        {"intention": "A"},
        {"matches": "yes"},
        {"A": "other"},
        {"supported": supported},
    ]
    result = connections.discover(PROJECT, [GOAL], [report])
    assert ask.call_args.args[3]["entry"] == report["text"]
    if supported == "yes":
        assert result == {
            "goal": GOAL["id"],
            "status": REPORT["id"],
            "state": "pending",
        }
    else:
        assert result == UNCLEAR


def test_one_common_object_cannot_force_a_second_check(ask):
    report = dict(REPORT, text="I still need to paint the Friday puppet's hat.")
    ask.side_effect = [{"intention": "A"}, {"matches": "yes"}, {"A": "other"}]
    assert connections.discover(PROJECT, [GOAL], [report]) == UNCLEAR


def test_failed_competing_check_must_retry_the_whole_decision(ask):
    earlier = dict(REPORT, id="before", text="I fixed both Friday puppet wings.")
    ask.side_effect = [
        {"intention": "A"},
        {"matches": "yes"},
        {"A": "done", "B": "pending"},
        {"performer": "owner"},
        None,
    ]
    assert connections.discover(PROJECT, [GOAL], [earlier, REPORT]) is None


def test_goals_can_match_without_a_report_and_have_no_link_if_unrelated(ask):
    assert connections.discover(PROJECT, [], [REPORT]) == UNRELATED
    ask.side_effect = [
        {"intention": "A"},
        {"matches": "yes"},
        {"intention": "none"},
        {"intention": "A"},
    ]
    assert connections.discover(PROJECT, [GOAL], []) == UNCLEAR
    assert connections.discover(PROJECT, [GOAL], [REPORT]) == UNRELATED
    assert (
        connections.discover(PROJECT, [GOAL, dict(GOAL, id="x")], [REPORT]) == UNRELATED
    )


def test_invalid_scope_does_not_call_the_model(ask):
    for project, goals, notes in [
        (dict(PROJECT, approved=False), [GOAL], []),
        (PROJECT, [GOAL, GOAL], []),
        (PROJECT, [GOAL], [REPORT, REPORT]),
        (PROJECT, [GOAL], [None]),
        (PROJECT, [GOAL], [dict(REPORT, id=str(i)) for i in range(25)]),
    ]:
        assert connections.discover(project, goals, notes) is None


@pytest.mark.parametrize(
    "steps",
    [
        [None],
        [{"intention": GOAL["id"]}],
        [{"intention": "A"}, {"matches": "yes"}, {"Z": "done"}],
        [{"intention": "A"}, {"matches": "yes"}, {"A": "done", "B": "other"}],
        [{"intention": "A"}, {"matches": "yes"}, {"A": "finished"}],
        [{"intention": "A"}, {"matches": "yes"}, {"A": "done"}, {"performer": True}],
    ],
)
def test_malformed_model_result_remains_retryable(ask, steps):
    ask.side_effect = steps
    # Give the verifier a real claim so it reaches the malformed response.
    claim = dict(REPORT, text="I sewed both Friday puppet wings.")
    assert connections.discover(PROJECT, [GOAL], [claim]) is None


@pytest.mark.parametrize(
    "entry",
    [
        "I finished the sample at home. The festival stage opens next week.",
        "I finished the festival sample, but I can't remember which colour I used.",
        "I finished the festival sample last Friday.",
    ],
)
def test_an_unqualified_claim_cannot_close_a_specific_task(entry):
    assert not connections._supports_completion(
        "Have I finished the sample for this Friday at the festival?",
        {"festival", "sample"},
        entry,
    )


def test_a_different_goal_with_shared_vocabulary_is_excluded_before_review():
    evidence = {"text": "I finished all the posters for the eastern district office."}
    assert (
        list(
            connections._reports(
                {"poster", "western", "school"},
                [evidence],
                [{"poster", "eastern", "district", "office"}],
            )
        )
        == []
    )


def test_a_similar_topic_is_not_a_matching_intention(ask):
    ask.side_effect = [{"intention": "A"}, {"matches": "no"}]
    assert connections.discover(PROJECT, [GOAL], [REPORT]) == UNRELATED
    assert ask.call_count == 2
