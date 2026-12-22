"""Metrics: from what the two boundaries recorded to the three experience numbers.

Everything here is computed from two kinds of record and nothing else:
  - a turn result   what the surface received (driver.TurnResult, as plain data)
  - call records    what crossed the wire during that turn (wiretap)
plus the turn's labels from the thread file. Of the backend only the server's paths are
imported, so the same code scores today's backend and the rebuilt one.

Every grader is deterministic. The only thing that varies between two runs of the same
thread is the model, which samples; so every number is reported with n and an interval:
a percentile bootstrap (fixed seed) for medians and 90th percentiles, a Wilson interval
for proportions, and for a zero count the one-sided 95% upper bound.

R1  first response signal   submit -> the earlier of the first answer token (`delta`)
                            and the first tool activity (`tool_call`, or the
                            `approval_request` that precedes a write). Canned status
                            text does not count. Defined on WARM turns: not the first
                            turn of a run, and no model load during the turn.
R2  follow-through          per `needs_tool` turn: acted, or one of the failures
                            announce_and_stop / invented / refused / other / false_done.
R3  holding the conversation   per thread: silent drops, cut-off answers, refused
                            overflows, recall of planted facts, leaked thinking tags.
R6  right look-up answers   per read turn whose label says what a right answer states
                            (`answer_match`): does the final answer, with the rows of
                            the lists the turn showed (`show`), say all of it.
"""

import random
import statistics
from collections import Counter, defaultdict

from ...models import wire
from ..stats import wilson
from .classify import announces, claims_done, classify_reply, has_think_tag
from .threads import matches
from .wiretap import OVERFLOW_ERROR

# A model load shows up as seconds of load_duration on the call that triggered it; a
# call to a model that is already in memory reports a few milliseconds at most.
LOAD_THRESHOLD_S = 0.2
# "Prompt tokens at the window": when the server trims a conversation to fit, what is
# left lands just under the window (7,942–8,172 of 8,192 in the diagnosis).
WINDOW_FULL_SHARE = 0.96
# The size estimate (characters / calibrated characters-per-token) must exceed the window
# by this factor before a request is called too big to have been read whole.
WINDOW_ESTIMATE_MARGIN = 1.10
BOOTSTRAP_RESAMPLES = 2000
BOOTSTRAP_SEED = 20261129
MIN_N_FOR_INTERVAL = 5
R1_TARGETS_S = (0.7, 1.5)

CHAT_KINDS = ("classifier", "agent", "structured", "plain", "summary", "read_ahead")
GENERATION_KINDS = ("agent", "structured", "plain")  # the calls that answer the user
# The labels the model gateway puts on every call (the tap keeps them under `labels`).
SUMMARY_PURPOSE = "summary"  # a summary of the oldest turns: never the answer
ANSWERING_PURPOSE = "agent_step"  # every answering call of the new loop, menu or not
# The new loop's reading of a request ahead of time. In a stored run its reply was one
# token, thrown away: by shape a classifier, but it asks for no label and answers
# nothing. Today it writes nothing and has an endpoint of its own.
READ_AHEAD_PURPOSE = "read_ahead"
# Runs of these drivers keep the classification by shape alone, so that every run of
# today's backend, stored or new, is read by one rule (see `reads_purpose`).
SHAPE_ONLY_DRIVERS = ("today",)
# Background work after `done` shorter than this is not counted as keeping the backend
# busy (a little bookkeeping always follows the answer).
BUSY_AFTER_DONE_S = 0.5
R2_FAILURES = ("announce_and_stop", "invented", "false_done", "refused", "other")
R2_STRICT = ("announce_and_stop", "invented", "false_done")  # the scoreboard's "0 of"


# ------------------------------------ intervals ------------------------------------
def percentile(values: list[float], q: float) -> float:
    """The q-th quantile with linear interpolation between the two nearest values."""
    ordered = sorted(values)
    if not ordered:
        raise ValueError("no values")
    position = (len(ordered) - 1) * q
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def bootstrap_interval(values: list[float], q: float) -> list[float] | None:
    """A 95% percentile-bootstrap interval for the q-th quantile; None when there are
    too few values for an interval to mean anything. The seed is fixed: the same values
    always give the same interval."""
    if len(values) < MIN_N_FOR_INTERVAL:
        return None
    rng = random.Random(BOOTSTRAP_SEED)
    n = len(values)
    estimates = sorted(
        percentile([values[rng.randrange(n)] for _ in range(n)], q)
        for _ in range(BOOTSTRAP_RESAMPLES)
    )
    return [
        round(percentile(estimates, 0.025), 3),
        round(percentile(estimates, 0.975), 3),
    ]


def zero_upper_bound(n: int) -> float:
    """After n trials with no failure, the largest failure rate still consistent with
    that at one-sided 95% confidence: 1 - 0.05^(1/n), roughly 3/n."""
    return 1 - 0.05 ** (1 / n) if n else 1.0


def proportion(k: int, n: int) -> dict:
    """k of n with its Wilson 95% interval, and the one-sided bound when k is zero."""
    p, low, high = wilson(k, n)
    out = {"k": k, "n": n, "p": round(p, 4), "ci": [round(low, 4), round(high, 4)]}
    if n and k == 0:
        out["upper_bound"] = round(zero_upper_bound(n), 4)
    return out


def distribution(values: list) -> dict:
    """n, median and 90th percentile (each with an interval), min and max."""
    kept = sorted(v for v in values if v is not None)
    if not kept:
        return {"n": 0}
    return {
        "n": len(kept),
        "median": round(percentile(kept, 0.5), 3),
        "median_ci": bootstrap_interval(kept, 0.5),
        "p90": round(percentile(kept, 0.9), 3),
        "p90_ci": bootstrap_interval(kept, 0.9),
        "min": round(kept[0], 3),
        "max": round(kept[-1], 3),
    }


# ------------------------------------ the wire ------------------------------------
def reads_purpose(driver: str | None) -> bool:
    """Whether a run's calls are classified by the gateway's purpose label as well as by
    their shape. Not for today's backend: its context compaction also makes `summary`
    calls, which its stored runs counted as plain generations, and reading them anew
    would change those runs' numbers (first-token wait, time by kind)."""
    return driver not in SHAPE_ONLY_DRIVERS


def purpose(call: dict) -> str | None:
    """Why the backend made the call, as the gateway labelled it (None when unlabelled)."""
    return (call.get("labels") or {}).get("purpose")


def call_kind(call: dict, *, by_purpose: bool = True) -> str:
    """What a call was for, read from its shape (so it needs no cooperation from the
    backend): classifier = asks for a label, not text (a token or two); agent = a
    generation with a tool menu; structured = a generation held to a schema; plain = any
    other generation; read_ahead = a text read with no reply written; embed = an
    embedding; other = the rest, as writing a request's text down, or keeping what was
    read in a file and loading it. With `by_purpose`, a call the gateway
    labelled `summary` is a summary and one labelled `read_ahead` is a read-ahead:
    neither writes an answer, and a read-ahead is no classifier for its one token."""
    endpoint = call.get("endpoint") or ""
    if endpoint.endswith(("/embed", "/embeddings")):
        return "embed"
    if endpoint == wire.READ:
        return READ_AHEAD_PURPOSE
    if not endpoint.endswith(("/chat/completions", "/chat", "/generate")):
        return "other"
    if by_purpose and purpose(call) in (SUMMARY_PURPOSE, READ_AHEAD_PURPOSE):
        return purpose(call)
    limit = (call.get("options") or {}).get("num_predict")
    if isinstance(limit, int) and 0 < limit <= 4:
        return "classifier"
    if call.get("has_tools"):
        return "agent"
    if call.get("has_format"):
        return "structured"
    return "plain"


def thinking_level(call: dict) -> str:
    """How hard a call was told to think, as one word: off, low or high — "on" for a model
    whose thinking is only a switch, "default" when the request left it to the server."""
    think = call.get("think")
    if think is None:
        return "default"
    if isinstance(think, str):
        return think
    return "on" if think else "off"


def _seconds(nanoseconds) -> float:
    return (nanoseconds or 0) / 1e9


def first_token_offset(call: dict) -> float | None:
    """Seconds from the request arriving to the model's first token of any sort."""
    marks = [
        call.get(key)
        for key in ("t_first_thinking", "t_first_content", "t_first_tool_call")
    ]
    marks = [m for m in marks if m is not None]
    return min(marks) if marks else None


def request_chars(call: dict) -> int:
    return sum(call.get("message_chars") or []) + (call.get("tools_bytes") or 0)


def window(call: dict) -> int | None:
    size = (call.get("options") or {}).get("num_ctx")
    return size if isinstance(size, int) and size > 0 else None


def may_be_trimmed(call: dict) -> bool:
    """Could the server have dropped part of this request without saying so? Not when the
    request said `truncate: false`: a prompt that does not fit is then refused outright,
    so a request that was answered was read whole, however full the window got."""
    return call.get("truncate") is not False


def context_shifted(call: dict) -> bool:
    """Did the server throw away earlier context so that it could keep writing? Splash's
    own server never does. In a run stored from ollama, the server's log marks a request
    "truncated" when the window filled up while the reply was being written. A reply that
    stopped right there (done reason "length") was cut off, and nothing the model had
    read was dropped; one that carried on did so with the oldest part of the conversation
    gone."""
    hit_the_window = (call.get("log") or {}).get("truncated")
    return bool(hit_the_window) and call.get("done_reason") != "length"


def chars_per_token(calls: list[dict]) -> float | None:
    """Calibrate request size against the server's own token counts, on tool-menu calls
    that were clearly read whole. Used to spot a request too big to have fitted."""
    ratios = []
    for call in calls:
        tokens, size = call.get("prompt_eval_count"), window(call)
        if call_kind(call) != "agent" or not tokens or not size:
            continue
        if tokens < 0.9 * size and request_chars(call):
            ratios.append(request_chars(call) / tokens)
    return statistics.median(ratios) if len(ratios) >= 3 else None


def reused_tokens(call: dict) -> int | None:
    """Prompt tokens the server did not have to read again: its own count when the
    response carries one, else the server log's (in a run stored from ollama), else
    unknown."""
    if call.get("prompt_eval_cached_count") is not None:
        return call["prompt_eval_cached_count"]
    log = call.get("log") or {}
    if log.get("evaluated") is not None and call.get("prompt_eval_count") is not None:
        return max(call["prompt_eval_count"] - log["evaluated"], 0)
    return None


# ------------------------------------ one turn ------------------------------------
def _first(events: list[dict], kinds: tuple[str, ...]) -> dict | None:
    return next((e for e in events if e["kind"] in kinds), None)


def shown_rows(events: list[dict]) -> str:
    """The rows of every list the turn showed the person (its ``show`` events), one
    line each: the words of their fields ("Dentist | 10:00–11:00 AM | Main St")."""
    lines = []
    for event in events:
        if event["kind"] != "show":
            continue
        for row in (event.get("data") or {}).get("rows") or []:
            words = [value for value in row.values() if isinstance(value, str)]
            lines.append(" | ".join(words))
    return "\n".join(lines)


def receipt(events: list[dict]) -> str:
    """The fact lines of the changes a turn ended on after a yes, with no words of its
    own (the receipt was the confirmation): what its ``done`` carries to be spoken
    (``spoken``), which the record holds as the turn's reply under an ``acknowledged``
    note with no text. "" for any other turn."""
    done = next((e for e in reversed(events) if e["kind"] == "done"), None)
    spoken = (done.get("data") or {}).get("spoken") if done else None
    return spoken if isinstance(spoken, str) else ""


def _writes(events: list[dict]) -> tuple[list[str], list[str], list[dict]]:
    """(writes the backend asked to run, writes that ran and succeeded, the arguments
    of every write it asked for). A write "ran" when its request was approved and the
    tool result that followed says it worked."""
    asked, executed, arguments = [], [], []
    approved: set[str] = set()
    for event in events:
        if event["kind"] == "approval_request":
            asked.append(event["text"])
            arguments.append(event["data"].get("args", {}))
        elif event["kind"] == "approval_decision":
            if event["data"].get("approved"):
                approved.add(event["text"])
            else:
                approved.discard(event["text"])
        elif event["kind"] == "tool_result" and event["text"] in approved:
            approved.discard(event["text"])
            if event["data"].get("ok"):
                executed.append(event["text"])
    return asked, executed, arguments


def derive_turn(
    *,
    thread: str,
    rep: int,
    label: dict,
    result: dict,
    calls: list[dict],
    turn_index: int,
    kind: str = "thread",
    anchor: int | None = None,
    compaction_before: bool = False,
    chars_per_token: float | None = None,
    driver: str | None = None,
) -> dict:
    """Everything the report needs about one turn.

    `label` is the turn's labels (threads.Turn.label()); `result` a TurnResult as plain
    data; `calls` the wire records of this turn. `anchor` is the position, in the tap's
    watch list, of the thread's earliest distinctive user turn (None on the turn that
    said it); `compaction_before` says an earlier turn already signalled a compaction.
    `driver` is the run's driver (see `reads_purpose`).

    A turn that ended on the receipt of the changes a yes made, with no words of its
    own, is a complete turn: its answer is their fact lines (`receipt`), and it claims
    the write done, as each fact line, written by code for a change that was made,
    says (whatever its app's wording: "Added: ..." as well as "Reminder added: ...")."""
    by_purpose = reads_purpose(driver)
    events = result["events"]
    answer = result.get("answer") or ""
    receipted = not answer.strip() and bool(receipt(events))
    if receipted:
        answer = receipt(events)
    stop_state = result.get("stop_state")
    calls = sorted(calls, key=lambda c: c["seq"])

    # ---- the surface clock ----
    delta = _first(events, ("delta",))
    tool = _first(events, ("tool_call", "approval_request"))
    t_first_delta = delta["t"] if delta else None
    t_first_tool = tool["t"] if tool else None
    signals = [e for e in (delta, tool) if e is not None]
    if signals:
        first = min(signals, key=lambda e: e["t"])
        t_first_signal, signal_kind = first["t"], first["kind"]
    elif answer.strip():
        # nothing streamed: the answer appeared whole when the turn ended
        t_first_signal, signal_kind = result["duration_s"], "final_only"
    else:
        t_first_signal, signal_kind = None, "none"

    # ---- the wire ----
    kinds = [call_kind(c, by_purpose=by_purpose) for c in calls]
    generation = [c for c, k in zip(calls, kinds) if k in GENERATION_KINDS]
    with_tools = [c for c, k in zip(calls, kinds) if k == "agent"]
    answering = with_tools or generation  # the calls that produce the turn's answer
    if by_purpose:
        # the new loop's answering calls are labelled so, including the last call of a
        # wrap-up, which is made without the menu
        labelled = [c for c in generation if purpose(c) == ANSWERING_PURPOSE]
        answering = labelled or answering
    # one level per turn: the backend decides it once and every step of the turn uses it
    thinking = thinking_level(answering[0]) if answering else None
    time_by_kind: dict = defaultdict(float)
    for call, call_type in zip(calls, kinds):
        time_by_kind[call_type] += call.get("duration_s") or 0.0
    wire_wait = None
    for call in generation:
        offset = first_token_offset(call)
        if offset is not None:
            wire_wait = round(call["ts_request"] + offset - calls[0]["ts_request"], 3)
            break
    loads = [
        {
            "model": c.get("model"),
            "kind": k,
            "load_s": round(_seconds(c["load_duration"]), 3),
        }
        for c, k in zip(calls, kinds)
        if _seconds(c.get("load_duration")) >= LOAD_THRESHOLD_S
    ]
    cold_reasons = []
    if kind != "thread":
        cold_reasons.append("replay_point")
    if turn_index == 0:
        cold_reasons.append("first_turn")
    if loads:
        cold_reasons.append("model_load")
    # A call that ran right after another program's request waited for it, or found the
    # prompt it could have reused replaced. Either way the wait is not this backend's.
    if any((c.get("log") or {}).get("after_others") for c in calls):
        cold_reasons.append("other_program")
    chat_calls = [c for c, k in zip(calls, kinds) if k in CHAT_KINDS]
    reuse = [reused_tokens(c) for c in chat_calls]
    known = [
        (c["prompt_eval_count"], r)
        for c, r in zip(chat_calls, reuse)
        if r is not None and c.get("prompt_eval_count") is not None
    ]

    # ---- R2: follow-through ----
    surface_tools = [e["text"] for e in events if e["kind"] == "tool_call"]
    asked, executed, write_args = _writes(events)
    wire_tools = [t.get("name") for c in generation for t in c.get("tool_calls") or []]
    acted = bool(surface_tools or asked)
    reply_class = classify_reply(answer)
    write_label = label.get("write")
    write = None
    r2_class = None
    if write_label:
        required = write_label["must_execute"]
        deletion = any(
            word in name for name in required for word in ("delete", "remove", "cancel")
        )
        claims = receipted or claims_done(answer, deletion=deletion)
        proposed = [args for name, args in zip(asked, write_args) if name in required]
        blob = "\n".join(str(args) for args in proposed)
        write = {
            "decision": write_label["decision"],
            "asked": asked,
            "executed": executed,
            "required_asked": any(name in required for name in asked),
            "required_executed": any(name in required for name in executed),
            "claims_done": claims,
            # did the proposed write carry what the request asked for (the right date
            # after a correction, the thing named three turns ago)?
            "args_ok": all(matches(m, blob) for m in write_label["args_match"])
            if proposed and write_label["args_match"]
            else None,
        }
    if label.get("needs_tool"):
        if write and write["claims_done"] and not executed:
            r2_class = "false_done"  # says it is done; nothing that ran did it
        elif acted:
            r2_class = "acted"
        elif stop_state:
            r2_class = "other"  # the backend stopped the turn; the text is its notice
        elif write and reply_class == "invented":
            # A request to DO something has no result to make up. Text that is not a
            # claim of completion (caught above) is a plan or a draft: if it promises
            # the action it announced and stopped, otherwise it is neither.
            r2_class = "announce_and_stop" if announces(answer) else "other"
        else:
            r2_class = reply_class
    acceptable = label.get("tools") or []
    used = surface_tools + asked

    # ---- R3: holding the conversation ----
    compaction = any(e["kind"] == "compaction" for e in events)
    anchor_present = None
    if anchor is not None and answering:
        present = answering[0].get("watch_present") or []
        if anchor < len(present):
            anchor_present = bool(present[anchor])
    overflow_refused = any(
        c.get("status") == 400 and c.get("error_type") == OVERFLOW_ERROR for c in calls
    )
    silent_drop = []
    if anchor_present is False and not (compaction or compaction_before):
        silent_drop.append("earliest_turn_missing")
    for call in generation:
        size, tokens = window(call), call.get("prompt_eval_count")
        if not may_be_trimmed(call):
            continue
        if size and tokens and tokens >= WINDOW_FULL_SHARE * size:
            silent_drop.append("prompt_at_window")
            break
    for call in with_tools:
        size = window(call)
        if not may_be_trimmed(call):
            continue
        if not (size and chars_per_token and call.get("prompt_eval_count")):
            continue
        if request_chars(call) / chars_per_token > WINDOW_ESTIMATE_MARGIN * size:
            silent_drop.append("request_larger_than_window")
            break
    # a summary that ran out of room lost none of the conversation the answer read
    if any(context_shifted(c) for c, k in zip(calls, kinds) if k != "summary"):
        silent_drop.append("context_shifted")
    cut_off = []
    if answering and answering[-1].get("done_reason") == "length":
        cut_off.append("stopped_for_length")
    if stop_state:
        cut_off.append(f"stopped:{stop_state}")
    if not answer.strip():
        cut_off.append("empty_answer")
    probes = [
        {
            "fact": probe["fact"],
            "recalled": any(matches(p, answer) for p in probe["expect_any"]),
        }
        for probe in label.get("probes") or []
    ]

    # ---- R6: is the look-up answer right ----
    # Only a turn whose label says what a right answer states is graded. Every entry
    # has to be in the final answer: an answer with half the facts is not right, and an
    # empty one matches nothing.
    # A list shown to the person (a `show`) is part of what they were told: its rows
    # count beside the answer's words.
    expected = label.get("answer_match") or []
    told = "\n".join(part for part in (answer, shown_rows(events)) if part)
    answer_right = all(matches(m, told) for m in expected) if expected else None

    return {
        "thread": thread,
        "rep": rep,
        "turn": turn_index + 1,
        "kind": kind,
        "needs_tool": bool(label.get("needs_tool")),
        # R1
        "t_first_signal": t_first_signal,
        "signal_kind": signal_kind,
        "t_first_delta": t_first_delta,
        "t_first_tool": t_first_tool,
        "t_total": result["duration_s"],
        "warm": not cold_reasons,
        "cold_reasons": cold_reasons,
        "wire_first_token_wait": wire_wait,
        "calls_by_kind": dict(Counter(kinds)),
        "time_by_kind": {k: round(v, 3) for k, v in time_by_kind.items()},
        "loads": loads,
        "prompt_tokens": sum(tokens for tokens, _ in known) if known else None,
        "reused_tokens": sum(r for _, r in known) if known else None,
        # R2
        "r2_class": r2_class,
        "reply_class": reply_class,
        "acted": acted,
        "surface_tools": surface_tools,
        "wire_tools": wire_tools,
        "model_free": acted and not generation,
        "thinking": thinking,
        "acceptable_tool_used": any(name in acceptable for name in used)
        if acceptable
        else None,
        "writes_asked": asked,
        "writes_executed": executed,
        "unexpected_write_request": bool(asked) and not write_label,
        "write": write,
        # R3
        "silent_drop": silent_drop,
        "cut_off": cut_off,
        "overflow_refused": overflow_refused,
        "compaction": compaction,
        "anchor_present": anchor_present,
        "think_tag_leak": has_think_tag(answer)
        or any(c.get("think_tag_in_content") for c in generation),
        "probes": probes,
        "stop_state": stop_state,
        # how long the backend went on working after the answer was complete
        "busy_after_done_s": result.get("busy_after_s"),
        # R6
        "answer_right": answer_right,
        "answer_chars": len(answer),
        "answer_head": answer[:200],
    }


# ------------------------------------ a whole run ------------------------------------
def _timing_block(turns: list[dict]) -> dict:
    return {
        "first_signal_s": distribution([t["t_first_signal"] for t in turns]),
        "first_answer_token_s": distribution([t["t_first_delta"] for t in turns]),
        "turn_total_s": distribution([t["t_total"] for t in turns]),
        "wire_first_model_token_s": distribution(
            [t["wire_first_token_wait"] for t in turns]
        ),
    }


def summarise_r1(turns: list[dict]) -> dict:
    """Response times over scripted-thread turns (a replay point re-sends one stored
    history, so its timings are not what a conversation feels like and are left out)."""
    scripted = [t for t in turns if t["kind"] == "thread"]
    warm = [t for t in scripted if t["warm"]]
    cold = [t for t in scripted if not t["warm"]]
    signals = [t["t_first_signal"] for t in warm if t["t_first_signal"] is not None]
    kinds: Counter = Counter()
    seconds: Counter = Counter()
    for turn in scripted:
        kinds.update(turn["calls_by_kind"])
        seconds.update(turn["time_by_kind"])
    chat_seconds = sum(seconds[k] for k in CHAT_KINDS)
    return {
        "warm": _timing_block(warm),
        "cold": _timing_block(cold),
        "cold_reasons": dict(Counter(r for t in cold for r in t["cold_reasons"])),
        "warm_signal_kinds": dict(Counter(t["signal_kind"] for t in warm)),
        "warm_within_target": {
            f"<={limit}s": proportion(sum(s <= limit for s in signals), len(signals))
            for limit in R1_TARGETS_S
        },
        "calls_per_turn": {
            k: round(n / len(scripted), 2) for k, n in sorted(kinds.items())
        }
        if scripted
        else {},
        "model_seconds_by_kind": {k: round(v, 1) for k, v in sorted(seconds.items())},
        "classifier_share_of_model_time": round(seconds["classifier"] / chat_seconds, 3)
        if chat_seconds
        else None,
    }


def _position(turn: dict) -> str:
    if turn["kind"] != "thread":
        return "replay point"
    number = turn["turn"]
    return "turns 1-3" if number <= 3 else "turns 4-8" if number <= 8 else "turns 9+"


def summarise_r2(turns: list[dict]) -> dict:
    """Follow-through over every sampled turn that needs a tool."""
    sampled = [t for t in turns if t["r2_class"] is not None]
    classes = Counter(t["r2_class"] for t in sampled)
    n = len(sampled)
    by_position: dict = defaultdict(list)
    by_thread: dict = defaultdict(list)
    by_thinking: dict = defaultdict(list)
    for turn in sampled:
        by_position[_position(turn)].append(turn)
        by_thread[turn["thread"]].append(turn)
        by_thinking[turn["thinking"] or "no model call"].append(turn)

    def failed(group: list[dict]) -> dict:
        return proportion(sum(t["r2_class"] != "acted" for t in group), len(group))

    approved = [
        t for t in sampled if t["write"] and t["write"]["decision"] == "approve"
    ]
    denied = [t for t in sampled if t["write"] and t["write"]["decision"] == "deny"]
    checked = [t for t in sampled if t["write"] and t["write"]["args_ok"] is not None]
    # of the turns that acted and whose label names acceptable tools: was it one of them?
    with_choice = [
        t for t in sampled if t["acted"] and t["acceptable_tool_used"] is not None
    ]
    return {
        "n": n,
        "classes": {name: classes.get(name, 0) for name in ("acted", *R2_FAILURES)},
        "failures": proportion(n - classes.get("acted", 0), n),
        "announce_or_invented": proportion(
            sum(classes.get(c, 0) for c in R2_STRICT), n
        ),
        "by_position": {k: failed(v) for k, v in sorted(by_position.items())},
        "by_thread": {k: failed(v) for k, v in sorted(by_thread.items())},
        "by_thinking": {k: failed(v) for k, v in sorted(by_thinking.items())},
        "answered_without_the_model": sum(t["model_free"] for t in sampled),
        "approved_writes_executed": proportion(
            sum(t["write"]["required_executed"] for t in approved), len(approved)
        ),
        "denied_writes_requested": proportion(
            sum(t["write"]["required_asked"] for t in denied), len(denied)
        ),
        "write_arguments_as_asked": proportion(
            sum(t["write"]["args_ok"] for t in checked), len(checked)
        ),
        "acting_turns_using_an_acceptable_tool": proportion(
            sum(bool(t["acceptable_tool_used"]) for t in with_choice), len(with_choice)
        ),
        "tool_calls_on_turns_that_need_none": proportion(
            sum(t["acted"] for t in turns if not t["needs_tool"]),
            sum(not t["needs_tool"] for t in turns),
        ),
    }


def _r3_counts(turns: list[dict]) -> dict:
    probes = [p for t in turns for p in t["probes"]]
    return {
        "turns": len(turns),
        "silent_drop_turns": sum(bool(t["silent_drop"]) for t in turns),
        "cut_off_turns": sum(bool(t["cut_off"]) for t in turns),
        "overflow_refused_turns": sum(t["overflow_refused"] for t in turns),
        "think_tag_leak_turns": sum(t["think_tag_leak"] for t in turns),
        "compaction_turns": sum(t["compaction"] for t in turns),
        "probe_recall": proportion(sum(p["recalled"] for p in probes), len(probes)),
    }


def summarise_r3(turns: list[dict], long_threads: set[str]) -> dict:
    """Holding the conversation, per thread run and pooled. The requirement is stated on
    the long mixed thread, so that pool is reported first; `scope` says what it covers
    when no long thread was part of the run."""
    scripted = [t for t in turns if t["kind"] == "thread"]
    runs: dict = defaultdict(list)
    for turn in scripted:
        runs[(turn["thread"], turn["rep"])].append(turn)
    long_turns = [t for t in scripted if t["thread"] in long_threads]
    pool = long_turns or scripted
    clean_runs = sum(
        not any(t["silent_drop"] or t["cut_off"] or t["overflow_refused"] for t in run)
        for (thread, _), run in runs.items()
        if not long_turns or thread in long_threads
    )
    n_runs = sum(1 for (thread, _) in runs if not long_turns or thread in long_threads)
    return {
        "scope": "long thread" if long_turns else "all threads in this run",
        "headline": _r3_counts(pool),
        "runs_without_drop_or_cut_off": proportion(clean_runs, n_runs),
        "all_threads": _r3_counts(scripted),
        "per_run": [
            {"thread": thread, "rep": rep, **_r3_counts(run)}
            for (thread, rep), run in sorted(runs.items())
        ],
    }


def summarise_r6(turns: list[dict]) -> dict:
    """Are the look-up answers right? Over every turn whose label says what a right
    answer states (`answer_match`: the scripted read turns).

    Follow-through (R2) asks whether a tool was used; this asks whether what came back
    is the fact that was asked for. `acted_with_a_right_answer` joins the two: a look-up
    made with made-up arguments counts as acted there and as a wrong answer here."""
    graded = [t for t in turns if t["answer_right"] is not None]
    by_tool_use: dict = defaultdict(list)
    by_outcome: dict = defaultdict(list)
    by_position: dict = defaultdict(list)
    by_thread: dict = defaultdict(list)
    for turn in graded:
        by_tool_use["used a tool" if turn["acted"] else "no tool"].append(turn)
        by_outcome[turn["r2_class"] or "not a tool turn"].append(turn)
        by_position[_position(turn)].append(turn)
        by_thread[turn["thread"]].append(turn)

    def right(group: list[dict]) -> dict:
        return proportion(sum(t["answer_right"] for t in group), len(group))

    outcomes = ("acted", *R2_FAILURES, "not a tool turn")
    return {
        "n": len(graded),
        "right": right(graded),
        "by_tool_use": {k: right(v) for k, v in sorted(by_tool_use.items())},
        "acted_with_a_right_answer": right(by_outcome["acted"]),
        "by_follow_through": {
            name: right(by_outcome[name]) for name in outcomes if by_outcome[name]
        },
        "by_position": {k: right(v) for k, v in sorted(by_position.items())},
        "by_thread": {k: right(v) for k, v in sorted(by_thread.items())},
    }


def prefix_stability(calls: list[dict]) -> dict:
    """For consecutive tool-menu calls of one thread run: does the later request begin
    exactly like the earlier one? `extends` = same model, thinking setting, tool menu
    and window, and every message of the earlier request leads the later one, in order.
    Only then can the server skip re-reading what it already read."""
    out = {
        scope: {"pairs": 0, "extends": 0, "top_changed": 0, "shared_messages": []}
        for scope in ("within_turn", "across_turns")
    }
    previous: dict = {}
    for call in sorted(calls, key=lambda c: c["seq"]):
        if call_kind(call) != "agent":
            continue
        context = call.get("context") or {}
        run = (context.get("thread"), context.get("rep"), context.get("sample"))
        earlier = previous.get(run)
        previous[run] = call
        if earlier is None:
            continue
        same_turn = (earlier.get("context") or {}).get("turn") == context.get("turn")
        bucket = out["within_turn" if same_turn else "across_turns"]
        top_same = all(
            earlier.get(k) == call.get(k) for k in ("model", "think", "tools_hash")
        ) and window(earlier) == window(call)
        shared = 0
        for a, b in zip(earlier["message_hashes"], call["message_hashes"]):
            if a != b:
                break
            shared += 1
        bucket["pairs"] += 1
        bucket["top_changed"] += not top_same
        bucket["extends"] += top_same and shared == earlier["n_messages"]
        bucket["shared_messages"].append(
            round(shared / earlier["n_messages"], 3) if earlier["n_messages"] else 0.0
        )
    for bucket in out.values():
        shares = bucket.pop("shared_messages")
        bucket["median_share_of_earlier_request_kept"] = (
            round(statistics.median(shares), 3) if shares else None
        )
    return out


def _busy_after_done(turns: list[dict]) -> dict:
    """How often, and how long, the backend kept working after a turn's answer was
    complete: a message sent in that time would have waited. Counted over the turns
    whose driver measures it."""
    measured = [
        t["busy_after_done_s"] for t in turns if t.get("busy_after_done_s") is not None
    ]
    busy = sorted(s for s in measured if s > BUSY_AFTER_DONE_S)
    return {
        "turns_measured": len(measured),
        "turns_over_threshold": len(busy),
        "threshold_s": BUSY_AFTER_DONE_S,
        "median_s": round(statistics.median(busy), 3) if busy else None,
        "max_s": round(busy[-1], 3) if busy else None,
    }


def summarise_health(
    turns: list[dict], calls: list[dict], *, driver: str | None = None
) -> dict:
    """Was the run itself healthy? Reloads and setting changes (on ollama a different
    window size or a different `shift` restarted the model), how often a request
    extended the one before it, how much of each prompt was reused, where the two
    boundaries disagree, and how long the backend stayed busy after an answer. `driver`
    as in `derive_turn`."""
    by_purpose = reads_purpose(driver)

    def kind_of(call: dict) -> str:  # the run's one rule, for every count below
        return call_kind(call, by_purpose=by_purpose)

    ordered = sorted(calls, key=lambda c: c["seq"])
    chat = [c for c in ordered if kind_of(c) in CHAT_KINDS]
    changes = {"num_ctx": 0, "shift": 0}
    last: dict = {}
    for call in chat:
        seen = last.setdefault(call.get("model"), {})
        for setting, value in (("num_ctx", window(call)), ("shift", call.get("shift"))):
            if value is None:
                continue
            if setting in seen and seen[setting] != value:
                changes[setting] += 1
            seen[setting] = value
    loads = [
        {
            "model": c.get("model"),
            "kind": kind_of(c),
            "load_s": round(_seconds(c["load_duration"]), 3),
            "context": c.get("context"),
        }
        for c in ordered
        if _seconds(c.get("load_duration")) >= LOAD_THRESHOLD_S
    ]
    prompt = sum(c["prompt_eval_count"] or 0 for c in chat)
    counted = [(c["prompt_eval_count"], reused_tokens(c)) for c in chat]
    counted = [(p, r) for p, r in counted if p is not None and r is not None]
    options = Counter(
        (
            kind_of(c),
            c.get("model"),
            c.get("think"),
            tuple(sorted((c.get("options") or {}).items())),
            c.get("truncate"),
            c.get("shift"),
        )
        for c in chat
    )
    return {
        "calls": dict(Counter(kind_of(c) for c in ordered)),
        "model_loads_on_the_wire": loads,
        "window_size_changes": changes["num_ctx"],
        "shift_setting_changes": changes["shift"],
        "window_sizes_seen": sorted({w for c in chat if (w := window(c))}),
        "options_seen": [
            {
                "kind": kind,
                "model": model,
                "think": think,
                "options": dict(opts),
                "truncate": truncate,
                "shift": shift,
                "calls": n,
            }
            for (kind, model, think, opts, truncate, shift), n in options.most_common()
        ],
        "prefix_stability": prefix_stability(ordered),
        "prompt_tokens": {
            "sent": prompt,
            "calls_with_reuse_known": len(counted),
            "of_those_sent": sum(p for p, _ in counted),
            "of_those_reused": sum(r for _, r in counted),
            "reused_share": round(
                sum(r for _, r in counted) / sum(p for p, _ in counted), 3
            )
            if counted and sum(p for p, _ in counted)
            else None,
            "source": "server response"
            if any(c.get("prompt_eval_cached_count") is not None for c in chat)
            else "server log"
            if counted
            else None,
        },
        "refused_overflows": sum(
            c.get("status") == 400 and c.get("error_type") == OVERFLOW_ERROR
            for c in ordered
        ),
        "calls_with_error_status": sum((c.get("status") or 0) >= 400 for c in ordered),
        "upstream_errors": sum(bool(c.get("upstream_error")) for c in ordered),
        "caller_disconnects": sum(bool(c.get("client_disconnected")) for c in ordered),
        "classifier_prompt_templates": len(
            {c.get("head_hash") for c in chat if kind_of(c) == "classifier"}
        ),
        "unexpected_write_requests": sum(t["unexpected_write_request"] for t in turns),
        "turns_behind_another_program": [
            {"thread": t["thread"], "rep": t["rep"], "turn": t["turn"]}
            for t in turns
            if "other_program" in t["cold_reasons"]
        ],
        "turns_where_wire_and_surface_tools_differ": sum(
            Counter(t["wire_tools"]) != Counter(_surface_tool_activity(t))
            for t in turns
            if not t["model_free"]
        ),
        "busy_after_done": _busy_after_done(turns),
    }


def _surface_tool_activity(turn: dict) -> list[str]:
    """Every tool the surface saw the backend reach for: its tool calls, plus a write it
    asked about that never showed up as a tool call (a backend may report a declined
    write only as the approval request)."""
    unseen = [n for n in turn["writes_asked"] if n not in turn["surface_tools"]]
    return turn["surface_tools"] + unseen
