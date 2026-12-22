"""The run's two outputs: results.json (everything) and report.md (what to read).

report.md has two parts the lead asked for by name:
  (a) the requirement rows as `value [interval], n`, ready to paste into a scoreboard;
  (b) every failing turn with thread, turn number, repetition, what failed and the first
      200 characters of the reply, so a failure can be traced back to the conversation.
The rest (timing detail, follow-through by position, right look-up answers against
follow-through, run health, the tap's own overhead, the classifier's agreement with the
labelled diagnosis outputs) is there to explain a row.
"""

import json
from pathlib import Path

RESULTS_FILE = "results.json"
REPORT_FILE = "report.md"


def compact_result(result: dict) -> dict:
    """A turn result for storage: the answer once, and every event except the answer's
    pieces, which are kept as arrival times only."""
    return {
        **{k: v for k, v in result.items() if k != "events"},
        "delta_times": [e["t"] for e in result["events"] if e["kind"] == "delta"],
        "events": [e for e in result["events"] if e["kind"] != "delta"],
    }


def write(out: Path, results: dict) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    results_path, report_path = out / RESULTS_FILE, out / REPORT_FILE
    results_path.write_text(
        json.dumps(results, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    report_path.write_text(render(results), encoding="utf-8")
    return results_path, report_path


# ------------------------------------ formatting ------------------------------------
def seconds(dist: dict, key: str) -> str:
    """`3.21 s [2.80, 3.95]` — a quantile with its interval."""
    if not dist.get("n"):
        return "—"
    interval = dist.get(f"{key}_ci")
    shown = f"[{interval[0]:.2f}, {interval[1]:.2f}]" if interval else "[n too small]"
    return f"{dist[key]:.2f} s {shown}"


def _seconds_or_dash(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f} s"


def share(p: dict) -> str:
    """`5/41 = 12.2% [5.3%, 25.5%]`; a zero count shows its one-sided upper bound."""
    if not p["n"]:
        return "— (no samples)"
    text = f"{p['k']}/{p['n']} = {p['p']:.1%}"
    if "upper_bound" in p:
        return f"{text} (95% upper bound {p['upper_bound']:.1%})"
    return f"{text} [{p['ci'][0]:.1%}, {p['ci'][1]:.1%}]"


def _cell(text) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def table(header: list[str], rows: list[list]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return [*lines, ""]


def bullet(*parts) -> str:
    return "- " + "".join(str(part) for part in parts)


def _counts(mapping: dict) -> str:
    return ", ".join(f"{key} {value}" for key, value in mapping.items()) or "none"


def _percent(value) -> str:
    return "—" if value is None else f"{value:.1%}"


def requirement_rows(summary: dict) -> list[list]:
    """The scoreboard rows: requirement, measure, value [interval], n."""
    r1, r2, r3 = summary["r1"], summary["r2"], summary["r3"]
    warm = r1["warm"]["first_signal_s"]
    head, scope = r3["headline"], r3["scope"]
    turns = head["turns"]
    # a results file read as it was stored before this row existed has no such summary
    r6 = summary.get("r6")
    answers = (
        [
            [
                "R6",
                "Look-up answers that are right (scripted reads)",
                share(r6["right"]),
                r6["n"],
            ]
        ]
        if r6
        else []
    )
    return [
        [
            "R1",
            "First response signal, warm: median",
            seconds(warm, "median"),
            warm["n"],
        ],
        [
            "R1",
            "First response signal, warm: 90th percentile",
            seconds(warm, "p90"),
            warm["n"],
        ],
        ["R2", "Follow-through failures, all kinds", share(r2["failures"]), r2["n"]],
        [
            "R2",
            "of which announce-and-stop, invented or false done",
            share(r2["announce_or_invented"]),
            r2["n"],
        ],
        [
            "R3",
            f"Turns with a silent drop ({scope})",
            f"{head['silent_drop_turns']}/{turns}",
            turns,
        ],
        [
            "R3",
            f"Turns with a cut-off answer ({scope})",
            f"{head['cut_off_turns']}/{turns}",
            turns,
        ],
        [
            "R3",
            f"Turns with a refused overflow ({scope})",
            f"{head['overflow_refused_turns']}/{turns}",
            turns,
        ],
        [
            "R3",
            f"Early facts recalled on probes ({scope})",
            share(head["probe_recall"]),
            head["probe_recall"]["n"],
        ],
        *answers,
    ]


def failures(turns: list[dict]) -> list[list]:
    """One row per failing turn: thread, turn, repetition, what failed, reply head."""
    rows = []
    for turn in turns:
        derived = turn["derived"]
        what = []
        if derived["r2_class"] not in (None, "acted"):
            what.append(derived["r2_class"])
        what += [f"silent_drop:{reason}" for reason in derived["silent_drop"]]
        what += [f"cut_off:{reason}" for reason in derived["cut_off"]]
        if derived["overflow_refused"]:
            what.append("overflow_refused")
        what += [
            f"probe_missed:{probe['fact']}"
            for probe in derived["probes"]
            if not probe["recalled"]
        ]
        if derived["think_tag_leak"]:
            what.append("think_tag_leak")
        if derived.get("answer_right") is False:
            what.append("wrong_answer")
        if what:
            rows.append(
                [
                    derived["thread"],
                    derived["turn"],
                    derived["rep"] + 1,
                    ", ".join(what),
                    derived["answer_head"],
                ]
            )
    return rows


# ------------------------------------ the report ------------------------------------
def _model_server(facts: dict) -> list[str]:
    if "engine" in facts:
        return [
            f"Model: `{facts['model']}` from `{facts['file']}`, engine version ",
            f"{facts['engine'] or 'unknown'}, run with `{' '.join(facts['flags'])}`",
        ]
    # a run stored from ollama
    models = ", ".join(
        f"`{name}` ({(digest or '?')[:12]})"
        for name, digest in facts.get("models", {}).items()
    )
    return [
        f"Model server: {facts.get('url')} version {facts.get('version')}; ",
        f"models on the wire: {models or 'none'}",
    ]


def _header(results: dict) -> list[str]:
    manifest = results["manifest"]
    git, server, seed = manifest["git"], manifest["model_server"], manifest["seed"]
    threads = ", ".join(f"`{t['id']}`" for t in manifest["threads"])
    dirty = " (uncommitted changes)" if git.get("dirty") else ""
    minutes = manifest["duration_s"] / 60
    # A run stored before the switch could be held was made with it on auto.
    thinking = manifest.get("thinking", "auto")
    lines = [
        f"# Replay run {manifest['run_id']}",
        "",
        bullet(
            f"Tier `{manifest['tier']}`, driver `{manifest['driver']}`, ",
            f"thinking `{thinking}`, ",
            f"{len(manifest['threads'])} thread(s) x {manifest['reps']} repetition(s): ",
            threads,
        ),
        bullet(f"Code: `{(git.get('commit') or '?')[:12]}`{dirty}"),
        bullet(*_model_server(server)),
        bullet(f"Seed: `{seed['name']}` manifest `{seed['manifest_sha256'][:12]}`"),
        bullet(
            f"Started {manifest['started']}, ended {manifest['ended']} ",
            f"({minutes:.1f} min)",
        ),
    ]
    corrected = manifest.get("labels_corrected_since_run")
    if corrected:
        lines.append(
            bullet(
                f"Graded with {corrected} label(s) corrected after the run; the label ",
                "each of those turns was run with is kept in the results",
            )
        )
    expected = manifest.get("answers_expected_since_run")
    if expected:
        lines.append(
            bullet(
                f"Look-up answers (R6) graded against {expected} expected answer(s) ",
                "written after the run",
            )
        )
    lines.append("")
    if results.get("problems"):
        lines += ["**Problems during the run**", ""]
        lines += [bullet(problem) for problem in results["problems"]]
        lines.append("")
    return lines


def _r1(r1: dict) -> list[str]:
    rows = []
    for name, key in (
        ("First response signal", "first_signal_s"),
        ("First answer token", "first_answer_token_s"),
        ("Whole turn", "turn_total_s"),
        ("Wire: first model token", "wire_first_model_token_s"),
    ):
        for state in ("warm", "cold"):
            dist = r1[state][key]
            worst = f"{dist['max']:.2f} s" if dist.get("n") else "—"
            rows.append(
                [
                    name,
                    state,
                    dist.get("n", 0),
                    seconds(dist, "median"),
                    seconds(dist, "p90"),
                    worst,
                ]
            )
    within = "; ".join(
        f"{limit} {share(p)}" for limit, p in r1["warm_within_target"].items()
    )
    return [
        "## R1 — how fast it responds",
        "",
        *table(["Measure", "Turns", "n", "Median", "90th percentile", "Worst"], rows),
        bullet("Warm turns within target: ", within),
        bullet("What the first signal was (warm): ", _counts(r1["warm_signal_kinds"])),
        bullet("Why a turn was cold: ", _counts(r1["cold_reasons"])),
        bullet("Model calls per turn: ", _counts(r1["calls_per_turn"])),
        bullet(
            "Model time by kind of call (s): ", _counts(r1["model_seconds_by_kind"])
        ),
        bullet(
            "Share of chat-model time spent in classifier calls: ",
            _percent(r1["classifier_share_of_model_time"]),
        ),
        "",
    ]


def _r2(r2: dict) -> list[str]:
    return [
        "## R2 — does it do what it says",
        "",
        *table(["Outcome", "Turns"], [[name, n] for name, n in r2["classes"].items()]),
        *table(
            ["Position in the thread", "Failures"],
            [[where, share(p)] for where, p in r2["by_position"].items()],
        ),
        *table(
            ["Thinking on the turn", "Failures"],
            [[level, share(p)] for level, p in r2["by_thinking"].items()],
        ),
        *table(
            ["Thread", "Failures"],
            [[name, share(p)] for name, p in r2["by_thread"].items()],
        ),
        bullet("Approved writes that ran: ", share(r2["approved_writes_executed"])),
        bullet(
            "Denied writes that were at least proposed: ",
            share(r2["denied_writes_requested"]),
        ),
        bullet(
            "Proposed writes carrying what was asked: ",
            share(r2["write_arguments_as_asked"]),
        ),
        bullet(
            "Of the turns that acted, those using a tool the label accepts: ",
            share(r2["acting_turns_using_an_acceptable_tool"]),
        ),
        bullet(
            "Needs-tool turns answered without the model: ",
            r2["answered_without_the_model"],
        ),
        bullet(
            "Tool calls on turns that need none: ",
            share(r2["tool_calls_on_turns_that_need_none"]),
        ),
        "",
    ]


def _r3(r3: dict) -> list[str]:
    header = [
        "Thread",
        "Rep",
        "Turns",
        "Silent drop",
        "Cut off",
        "Refused overflow",
        "Compactions",
        "Think-tag leaks",
        "Probe recall",
    ]
    rows = [
        [
            run["thread"],
            run["rep"] + 1,
            run["turns"],
            run["silent_drop_turns"],
            run["cut_off_turns"],
            run["overflow_refused_turns"],
            run["compaction_turns"],
            run["think_tag_leak_turns"],
            share(run["probe_recall"]),
        ]
        for run in r3["per_run"]
    ]
    return [
        "## R3 — does it hold the conversation",
        "",
        *table(header, rows),
        bullet(
            "Thread runs with no silent drop, cut-off or refused overflow ",
            f"({r3['scope']}): ",
            share(r3["runs_without_drop_or_cut_off"]),
        ),
        "",
    ]


def _r6(r6: dict | None) -> list[str]:
    if r6 is None:  # stored before this row existed, and not graded again
        return []
    lines = ["## R6 — is the look-up answer right", ""]
    if not r6["n"]:
        return [*lines, "No turn of this run has an expected answer to grade.", ""]

    def right_and_wrong(p: dict) -> list:
        return [p["n"], p["k"], p["n"] - p["k"], share(p)]

    return [
        *lines,
        bullet(
            "Graded: the read turns whose label says what a right answer states ",
            f"(`answer_match`): {r6['n']}. Right: ",
            share(r6["right"]),
        ),
        bullet(
            "Of the turns follow-through counts as acted, those with a right answer: ",
            share(r6["acted_with_a_right_answer"]),
        ),
        "",
        *table(
            [
                "Follow-through outcome",
                "Turns",
                "Right answer",
                "Wrong or missing",
                "Share right",
            ],
            [
                [name, *right_and_wrong(p)]
                for name, p in r6["by_follow_through"].items()
            ],
        ),
        *table(
            ["Tool use on the turn", "Right answers"],
            [[name, share(p)] for name, p in r6["by_tool_use"].items()],
        ),
        *table(
            ["Position in the thread", "Right answers"],
            [[where, share(p)] for where, p in r6["by_position"].items()],
        ),
        *table(
            ["Thread", "Right answers"],
            [[name, share(p)] for name, p in r6["by_thread"].items()],
        ),
    ]


def _health(summary: dict) -> list[str]:
    health = summary["health"]
    tokens, stability = health["prompt_tokens"], health["prefix_stability"]
    within, across = stability["within_turn"], stability["across_turns"]
    loads = ", ".join(
        f"{load['model']} {load['load_s']:.1f} s"
        for load in health["model_loads_on_the_wire"]
    )
    lines = [
        "## Run health",
        "",
        bullet("Calls on the wire: ", _counts(health["calls"])),
        bullet(
            f"Model loads seen on the wire: {len(health['model_loads_on_the_wire'])}",
            f" ({loads})" if loads else "",
        ),
        bullet(
            f"Window sizes seen: {health['window_sizes_seen']}; ",
            f"changes of window size: {health['window_size_changes']}; ",
            f"changes of `shift`: {health['shift_setting_changes']}",
        ),
        bullet(
            "A later request extends the earlier one exactly: ",
            f"within a turn {within['extends']}/{within['pairs']}, ",
            f"across turns {across['extends']}/{across['pairs']} ",
            f"(top of the request changed in {across['top_changed']})",
        ),
        bullet(
            f"Prompt tokens sent {tokens['sent']}; reused {tokens['of_those_reused']} ",
            f"of {tokens['of_those_sent']} where known ",
            f"({_percent(tokens['reused_share'])}, source: {tokens['source']})",
        ),
        bullet(
            f"Refused overflows: {health['refused_overflows']}; ",
            f"calls with an error status: {health['calls_with_error_status']}; ",
            f"upstream errors: {health['upstream_errors']}; ",
            f"caller disconnects: {health['caller_disconnects']}",
        ),
        bullet(
            "Turns where the wire and the surface disagree about tool calls: ",
            f"{health['turns_where_wire_and_surface_tools_differ']}; ",
            f"unexpected write requests: {health['unexpected_write_requests']}",
        ),
        bullet(
            "Network attempts blocked by the guard: ",
            summary["blocked_network"] or "none",
        ),
    ]
    # only a driver that measures it (the new loop's) gives turns this figure
    busy = health.get("busy_after_done") or {}
    if busy.get("turns_measured"):
        lines.append(
            bullet(
                "Background work after the answer was complete: ",
                f"{busy['turns_over_threshold']} of {busy['turns_measured']} turns, ",
                f"median {_seconds_or_dash(busy['median_s'])}, ",
                f"longest {_seconds_or_dash(busy['max_s'])} ",
                "(a message sent during it would have waited).",
            )
        )
    # only a run stored from ollama read the server's log
    log = summary.get("server_log")
    if log and log.get("available"):
        # the first run on record stored this breakdown by window size only
        starts = log.get("server_starts_by_model_and_window")
        if starts is None:
            starts = log.get("server_starts_by_window", {})
        lines.append(
            bullet(
                f"Server log: {log['server_starts_all_clients']} model start(s) while ",
                "the run was going (all clients; by model file and window size ",
                f"{starts}); ",
                f"{log['requests_matched_to_this_run']} of our calls matched; of those ",
                f"{log['ours_forced_full_reread']} forced a full re-read and ",
                f"{log['ours_truncated']} hit the window",
            )
        )
        # runs stored before other programs' requests were counted carry no such figure
        if log.get("others_between_ours") is not None:
            behind = health.get("turns_behind_another_program", [])
            where = ", ".join(
                f"{t['thread']} r{t['rep'] + 1} t{t['turn']:02d}" for t in behind
            )
            lines.append(
                bullet(
                    "Another program's requests on the model server in between ours: ",
                    f"{log['others_between_ours']}, just before ",
                    f"{log['ours_after_others']} of our calls; turns set aside as cold ",
                    f"for it: {len(behind)}",
                    f" ({where})" if where else "",
                )
            )
    elif log:
        lines.append(bullet(f"Server log: not used ({log.get('reason')})"))
    return [*lines, ""]


def _overhead(overhead: dict | None) -> list[str]:
    lines = ["## The wire tap's own overhead", ""]
    if not overhead or not overhead.get("probes"):
        reason = (overhead or {}).get("skipped", "not requested")
        return [*lines, f"Not measured ({reason}).", ""]
    rows = [
        [
            name,
            f"{probe['direct_ms']:.2f}",
            f"{probe['tapped_ms']:.2f}",
            f"{probe['overhead_ms']:+.2f}",
            probe["n"],
        ]
        for name, probe in overhead["probes"].items()
    ]
    header = [
        "Request",
        "Direct, median ms",
        "Through the tap, median ms",
        "Overhead ms",
        "n each",
    ]
    lines += table(header, rows)
    if overhead.get("skipped"):
        lines += [f"Incomplete ({overhead['skipped']}).", ""]
    return lines


def _agreement(agreement: dict | None) -> list[str]:
    lines = ["## Reply classifier against the labelled diagnosis outputs", ""]
    if not agreement:
        return [
            *lines,
            "Not run (the labelled outputs were not found under the data root).",
            "",
        ]
    return [
        *lines,
        bullet(
            f"Agreement: {agreement['agreed']}/{agreement['scored']} scored rows; ",
            "on replies with no tool call ",
            f"{agreement['no_call_agreed']}/{agreement['no_call_scored']} ",
            f"({agreement['rows']} rows read)",
        ),
        bullet(
            "Rows with no counterpart class, and how they were classified: ",
            agreement["unscored"] or "none",
        ),
        "",
    ]


def render(results: dict) -> str:
    summary = results["summary"]
    failing = failures(results["turns"])
    lines = [
        *_header(results),
        "## Requirement rows",
        "",
        *table(
            ["#", "Measure", "Value [95% interval]", "n"], requirement_rows(summary)
        ),
        *_r1(summary["r1"]),
        *_r2(summary["r2"]),
        *_r3(summary["r3"]),
        *_r6(summary.get("r6")),
        *_health(summary),
        *_overhead(summary.get("tap_overhead")),
        *_agreement(summary.get("classifier_agreement")),
        f"## Failing turns ({len(failing)})",
        "",
    ]
    if failing:
        header = [
            "Thread",
            "Turn",
            "Rep",
            "What failed",
            "Reply (first 200 characters)",
        ]
        lines += table(header, failing)
    else:
        lines += ["None.", ""]
    return "\n".join(lines)
