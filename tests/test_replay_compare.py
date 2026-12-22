"""Comparing stored runs: the conversation run is the unit of evidence, and repeats of
one side show the noise. Everything here runs on made-up graded turns; reading and
regrading a real stored run is covered at the end of test_replay_hermetic.py."""

import pytest

from assistant.evals.replay import compare
from assistant.evals.replay.compare import CompareError, Conversation

FAILURES = "Follow-through failures, all kinds"
MEDIAN = "First response signal, warm: median"
SILENT_DROP = "Turns with a silent drop (long thread)"
RECALL = "Early facts recalled on probes (long thread)"
RIGHT_ANSWERS = "Look-up answers that are right (scripted reads)"


@pytest.fixture(autouse=True)
def _fewer_draws(monkeypatch):
    """The real counts make a steadier p than a test needs."""
    monkeypatch.setattr(compare, "SHUFFLES", 1500)
    monkeypatch.setattr(compare, "REDRAWS", 300)


def turn(
    number, *, failed=None, first=None, warm=True, drop=False, probes=(), right=None
):
    """One graded turn. `failed` None = the turn needs no tool, so it is not sampled;
    `right` None = its label names no expected answer, so the answer is not graded."""
    r2_class = None if failed is None else "invented" if failed else "acted"
    return {
        "turn": number,
        "kind": "thread",
        "warm": warm,
        "t_first_signal": first,
        "r2_class": r2_class,
        "silent_drop": ["prompt_at_window"] if drop else [],
        "cut_off": [],
        "overflow_refused": False,
        "probes": [{"recalled": recalled} for recalled in probes],
        "answer_right": right,
    }


def conversation(thread, run, rep, failures, *, turns=10, first=5.0, long=False):
    """A conversation run of `turns` tool-needing turns; the first `failures` fail. Each
    turn responds a little later than the one before, and the first turn is cold."""
    graded = tuple(
        turn(n + 1, failed=n < failures, first=first + 0.01 * n, warm=n > 0)
        for n in range(turns)
    )
    return Conversation(thread, run, rep, graded, long)


def side(run, failures_by_thread, **more):
    """Two repetitions of each thread, each with the given number of failing turns."""
    return [
        conversation(thread, run, rep, failures, **more)
        for thread, failures in failures_by_thread.items()
        for rep in (0, 1)
    ]


def row(rows, name):
    return next(r for r in rows if r["name"] == name)


THREADS = ("email", "files", "planning", "trip", "facts", "repo")


def test_a_repeat_of_the_same_thing_shows_no_difference():
    before = side("run-a", dict.fromkeys(THREADS, 2))
    after = side("run-b", dict.fromkeys(THREADS, 2))
    failures = row(compare.compare(before, after), FAILURES)
    assert failures["before"] == {"value": 0.2, "n": 120, "k": 24}
    assert failures["difference"] == 0 and failures["p"] == 1.0
    assert failures["interval"] == [0, 0]


def test_a_change_seen_in_every_conversation_is_shown():
    before = side("run-a", dict.fromkeys(THREADS, 5))
    after = side("run-b", dict.fromkeys(THREADS, 0))
    failures = row(compare.compare(before, after), FAILURES)
    assert failures["difference"] == -0.5
    assert failures["p"] < 0.01  # almost no relabelling splits them this cleanly
    assert failures["interval"] == [-0.5, -0.5]
    assert failures["conversation_runs"] == [12, 12]


def test_one_bad_conversation_is_not_proof_however_many_turns_it_has():
    """10 failing turns of 120 against none looks decisive when turns are counted as
    independent tries. They all sit in ONE conversation run, and a single conversation
    going wrong lands on one side or the other by chance."""
    before = side("run-a", dict.fromkeys(THREADS, 0))
    after = side("run-b", dict.fromkeys(THREADS, 0))
    after[0] = conversation("email", "run-b", 0, 10)
    failures = row(compare.compare(before, after), FAILURES)
    assert failures["after"]["k"] == 10 and failures["before"]["k"] == 0
    assert (
        failures["p"] == 1.0
    )  # every relabelling is as lopsided, one way or the other
    low, high = failures["interval"]
    assert low == 0 and high > 0  # the interval reaches "no change"


def test_each_stored_run_is_listed_so_repeats_show_the_noise():
    before = side("run-a1", dict.fromkeys(THREADS, 1)) + side(
        "run-a2", dict.fromkeys(THREADS, 3)
    )
    after = side("run-b", dict.fromkeys(THREADS, 2))
    failures = row(compare.compare(before, after), FAILURES)
    each_before, each_after = failures["each_run"]
    assert [(r["run"], r["summary"]["k"], r["summary"]["n"]) for r in each_before] == [
        ("run-a1", 12, 120),
        ("run-a2", 36, 120),
    ]
    assert [r["run"] for r in each_after] == ["run-b"]
    assert failures["before"]["k"] == 48 and failures["conversation_runs"] == [24, 12]


def test_response_time_is_compared_on_warm_turns():
    before = side("run-a", dict.fromkeys(THREADS, 0), first=6.0)
    after = side("run-b", dict.fromkeys(THREADS, 0), first=4.5)
    median = row(compare.compare(before, after), MEDIAN)
    # the first turn of each conversation is cold and left out: 9 of 10 turns count
    assert median["before"]["n"] == 108
    assert median["before"]["value"] == pytest.approx(6.05)
    assert median["difference"] == pytest.approx(-1.5) and median["p"] < 0.01


def test_the_long_thread_rows_rest_on_few_conversation_runs_and_say_so():
    def long_run(run, rep, drops):
        graded = tuple(
            turn(n + 1, failed=False, first=5.0, drop=n < drops, probes=(n < 8,))
            for n in range(10)
        )
        return Conversation("mixed-40", run, rep, graded, True)

    before = side("run-a", {"email": 0}) + [long_run("run-a", r, 3) for r in (0, 1)]
    after = side("run-b", {"email": 0}) + [long_run("run-b", r, 0) for r in (0, 1)]
    rows = compare.compare(before, after)
    drops = row(rows, SILENT_DROP)
    assert drops["before"]["k"] == 6 and drops["before"]["n"] == 20  # long thread only
    assert drops["after"]["k"] == 0 and drops["difference"] == pytest.approx(-0.3)
    assert drops["conversation_runs"] == [2, 2]
    # two against two can be relabelled six ways: p cannot go below one in three
    assert 0.25 < drops["p"] < 0.42
    assert row(rows, RECALL)["before"] == {"value": 0.8, "n": 20, "k": 16}


def looked_up(thread, run, rep, right, *, wrong=0, ungraded=4):
    """A conversation run in which every look-up used a tool: `right` answers state the
    expected facts, `wrong` do not, and `ungraded` turns have no expected answer."""
    answers = [True] * right + [False] * wrong + [None] * ungraded
    graded = tuple(
        turn(n + 1, failed=False, first=5.0, right=answer)
        for n, answer in enumerate(answers)
    )
    return Conversation(thread, run, rep, graded, False)


def test_right_look_up_answers_are_compared_like_every_other_row():
    """Follow-through is the same on both sides (every turn used a tool); what differs
    is whether the answer that came back is right."""
    before = [looked_up(t, "run-a", rep, 2, wrong=4) for t in THREADS for rep in (0, 1)]
    after = [looked_up(t, "run-b", rep, 6) for t in THREADS for rep in (0, 1)]
    rows = compare.compare(before, after)
    assert [r["row"] for r in rows][-1] == "R6"  # after the rows a report already had
    answers = row(rows, RIGHT_ANSWERS)
    # only the turns with an expected answer count: 6 of each run's 10
    assert answers["before"] == {"value": pytest.approx(1 / 3), "n": 72, "k": 24}
    assert answers["after"] == {"value": 1.0, "n": 72, "k": 72}
    assert answers["difference"] == pytest.approx(2 / 3) and answers["p"] < 0.01
    assert answers["conversation_runs"] == [12, 12] and answers["unit"] == "share"
    assert row(rows, FAILURES)["difference"] == 0  # the row that could not see it
    described = compare.sides(
        [manifest("run-a", "a" * 40)], [manifest("run-b", "b" * 40)]
    )
    page = compare.render({"sides": described, "rows": rows})
    assert (
        "| R6 | Look-up answers that are right (scripted reads) | 24/72 = 33.3% | "
        "72/72 = 100.0% | +66.7 points ["
    ) in page


def test_a_conversation_with_no_expected_answer_is_no_evidence_about_answers():
    # runs stored before any label named an expected answer still compare: the row is
    # there, with nothing to show
    plain = compare.compare(side("run-a", {"email": 1}), side("run-b", {"email": 1}))
    answers = row(plain, RIGHT_ANSWERS)
    assert answers["before"] is None and answers["after"] is None
    assert answers["difference"] is None and answers["p"] is None
    assert answers["conversation_runs"] == [0, 0]
    # and a thread without one adds no conversation run to the row
    before = [looked_up("email", "run-a", 0, 3, wrong=1), *side("run-a", {"files": 0})]
    after = [looked_up("email", "run-b", 0, 4), *side("run-b", {"files": 0})]
    answers = row(compare.compare(before, after), RIGHT_ANSWERS)
    assert answers["before"] == {"value": 0.75, "n": 4, "k": 3}
    assert answers["conversation_runs"] == [1, 1]


def test_a_single_repetition_has_nothing_to_redraw_from():
    before = [conversation(thread, "run-a", 0, 2) for thread in THREADS]
    after = [conversation(thread, "run-b", 0, 4) for thread in THREADS]
    failures = row(compare.compare(before, after), FAILURES)
    assert failures["difference"] == pytest.approx(0.2)
    assert failures["interval"] is None and failures["p"] is not None


def test_sides_that_played_different_threads_cannot_be_compared():
    before = side("run-a", {"email": 1, "files": 1})
    after = side("run-b", {"email": 1, "trip": 1})
    with pytest.raises(CompareError, match="different threads"):
        compare.compare(before, after)


def manifest(run_id, commit, *, thinking="auto", seed="s" * 64, scripts=None):
    made_with = {
        "run_id": run_id,
        "git": {"commit": commit, "dirty": False},
        "thinking": thinking,
        "driver": "today",
        "seed": {"manifest_sha256": seed},
        "model_server": {"version": "0.40.0", "models": {"model-a": "d" * 64}},
        "threads": [{"id": "email", "tags": []}],
        "reps": 2,
    }
    # a loaded run carries a fingerprint of the script each thread was played from
    return made_with if scripts is None else {**made_with, "scripts": scripts}


def test_the_page_names_what_differs_between_the_sides_and_what_does_not():
    before = side("run-a", dict.fromkeys(THREADS, 3))
    after = side("run-b", dict.fromkeys(THREADS, 1))
    described = compare.sides(
        [manifest("run-a", "a" * 40)], [manifest("run-b", "b" * 40, thinking="low")]
    )
    assert described["differs"] == {
        "code": [["a" * 12], ["b" * 12]],
        "thinking": [["auto"], ["low"]],
    }
    assert described["same"]["seed"] == "s" * 12
    page = compare.render({"sides": described, "rows": compare.compare(before, after)})
    assert "**Differs between the sides:** code: aaaaaaaaaaaa → bbbbbbbbbbbb" in page
    assert "thinking: auto → low" in page
    assert "| R2 | Follow-through failures, all kinds | 36/120 = 30.0% | " in page
    assert "12/120 = 10.0% | -20.0 points [" in page and "(shown)" in page
    assert "Not a fair comparison" not in page


def test_a_run_on_splashs_own_server_compares_with_a_stored_one():
    stored = manifest("run-a", "a" * 40)
    facts = {"model": "m", "file": "m.gguf", "engine": "1.2", "flags": ["-c", "8"]}
    own = {**manifest("run-b", "a" * 40), "model_server": facts}
    assert compare.sides([stored], [own])["differs"] == {
        "model server": [["0.40.0"], ["1.2 -c 8"]],
        "models": [["model-a dddddddddddd"], ["m m.gguf"]],
    }
    other_flags = {**own, "model_server": {**facts, "flags": ["-c", "9"]}}
    assert list(compare.sides([own], [other_flags])["differs"]) == ["model server"]


def test_a_repeat_is_called_a_repeat_and_a_different_seed_is_called_out():
    rows = compare.compare(side("run-a", {"email": 1}), side("run-b", {"email": 1}))
    same = compare.sides([manifest("run-a", "a" * 40)], [manifest("run-b", "a" * 40)])
    assert same["differs"] == {}
    assert "every difference below is noise" in compare.render(
        {"sides": same, "rows": rows}
    )
    other_seed = compare.sides(
        [manifest("run-a", "a" * 40)], [manifest("run-b", "a" * 40, seed="t" * 64)]
    )
    assert "Not a fair comparison" in compare.render(
        {"sides": other_seed, "rows": rows}
    )


def test_a_thread_played_from_another_script_is_called_out():
    """Runs are the same test only where the user turns and the approvals given match.
    A corrected label does not change the script; a reworded turn does."""
    rows = compare.compare(side("run-a", {"email": 1}), side("run-b", {"email": 1}))
    same_script = compare.sides(
        [manifest("run-a", "a" * 40, scripts={"email": "111", "trip": "222"})],
        [manifest("run-b", "b" * 40, scripts={"email": "111", "trip": "222"})],
    )
    assert same_script["threads_with_other_scripts"] == []
    assert "scripts" in same_script["same"]
    assert "Not a fair comparison" not in compare.render(
        {"sides": same_script, "rows": rows}
    )
    reworded = compare.sides(
        [manifest("run-a", "a" * 40, scripts={"email": "111", "trip": "222"})],
        [manifest("run-b", "b" * 40, scripts={"email": "999", "trip": "222"})],
    )
    assert reworded["threads_with_other_scripts"] == ["email"]
    assert "scripts" in reworded["differs"]
    page = compare.render({"sides": reworded, "rows": rows})
    assert "**Not a fair comparison:** `email` was not played from the same" in page
