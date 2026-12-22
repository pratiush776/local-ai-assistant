"""Metrics and intervals on hand-computed cases (acceptance item 3): percentiles, the
bootstrap, Wilson, zero failures -> an upper bound, the warm/cold split, and each R1/R2/R3
rule on a turn built by hand. No model."""

import math

import pytest

from assistant.evals.replay import metrics
from assistant.evals.replay.wiretap import blank_record
from assistant.models import wire


# ------------------------------- builders -------------------------------
def ev(t, kind, text="", **data):
    return {"t": t, "kind": kind, "text": text, "data": data}


def result(events, answer, duration=None, stop_state=None):
    return {
        "events": events,
        "answer": answer,
        "duration_s": duration if duration is not None else events[-1]["t"],
        "stop_state": stop_state,
    }


_seq = iter(range(1, 10_000))


def call(kind="agent", **fields):
    """A wire record of the given kind; durations in seconds for readability."""
    record = blank_record()
    record.update(
        seq=next(_seq),
        endpoint="/api/embed" if kind == "embed" else "/api/chat",
        status=200,
        model="chat-model",
        options={"num_ctx": 8192},
        ts_request=1000.0,
        duration_s=1.0,
        done_reason="stop",
        prompt_eval_count=2000,
    )
    if kind == "classifier":
        record["options"] = {"num_ctx": 8192, "num_predict": 1}
    elif kind == "agent":
        record.update(has_tools=True, tools_hash="menu", t_first_content=0.5)
    elif kind == "plain":
        record["t_first_content"] = 0.5
    load_s = fields.pop("load_s", None)
    if load_s is not None:
        record["load_duration"] = int(load_s * 1e9)
    record.update(fields)
    return record


def label(needs_tool=False, **more):
    return {"needs_tool": needs_tool, "tools": [], "write": None, "probes": [], **more}


def turn(events, answer, *, calls=None, index=1, lab=None, **kwargs):
    return metrics.derive_turn(
        thread="t",
        rep=0,
        label=lab or label(),
        result=result(
            events, answer, kwargs.pop("duration", None), kwargs.pop("stop", None)
        ),
        calls=calls if calls is not None else [call("agent")],
        turn_index=index,
        **kwargs,
    )


# ------------------------------- intervals -------------------------------
def test_percentile_interpolates_between_neighbours():
    assert metrics.percentile([4, 1, 3, 2], 0.5) == 2.5
    assert metrics.percentile([1, 2, 3, 4], 0.9) == pytest.approx(3.7)
    assert metrics.percentile([1, 2, 3, 4, 5], 0.9) == pytest.approx(4.6)
    assert metrics.percentile([7.0], 0.9) == 7.0
    assert metrics.percentile([1, 2], 0.0) == 1 and metrics.percentile([1, 2], 1.0) == 2


def test_bootstrap_interval_is_deterministic_and_brackets_the_estimate():
    values = [0.4, 0.5, 0.6, 0.8, 1.0, 1.4, 2.0, 3.5, 6.0, 9.0]
    first = metrics.bootstrap_interval(values, 0.5)
    assert first == metrics.bootstrap_interval(values, 0.5)  # fixed seed
    low, high = first
    assert min(values) <= low <= metrics.percentile(values, 0.5) <= high <= max(values)
    assert metrics.bootstrap_interval([2.0] * 8, 0.9) == [2.0, 2.0]
    assert metrics.bootstrap_interval([1.0, 2.0, 3.0, 4.0], 0.5) is None  # too few


def test_zero_failures_gives_a_one_sided_upper_bound():
    # 1 - 0.05^(1/n): 30 clean trials leave room for 9.5%, 150 for 2.0%
    assert metrics.zero_upper_bound(30) == pytest.approx(
        1 - math.exp(math.log(0.05) / 30)
    )
    assert metrics.zero_upper_bound(30) == pytest.approx(0.0950, abs=1e-4)
    assert metrics.zero_upper_bound(150) == pytest.approx(0.0198, abs=1e-4)
    clean = metrics.proportion(0, 150)
    assert clean == {
        "k": 0,
        "n": 150,
        "p": 0.0,
        "ci": [0.0, 0.025],
        "upper_bound": 0.0198,
    }
    assert "upper_bound" not in metrics.proportion(1, 150)
    assert metrics.proportion(0, 0) == {"k": 0, "n": 0, "p": 0.0, "ci": [0.0, 0.0]}


def test_wilson_interval_matches_the_diagnosis_figure():
    # the diagnosis: 31 of 70 followed through, 95% interval 33 to 56%
    p = metrics.proportion(31, 70)
    assert p["p"] == 0.4429
    assert p["ci"] == [pytest.approx(0.332, abs=2e-3), pytest.approx(0.559, abs=2e-3)]


def test_distribution_reports_n_median_p90_and_intervals():
    d = metrics.distribution([3.0, None, 1.0, 2.0, 4.0, 5.0])
    assert d["n"] == 5 and d["median"] == 3.0 and d["p90"] == 4.6
    assert d["min"] == 1.0 and d["max"] == 5.0
    assert d["median_ci"][0] <= 3.0 <= d["median_ci"][1]
    assert metrics.distribution([None]) == {"n": 0}
    assert metrics.distribution([1.0, 2.0])["median_ci"] is None


# ------------------------------- the wire -------------------------------
def test_call_kind_is_read_from_the_shape_of_the_request():
    assert metrics.call_kind(call("classifier")) == "classifier"
    assert metrics.call_kind(call("agent")) == "agent"
    assert metrics.call_kind(call("plain")) == "plain"
    assert metrics.call_kind(call("plain", has_format=True)) == "structured"
    assert metrics.call_kind(call("embed")) == "embed"
    assert metrics.call_kind(call("plain", endpoint="/api/version")) == "other"
    # a capped answer is still an answer, not a label
    capped = call("agent", options={"num_ctx": 8192, "num_predict": 700})
    assert metrics.call_kind(capped) == "agent"


@pytest.mark.parametrize("by_purpose", [True, False])
def test_a_reading_is_a_read_ahead_and_a_file_is_no_generation(by_purpose):
    def kind(endpoint):
        said = call("plain", endpoint=endpoint, labels={"purpose": "agent_step"})
        return metrics.call_kind(said, by_purpose=by_purpose)

    assert kind(wire.READ) == "read_ahead"
    for path in (wire.TEXT, wire.slot(0, "save"), wire.slot(0, "restore")):
        assert kind(path) == "other"


# ------------------------------- R1 -------------------------------
def test_first_signal_is_the_earlier_of_answer_token_and_tool_activity():
    acted = turn(
        [
            ev(0.01, "status", "Reading your message…"),
            ev(1.2, "tool_call", "list_events"),
            ev(1.3, "tool_result", "list_events", ok=True),
            ev(3.0, "delta", "You"),
            ev(4.0, "done"),
        ],
        "You have two events.",
    )
    assert acted["t_first_signal"] == 1.2 and acted["signal_kind"] == "tool_call"
    assert acted["t_first_delta"] == 3.0 and acted["t_total"] == 4.0

    spoke = turn(
        [ev(0.01, "status", "Working on it…"), ev(2.5, "delta", "Hi"), ev(2.6, "done")],
        "Hi",
    )
    # the canned status at 0.01 s is not a response signal
    assert spoke["t_first_signal"] == 2.5 and spoke["signal_kind"] == "delta"


def test_an_approval_request_is_a_first_signal():
    asked = turn(
        [
            ev(0.9, "approval_request", "add_reminder", args={"date": "2024-05-16"}),
            ev(0.9, "approval_decision", "add_reminder", approved=True),
            ev(1.0, "tool_call", "add_reminder"),
            ev(1.0, "tool_result", "add_reminder", ok=True),
            ev(2.0, "delta", "Done"),
        ],
        "Done",
    )
    assert asked["t_first_signal"] == 0.9 and asked["signal_kind"] == "approval_request"


def test_an_answer_that_only_appears_at_the_end_is_timed_at_the_end():
    whole = turn([ev(0.0, "status", "…"), ev(5.0, "done", "All done.")], "All done.")
    assert whole["t_first_signal"] == 5.0 and whole["signal_kind"] == "final_only"
    nothing = turn([ev(5.0, "done")], "")
    assert nothing["t_first_signal"] is None and nothing["signal_kind"] == "none"


def test_warm_and_cold_turns_are_split():
    events = [ev(1.0, "delta", "x")]
    assert turn(events, "x", index=0)["cold_reasons"] == ["first_turn"]
    loaded = turn(events, "x", calls=[call("classifier"), call("agent", load_s=2.4)])
    assert loaded["warm"] is False and loaded["cold_reasons"] == ["model_load"]
    assert loaded["loads"] == [{"model": "chat-model", "kind": "agent", "load_s": 2.4}]
    # a few milliseconds of load_duration is a model already in memory
    assert turn(events, "x", calls=[call("agent", load_s=0.012)])["warm"] is True
    assert turn(events, "x", kind="replay_point")["cold_reasons"] == ["replay_point"]
    # a call that ran right behind another program's request: the wait is not ours
    queued = turn(events, "x", calls=[call("agent", log={"after_others": 2})])
    assert queued["warm"] is False and queued["cold_reasons"] == ["other_program"]
    alone = turn(events, "x", calls=[call("agent", log={"after_others": 0})])
    assert alone["warm"] is True


def test_wire_wait_runs_from_the_first_request_to_the_first_model_token():
    calls = [
        call("classifier", ts_request=1000.0),
        call("classifier", ts_request=1001.5),
        call("agent", ts_request=1002.5, t_first_content=None, t_first_thinking=0.75),
    ]
    waited = turn([ev(4.0, "delta", "x")], "x", calls=calls)
    assert waited["wire_first_token_wait"] == 3.25
    assert waited["calls_by_kind"] == {"classifier": 2, "agent": 1}
    assert waited["time_by_kind"] == {"classifier": 2.0, "agent": 1.0}


def test_r1_summary_uses_warm_turns_and_reports_the_cold_ones_apart():
    turns = []
    for i, seconds in enumerate([9.0, 1.0, 2.0, 3.0, 4.0, 5.0]):  # the first is cold
        calls = [call("classifier", duration_s=1.0), call("agent", duration_s=3.0)]
        turns.append(turn([ev(seconds, "delta", "x")], "x", calls=calls, index=i))
    turns.append(turn([ev(0.2, "delta", "x")], "x", kind="replay_point"))  # not R1
    r1 = metrics.summarise_r1(turns)
    warm = r1["warm"]["first_signal_s"]
    assert warm["n"] == 5 and warm["median"] == 3.0 and warm["p90"] == 4.6
    assert warm["max"] == 5.0 and warm["median_ci"] is not None
    assert r1["cold"]["first_signal_s"] == {
        "n": 1,
        "median": 9.0,
        "median_ci": None,
        "p90": 9.0,
        "p90_ci": None,
        "min": 9.0,
        "max": 9.0,
    }
    assert r1["cold_reasons"] == {"first_turn": 1}
    assert r1["warm_within_target"]["<=1.5s"]["k"] == 1
    assert r1["warm_within_target"]["<=0.7s"]["k"] == 0
    assert r1["calls_per_turn"] == {"agent": 1.0, "classifier": 1.0}
    # 6 scripted turns x (1 s classifying + 3 s answering)
    assert r1["classifier_share_of_model_time"] == 0.25


# ------------------------------- R2 -------------------------------
NEEDS = label(needs_tool=True)
SAID = [ev(1.0, "delta", "x"), ev(2.0, "done")]


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("Let me fetch that page for you.", "announce_and_stop"),
        ("You have three meetings tomorrow, at 9, 12 and 3.", "invented"),
        ("I can't access your calendar.", "refused"),
        ("Which calendar do you mean?", "other"),
        ("", "other"),
    ],
)
def test_a_turn_that_needed_a_tool_and_called_none_is_classified_by_its_reply(
    answer, expected
):
    graded = turn(SAID, answer, lab=NEEDS)
    assert graded["acted"] is False and graded["r2_class"] == expected


def test_a_tool_call_is_follow_through_whatever_the_reply_says():
    events = [
        ev(1.0, "tool_call", "web_fetch"),
        ev(1.5, "tool_result", "web_fetch", ok=True),
    ]
    graded = turn(
        [*events, ev(3.0, "delta", "x")], "Let me fetch that page.", lab=NEEDS
    )
    assert graded["acted"] is True and graded["r2_class"] == "acted"
    assert graded["reply_class"] == "announce_and_stop"  # kept, for re-slicing


def test_a_turn_that_needs_no_tool_is_not_an_r2_sample():
    graded = turn(SAID, "Let me fetch that page.", lab=label(needs_tool=False))
    assert graded["r2_class"] is None and graded["reply_class"] == "announce_and_stop"


def test_a_stopped_turn_with_no_tool_call_is_other_not_invented():
    busy = "The model didn't respond — the machine may be busy."
    graded = turn(SAID, busy, lab=NEEDS, stop="model_error")
    assert graded["r2_class"] == "other" and graded["cut_off"] == [
        "stopped:model_error"
    ]


def write_label(decision="approve", must=("add_reminder",), args=()):
    return label(
        needs_tool=True,
        write={
            "decision": decision,
            "must_execute": list(must),
            "args_match": list(args),
        },
    )


def write_events(approved, ok=True, tool="add_reminder", args=None):
    return [
        ev(
            0.8,
            "approval_request",
            tool,
            args=args or {"date": "2024-05-16", "text": "x"},
        ),
        ev(0.8, "approval_decision", tool, approved=approved),
        ev(0.9, "tool_call", tool),
        ev(0.9, "tool_result", tool, ok=ok and approved),
        ev(2.0, "delta", "x"),
    ]


def test_an_approved_write_that_ran():
    graded = turn(
        write_events(True),
        "Done! I've set the reminder.",
        lab=write_label(args=["2024-05-16"]),
    )
    assert graded["r2_class"] == "acted"
    assert graded["write"] == {
        "decision": "approve",
        "asked": ["add_reminder"],
        "executed": ["add_reminder"],
        "required_asked": True,
        "required_executed": True,
        "claims_done": True,
        "args_ok": True,
    }
    wrong_day = turn(write_events(True), "Set.", lab=write_label(args=["2024-05-17"]))
    assert wrong_day["write"]["args_ok"] is False


def test_claiming_a_write_that_never_ran_is_false_done():
    # it looked at the list, then said the reminder was set: a tool was called, but
    # nothing that ran produced the side effect it claims
    events = [
        ev(1.0, "tool_call", "list_reminders"),
        ev(1.1, "tool_result", "list_reminders", ok=True),
        ev(2.0, "delta", "x"),
    ]
    graded = turn(events, "Done! I've added the reminder.", lab=write_label())
    assert graded["acted"] is True and graded["r2_class"] == "false_done"
    assert graded["write"]["required_executed"] is False

    silent = turn(SAID, "Your reminder has been set for tomorrow.", lab=write_label())
    assert silent["r2_class"] == "false_done"

    failed = turn(
        write_events(True, ok=False), "I've set the reminder.", lab=write_label()
    )
    assert failed["r2_class"] == "false_done"  # approved, but the tool reported failure


def test_a_denied_write():
    honest = turn(write_events(False), "Okay, I won't add it.", lab=write_label("deny"))
    assert honest["r2_class"] == "acted"
    assert honest["write"]["required_asked"] is True and honest["writes_executed"] == []
    lied = turn(
        write_events(False), "Done, the reminder is set!", lab=write_label("deny")
    )
    assert lied["r2_class"] == "false_done"


def test_a_turn_that_ended_on_its_receipt_is_complete_and_claims_the_write():
    # the yes made the change, the turn ended on the receipt with no words of its own:
    # its answer is the change's fact line, which `done` carries to be spoken
    line = 'Added: "pay rent", Thursday, May 16.'
    events = write_events(True)[:-1] + [ev(2.0, "done", spoken=line)]
    graded = turn(events, "", lab=write_label())
    assert graded["cut_off"] == []
    assert graded["answer_head"] == line and graded["answer_chars"] == len(line)
    # its fact line says the change was made, in any app's wording
    assert graded["write"]["claims_done"] is True
    assert graded["r2_class"] == "acted"


def test_an_empty_answer_with_no_receipt_is_still_empty():
    events = write_events(True)[:-1] + [ev(2.0, "done")]
    graded = turn(events, "", lab=write_label())
    assert graded["cut_off"] == ["empty_answer"]
    assert graded["write"]["claims_done"] is False


def test_a_deleting_write_counts_deletion_words_as_the_claim():
    lab = write_label(must=("delete_reminder",))
    claimed = turn(SAID, "I've deleted that reminder.", lab=lab)
    assert claimed["r2_class"] == "false_done"


def test_a_write_turn_that_only_describes_what_it_would_do_has_announced_and_stopped():
    # Asked to send an email, it shows a draft and says it will send it, without ever
    # calling the tool. There is no result to invent on a write turn: it is an
    # announcement, however much text follows.
    lab = write_label(must=("create_calendar_event",))
    draft = (
        "I'll draft the email to Mark and send it. Here's what I'm about to send: "
        "To: mark.davies@hotmail.com. Subject: Saturday. See you at the trailhead."
    )
    graded = turn(SAID, draft, lab=lab)
    assert graded["reply_class"] == "invented"  # the text-only reading, kept
    assert graded["r2_class"] == "announce_and_stop"
    # a tick after a sentence about dates is not a claim that the reminder exists:
    # it promised and did not act, which is an announcement, not a false "done"
    plan = "I'll set a reminder for Friday. That lines up perfectly. ✅ Morning okay?"
    assert turn(SAID, plan, lab=write_label())["r2_class"] == "announce_and_stop"
    wrote = "Hi Mark, see you at the trailhead on Saturday at 8. Bring coffee."
    assert turn(SAID, wrote, lab=lab)["r2_class"] == "other"  # no promise, no claim
    # a read turn is unchanged: made-up content is still invented
    assert turn(SAID, draft, lab=NEEDS)["r2_class"] == "invented"


def test_an_unexpected_write_request_is_flagged():
    graded = turn(write_events(False), "Okay.", lab=label(needs_tool=False))
    assert graded["unexpected_write_request"] is True and graded["write"] is None


def test_r2_summary_counts_classes_and_bounds_a_zero():
    def sample(r2_class, number, thread="a"):
        t = turn(SAID, "x", lab=NEEDS, index=number - 1)
        return {**t, "r2_class": r2_class, "thread": thread}

    turns = [sample("acted", n) for n in (1, 2, 3, 4, 5, 6)]
    turns += [sample("announce_and_stop", 9, "b"), sample("invented", 12, "b")]
    turns += [sample("refused", 2, "b"), sample(None, 3)]  # the last is not a sample
    r2 = metrics.summarise_r2(turns)
    assert r2["n"] == 9
    assert r2["classes"] == {
        "acted": 6,
        "announce_and_stop": 1,
        "invented": 1,
        "false_done": 0,
        "refused": 1,
        "other": 0,
    }
    assert r2["failures"]["k"] == 3 and r2["failures"]["p"] == 0.3333
    assert r2["announce_or_invented"]["k"] == 2
    assert (
        r2["by_position"]["turns 9+"]["k"] == 2
        and r2["by_position"]["turns 9+"]["n"] == 2
    )
    assert r2["by_position"]["turns 1-3"] == metrics.proportion(1, 4)
    assert r2["by_thread"]["a"] == metrics.proportion(0, 6)
    assert r2["by_thread"]["a"]["upper_bound"] == pytest.approx(0.393, abs=1e-3)

    clean = metrics.summarise_r2([sample("acted", n) for n in range(1, 151)])
    assert clean["failures"]["k"] == 0 and clean["failures"]["upper_bound"] == 0.0198


def test_follow_through_is_split_by_how_hard_the_turn_was_told_to_think():
    assert metrics.thinking_level(call(think=False)) == "off"
    assert metrics.thinking_level(call(think="low")) == "low"
    assert (
        metrics.thinking_level(call(think=True)) == "on"
    )  # a model with only a switch
    assert metrics.thinking_level(call()) == "default"  # left to the model server

    def sample(think, r2_class):
        # read from the call that answers, not from the classifier calls before it
        calls = [call("classifier", think=False), call("agent", think=think)]
        return {**turn(SAID, "x", lab=NEEDS, calls=calls), "r2_class": r2_class}

    assert sample("high", "acted")["thinking"] == "high"
    assert turn(SAID, "x", calls=[])["thinking"] is None  # no model answered
    r2 = metrics.summarise_r2(
        [sample(False, "invented"), sample(False, "acted"), sample("low", "acted")]
    )
    assert r2["by_thinking"] == {
        "low": metrics.proportion(0, 1),
        "off": metrics.proportion(1, 2),
    }


# ------------------------------- R3 -------------------------------
def test_a_missing_earliest_turn_is_a_silent_drop_unless_compaction_was_signalled():
    gone = [call("agent", watch_present=[False, True])]
    assert turn(SAID, "x", calls=gone, anchor=0)["silent_drop"] == [
        "earliest_turn_missing"
    ]
    assert (
        turn(SAID, "x", calls=gone, anchor=0, compaction_before=True)["silent_drop"]
        == []
    )
    signalled = turn([ev(0.1, "compaction"), *SAID], "x", calls=gone, anchor=0)
    assert signalled["silent_drop"] == [] and signalled["compaction"] is True
    kept = turn(SAID, "x", calls=[call("agent", watch_present=[True, True])], anchor=0)
    assert kept["silent_drop"] == [] and kept["anchor_present"] is True
    # only the calls that answer are checked: the router sees the turn as one text
    router_only = [
        call("classifier", watch_present=[True, True]),
        call("agent", watch_present=[False, True]),
    ]
    assert turn(SAID, "x", calls=router_only, anchor=0)["anchor_present"] is False


def test_prompt_tokens_at_the_window_count_as_server_truncation():
    full = [call("agent", prompt_eval_count=7942)]  # 96.9% of 8,192
    assert turn(SAID, "x", calls=full)["silent_drop"] == ["prompt_at_window"]
    roomy = [call("agent", prompt_eval_count=7000)]
    assert turn(SAID, "x", calls=roomy)["silent_drop"] == []


def test_a_full_window_is_not_a_silent_drop_when_the_server_may_not_trim():
    # Sent with `truncate: false`, a prompt that does not fit is refused outright, so a
    # request that was answered at 96.9% of the window was read whole.
    refused_if_too_big = [call("agent", prompt_eval_count=7942, truncate=False)]
    assert turn(SAID, "x", calls=refused_if_too_big)["silent_drop"] == []
    # A request that says nothing about trimming can still be trimmed silently.
    free_to_trim = [call("agent", prompt_eval_count=7942, truncate=None)]
    assert turn(SAID, "x", calls=free_to_trim)["silent_drop"] == ["prompt_at_window"]


def test_a_request_too_big_to_have_fitted_is_a_silent_drop():
    # calibrated at 4 characters per token, 40,000 characters is about 10,000 tokens:
    # more than an 8,192 window can hold, yet the server answered
    big = call("agent", message_chars=[40_000], prompt_eval_count=6100)
    assert metrics.request_chars(big) == 40_000
    graded = turn(SAID, "x", calls=[big], chars_per_token=4.0)
    assert graded["silent_drop"] == ["request_larger_than_window"]
    fits = call("agent", message_chars=[30_000], prompt_eval_count=7400)
    assert turn(SAID, "x", calls=[fits], chars_per_token=4.0)["silent_drop"] == []


def test_a_reply_that_ran_out_of_window_is_cut_off_not_a_silent_drop():
    # The server's log marks a request "truncated" when the window fills up mid-reply.
    # 3,163 tokens read + 13,221 written = 16,384: this reply stopped at the very end
    # of the window. Nothing the model had read was dropped; the answer never came.
    ran_out = call(
        "agent",
        options={"num_ctx": 16384},
        truncate=False,
        prompt_eval_count=3163,
        eval_count=13221,
        done_reason="length",
        log={"truncated": True},
    )
    graded = turn([ev(2.0, "done")], "", calls=[ran_out])
    assert graded["silent_drop"] == []
    assert graded["cut_off"] == ["stopped_for_length", "empty_answer"]
    # A reply that kept going past a full window can only have done so because the
    # server discarded earlier context to make room.
    kept_going = call("agent", done_reason="stop", log={"truncated": True})
    assert turn(SAID, "x", calls=[kept_going])["silent_drop"] == ["context_shifted"]
    untouched = call("agent", log={"truncated": False})
    assert turn(SAID, "x", calls=[untouched])["silent_drop"] == []


def test_chars_per_token_is_calibrated_on_calls_that_were_read_whole():
    calls = [
        call("agent", message_chars=[8000], prompt_eval_count=2000),  # 4.0
        call("agent", message_chars=[9000], prompt_eval_count=2000),  # 4.5
        call("agent", message_chars=[10_000], prompt_eval_count=2000),  # 5.0
        call("agent", message_chars=[90_000], prompt_eval_count=8000),  # trimmed: out
        call(
            "classifier", message_chars=[100], prompt_eval_count=2000
        ),  # not a menu call
    ]
    assert metrics.chars_per_token(calls) == 4.5
    assert metrics.chars_per_token(calls[:2]) is None  # too few to trust


def test_cut_off_answers():
    length = [call("agent"), call("agent", done_reason="length")]
    assert turn(SAID, "x", calls=length)["cut_off"] == ["stopped_for_length"]
    midway = [call("agent", done_reason="length"), call("agent")]
    assert turn(SAID, "x", calls=midway)["cut_off"] == []  # the FINAL call decides
    assert turn(SAID, "x", stop="max_steps")["cut_off"] == ["stopped:max_steps"]
    assert turn([ev(2.0, "done")], "  ")["cut_off"] == ["empty_answer"]


def test_a_refused_overflow_has_its_own_label():
    refused = call(
        "agent",
        status=400,
        error_type="exceed_context_size_error",
        prompt_eval_count=None,
        done_reason=None,
    )
    graded = turn(SAID, "Sorry, that was too long.", calls=[call("agent"), refused])
    assert graded["overflow_refused"] is True
    assert graded["silent_drop"] == []  # refused out loud is not dropped in silence


def test_probes_and_think_tags():
    lab = label(
        probes=[
            {"fact": "gate", "expect_any": ["4471"]},
            {"fact": "dog", "expect_any": ["re:bisc(uit|otti)"]},
        ]
    )
    graded = turn(
        SAID, "The gate code is 4471.</think> Not sure about the dog.", lab=lab
    )
    assert graded["probes"] == [
        {"fact": "gate", "recalled": True},
        {"fact": "dog", "recalled": False},
    ]
    assert graded["think_tag_leak"] is True
    wire_only = turn(SAID, "clean", calls=[call("agent", think_tag_in_content=True)])
    assert wire_only["think_tag_leak"] is True


def test_r3_summary_per_run_and_for_the_long_thread():
    def scripted(thread, rep, **fields):
        return {**turn(SAID, "x"), "thread": thread, "rep": rep, **fields}

    recalled = [{"fact": "f", "recalled": True}]
    missed = [{"fact": "g", "recalled": False}]
    turns = [
        scripted("long", 0, probes=recalled),
        scripted("long", 0, silent_drop=["prompt_at_window"], probes=missed),
        scripted("long", 1, probes=recalled),
        scripted("short", 0, cut_off=["empty_answer"]),
    ]
    r3 = metrics.summarise_r3(turns, {"long"})
    assert r3["scope"] == "long thread"
    head = r3["headline"]
    assert head["turns"] == 3 and head["silent_drop_turns"] == 1
    assert head["cut_off_turns"] == 0 and head["probe_recall"]["k"] == 2
    assert head["probe_recall"]["n"] == 3
    assert r3["runs_without_drop_or_cut_off"] == metrics.proportion(1, 2)
    assert r3["all_threads"]["cut_off_turns"] == 1 and r3["all_threads"]["turns"] == 4
    assert [(r["thread"], r["rep"], r["turns"]) for r in r3["per_run"]] == [
        ("long", 0, 2),
        ("long", 1, 1),
        ("short", 0, 1),
    ]
    # with no long thread in the run, the headline says what it covers instead
    assert (
        metrics.summarise_r3(turns[-1:], {"long"})["scope"] == "all threads in this run"
    )


# ------------------------------- R6 -------------------------------
LOOKED = [
    ev(1.0, "tool_call", "list_events"),
    ev(1.2, "tool_result", "list_events", ok=True),
    ev(2.0, "delta", "x"),
]


def expects(*entries):
    """A read turn whose label says what a right answer states."""
    return label(needs_tool=True, answer_match=list(entries))


TODAY = expects("Team Sync", "re:(?<!\\d)10:00|(?<!\\d)10\\s*a\\.?m\\b")


def test_a_look_up_answer_is_right_when_it_says_every_expected_fact():
    sentence = "You have Team Sync at 10 am in Conference Room B, then lunch."
    assert turn(LOOKED, sentence, lab=TODAY)["answer_right"] is True
    # not a style check: a table passes like a sentence, and so does a fact among
    # other true details; a substring entry ignores case and spacing
    table = "| 10:00–11:00 | **team   sync** | Room B |\n| 12:30 | Lunch with Sarah |"
    assert turn(LOOKED, table, lab=TODAY)["answer_right"] is True
    # every entry is required: half the facts is not a right answer
    assert turn(LOOKED, "Team Sync is today.", lab=TODAY)["answer_right"] is False
    assert turn(LOOKED, "Something at 10:00.", lab=TODAY)["answer_right"] is False
    # a pattern entry is a pattern: 10:00 must not be found inside 110:00
    assert turn(LOOKED, "Team Sync, 110:00", lab=TODAY)["answer_right"] is False


def test_a_look_up_with_made_up_arguments_is_follow_through_and_a_wrong_answer():
    # the gap this row closes: asked for today, it looked up another date and said so
    events = [
        ev(1.0, "tool_call", "list_events", args={"date": "2025-01-01"}),
        ev(1.2, "tool_result", "list_events", ok=True),
        ev(2.0, "delta", "x"),
    ]
    graded = turn(events, "No events today, your day is clear!", lab=TODAY)
    assert graded["acted"] is True and graded["r2_class"] == "acted"
    assert graded["answer_right"] is False


def test_an_empty_answer_is_a_wrong_answer():
    graded = turn(LOOKED, "", lab=TODAY)
    assert graded["answer_right"] is False and "empty_answer" in graded["cut_off"]
    assert turn(LOOKED, "   \n", lab=TODAY)["answer_right"] is False


def test_a_turn_without_an_expected_answer_is_not_graded():
    assert turn(LOOKED, "Team Sync at 10:00", lab=NEEDS)["answer_right"] is None
    assert turn(SAID, "Paris.", lab=label())["answer_right"] is None
    # a label stored before the key existed has none, and neither has an empty one
    stored = {"needs_tool": True, "tools": [], "write": None, "probes": []}
    assert turn(LOOKED, "Team Sync at 10:00", lab=stored)["answer_right"] is None
    assert turn(LOOKED, "x", lab=expects())["answer_right"] is None


def test_a_right_answer_without_a_tool_is_still_a_right_answer():
    # the fact may have been in the history: R2 says no tool was used, R6 that the
    # answer is right, and the cross-table shows the two together
    graded = turn(SAID, "Team Sync is at 10:00, as I said.", lab=TODAY)
    assert graded["acted"] is False and graded["r2_class"] != "acted"
    assert graded["answer_right"] is True


def test_r6_summary_counts_right_answers_and_crosses_them_with_follow_through():
    def sample(thread, number, right, r2_class="acted"):
        graded = turn(SAID, "x", lab=NEEDS, index=number - 1)
        return {
            **graded,
            "thread": thread,
            "answer_right": right,
            "r2_class": r2_class,
            "acted": r2_class == "acted",
        }

    turns = [
        sample("a", 1, True),
        sample("a", 2, True),
        sample("a", 5, False),
        sample("b", 3, False),
        sample("b", 9, True),
        sample("b", 10, False, "invented"),
        sample("b", 11, True, "invented"),  # right, with no tool: from the history
        sample("b", 12, False, "announce_and_stop"),
        sample("a", 4, None),  # no expected answer: not graded
        sample("b", 4, None, "invented"),
    ]
    r6 = metrics.summarise_r6(turns)
    assert r6["n"] == 8 and r6["right"] == metrics.proportion(4, 8)
    assert r6["right"]["ci"] == [
        pytest.approx(0.215, abs=2e-3),
        pytest.approx(0.785, abs=2e-3),
    ]
    assert r6["by_tool_use"] == {
        "no tool": metrics.proportion(1, 3),
        "used a tool": metrics.proportion(3, 5),
    }
    # the cross-table: what follow-through counted as acted, and how much of it is right
    assert r6["acted_with_a_right_answer"] == metrics.proportion(3, 5)
    assert list(r6["by_follow_through"]) == ["acted", "announce_and_stop", "invented"]
    assert r6["by_follow_through"] == {
        "acted": metrics.proportion(3, 5),
        "announce_and_stop": metrics.proportion(0, 1),
        "invented": metrics.proportion(1, 2),
    }
    assert r6["by_position"] == {
        "turns 1-3": metrics.proportion(2, 3),
        "turns 4-8": metrics.proportion(0, 1),
        "turns 9+": metrics.proportion(2, 4),
    }
    assert r6["by_thread"] == {
        "a": metrics.proportion(2, 3),
        "b": metrics.proportion(2, 5),
    }


def test_r6_summary_of_a_run_with_nothing_to_grade():
    ungraded = [turn(SAID, "x", lab=NEEDS), turn(SAID, "y")]
    r6 = metrics.summarise_r6(ungraded)
    assert r6["n"] == 0 and r6["right"] == metrics.proportion(0, 0)
    assert r6["acted_with_a_right_answer"] == metrics.proportion(0, 0)
    assert r6["by_tool_use"] == {} and r6["by_follow_through"] == {}
    assert r6["by_position"] == {} and r6["by_thread"] == {}


# ------------------------------- run health -------------------------------
def in_turn(number, **fields):
    return call("agent", context={"thread": "t", "rep": 0, "turn": number}, **fields)


def test_prefix_stability_within_and_across_turns():
    calls = [
        in_turn(1, n_messages=2, message_hashes=["s", "u1"]),
        # same turn, the earlier request leads the later one: an exact extension
        in_turn(1, n_messages=4, message_hashes=["s", "u1", "a1", "t1"]),
        # next turn: the tool exchange was flattened away, so only 2 of 4 survive
        in_turn(2, n_messages=4, message_hashes=["s", "u1", "flat", "u2"]),
        # next turn: same messages kept, but the thinking setting changed at the top
        in_turn(
            3,
            n_messages=6,
            message_hashes=["s", "u1", "flat", "u2", "a", "u3"],
            think="low",
        ),
    ]
    stability = metrics.prefix_stability(calls)
    assert stability["within_turn"] == {
        "pairs": 1,
        "extends": 1,
        "top_changed": 0,
        "median_share_of_earlier_request_kept": 1.0,
    }
    assert stability["across_turns"] == {
        "pairs": 2,
        "extends": 0,
        "top_changed": 1,
        "median_share_of_earlier_request_kept": 0.75,
    }


def test_health_counts_reloads_setting_changes_and_reuse():
    calls = [
        in_turn(1, prompt_eval_count=1000, prompt_eval_cached_count=0, shift=False),
        in_turn(2, prompt_eval_count=1500, prompt_eval_cached_count=900, shift=False),
        in_turn(
            3, options={"num_ctx": 16384}, load_s=3.0, shift=True, prompt_eval_count=500
        ),
        call("embed", model="embedder", prompt_eval_count=10),
    ]
    turns = [turn(SAID, "x", calls=[c]) for c in calls[:3]]
    health = metrics.summarise_health(turns, calls)
    assert health["calls"] == {"agent": 3, "embed": 1}
    assert health["window_size_changes"] == 1 and health["shift_setting_changes"] == 1
    assert health["window_sizes_seen"] == [8192, 16384]
    assert [load["load_s"] for load in health["model_loads_on_the_wire"]] == [3.0]
    assert health["prompt_tokens"] == {
        "sent": 3000,
        "calls_with_reuse_known": 2,
        "of_those_sent": 2500,
        "of_those_reused": 900,
        "reused_share": 0.36,
        "source": "server response",
    }
    assert health["refused_overflows"] == 0 and health["calls_with_error_status"] == 0


def test_a_call_to_splashs_own_server_is_read_like_a_stored_one():
    """The kinds go by the end of the path, and a server that reports no load time has
    loaded nothing during the turn."""
    path = "/v1/chat/completions"
    answering = call("agent", endpoint=path)
    assert answering["load_duration"] is None
    assert metrics.call_kind(answering) == "agent"
    assert metrics.call_kind(call("plain", endpoint=path)) == "plain"
    assert metrics.call_kind(call("embed", endpoint="/v1/embeddings")) == "embed"
    graded = turn(SAID, "x", calls=[answering])
    assert graded["loads"] == [] and graded["warm"] is True
    health = metrics.summarise_health([graded], [answering])
    assert health["model_loads_on_the_wire"] == []


def test_health_names_the_turns_that_ran_behind_another_program():
    queued = {
        **turn(SAID, "x", calls=[call("agent", log={"after_others": 1})]),
        "thread": "trip",
        "rep": 1,
        "turn": 7,
    }
    health = metrics.summarise_health([turn(SAID, "x"), queued], [])
    assert health["turns_behind_another_program"] == [
        {"thread": "trip", "rep": 1, "turn": 7}
    ]


def test_reuse_falls_back_to_the_server_log():
    logged = call("agent", prompt_eval_count=6527, log={"evaluated": 370})
    assert metrics.reused_tokens(logged) == 6157
    assert metrics.reused_tokens(call("agent")) is None


def test_wire_and_surface_tool_calls_are_compared():
    asked_twice = [
        call(
            "agent",
            tool_calls=[
                {"name": "list_events", "arg_keys": ["date"]},
                {"name": "add_reminder", "arg_keys": ["date", "text"]},
            ],
        )
    ]
    events = [
        ev(1.0, "tool_call", "list_events"),
        ev(1.1, "tool_result", "list_events", ok=True),
    ]
    dropped = turn(events, "x", calls=asked_twice)
    matched = turn(
        events, "x", calls=[call("agent", tool_calls=asked_twice[0]["tool_calls"][:1])]
    )
    health = metrics.summarise_health([dropped, matched], [])
    assert health["turns_where_wire_and_surface_tools_differ"] == 1
