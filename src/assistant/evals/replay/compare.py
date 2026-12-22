"""Before against after, from stored runs, with the noise between repeats counted.

    uv run evals --replay --compare BEFORE[,BEFORE...] AFTER[,AFTER...]

Each side is one or more finished run folders that played the same threads. No model is
called: every run is graded again in memory with the graders as they are now, so the
two sides are always held to the same rules.

The turns of one conversation are not independent tries. They share a history, so one
early reply moves every later turn. The unit that can honestly be compared is the
CONVERSATION RUN (one thread played once), and everything here redraws or relabels whole
conversation runs, never single turns:

  difference    after minus before, each side pooled over all its conversation runs
  interval      95% bootstrap: conversation runs are redrawn within each thread and side
  p             relabelling. If the change did nothing, which side a conversation run
                belongs to is arbitrary, so the labels are shuffled within each thread
                many times; p is the share of shuffles whose difference is at least as
                large as the one observed. A small p is hard to get by chance
  each run      the same measure for every stored run on its own. Repeats of one side
                differ by chance alone: that spread is the noise a real change must beat

A row can only be as strong as the conversation runs behind it. With two against two the
smallest p there is, is one in three: such a row shows the size of a change, not proof.
"""

import hashlib
import json
import random
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from . import report, suite
from .metrics import R2_STRICT, percentile

SHUFFLES = 10_000
REDRAWS = 2_000
SEED = 20261130
SHOWN_BELOW = 0.05  # the usual bar for calling a difference real


class CompareError(ValueError):
    """The two sides cannot be compared."""


class Conversation(NamedTuple):
    thread: str
    run: str  # the run folder it came from
    rep: int
    turns: tuple  # the graded record of each scripted turn, in order
    long: bool  # a thread the context-holding requirement is stated on


class Measure(NamedTuple):
    row: str
    name: str
    values: Callable[[Conversation], list[float]]  # one number per turn that counts
    reduce: Callable[[list[float]], float]  # how a side's numbers become one
    unit: str  # "share" (of turns, shown in points) or "s"


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _median(values: list[float]) -> float:
    return percentile(values, 0.5)


def _p90(values: list[float]) -> float:
    return percentile(values, 0.9)


def _warm_first_response(c: Conversation) -> list[float]:
    return [
        t["t_first_signal"]
        for t in c.turns
        if t["warm"] and t["t_first_signal"] is not None
    ]


def _sampled(c: Conversation) -> list[dict]:
    return [t for t in c.turns if t["r2_class"] is not None]


def _failed(c: Conversation) -> list[float]:
    return [float(t["r2_class"] != "acted") for t in _sampled(c)]


def _strict(c: Conversation) -> list[float]:
    return [float(t["r2_class"] in R2_STRICT) for t in _sampled(c)]


def _long(flag: str) -> Callable[[Conversation], list[float]]:
    return lambda c: [float(bool(t[flag])) for t in c.turns] if c.long else []


def _recalled(c: Conversation) -> list[float]:
    if not c.long:
        return []
    return [float(p["recalled"]) for t in c.turns for p in t["probes"]]


def _right(c: Conversation) -> list[float]:
    """One number per turn whose label says what a right answer states."""
    return [float(t["answer_right"]) for t in c.turns if t["answer_right"] is not None]


# The same rows, in the same words, as a run's own report (report.requirement_rows).
MEASURES = (
    Measure(
        "R1", "First response signal, warm: median", _warm_first_response, _median, "s"
    ),
    Measure(
        "R1",
        "First response signal, warm: 90th percentile",
        _warm_first_response,
        _p90,
        "s",
    ),
    Measure("R2", "Follow-through failures, all kinds", _failed, _mean, "share"),
    Measure(
        "R2",
        "of which announce-and-stop, invented or false done",
        _strict,
        _mean,
        "share",
    ),
    Measure(
        "R3",
        "Turns with a silent drop (long thread)",
        _long("silent_drop"),
        _mean,
        "share",
    ),
    Measure(
        "R3",
        "Turns with a cut-off answer (long thread)",
        _long("cut_off"),
        _mean,
        "share",
    ),
    Measure(
        "R3",
        "Turns with a refused overflow (long thread)",
        _long("overflow_refused"),
        _mean,
        "share",
    ),
    Measure(
        "R3",
        "Early facts recalled on probes (long thread)",
        _recalled,
        _mean,
        "share",
    ),
    Measure(
        "R6",
        "Look-up answers that are right (scripted reads)",
        _right,
        _mean,
        "share",
    ),
)


# ------------------------------------ the numbers ------------------------------------
# A side, for one measure: thread -> one list of numbers per conversation run.
Side = dict[str, list[list[float]]]


def _side(measure: Measure, conversations: list[Conversation]) -> Side:
    side: Side = defaultdict(list)
    for conversation in conversations:
        values = measure.values(conversation)
        if values:  # a conversation run with nothing to count is not evidence
            side[conversation.thread].append(values)
    return dict(side)


def _value(measure: Measure, runs: list[list[float]]) -> float | None:
    flat = [v for values in runs for v in values]
    return measure.reduce(flat) if flat else None


def _difference(
    measure: Measure, before: list[list[float]], after: list[list[float]]
) -> float | None:
    b, a = _value(measure, before), _value(measure, after)
    return None if a is None or b is None else a - b


def _all(side: Side) -> list[list[float]]:
    return [values for thread in sorted(side) for values in side[thread]]


def relabel(measure: Measure, before: Side, after: Side, observed: float) -> dict:
    """Shuffle which side each conversation run is on, within its thread, keeping each
    side's number of runs per thread. Returns p (the share of shuffles with a difference
    at least as large as `observed`, either way) and the spread of the difference when
    the labels mean nothing."""
    rng = random.Random(SEED)
    threads = sorted(set(before) | set(after))
    differences = []
    for _ in range(SHUFFLES):
        b: list[list[float]] = []
        a: list[list[float]] = []
        for thread in threads:
            pool = before.get(thread, []) + after.get(thread, [])
            order = rng.sample(pool, len(pool))
            cut = len(after.get(thread, []))
            a += order[:cut]
            b += order[cut:]
        difference = _difference(measure, b, a)
        if difference is not None:
            differences.append(difference)
    if not differences:
        return {"p": None, "spread": None}
    as_large = sum(abs(d) >= abs(observed) - 1e-12 for d in differences)
    mean = _mean(differences)
    spread = _mean([(d - mean) ** 2 for d in differences]) ** 0.5
    # the observed labelling is itself one of the possible ones, hence the +1
    return {"p": (as_large + 1) / (len(differences) + 1), "spread": spread}


def interval(measure: Measure, before: Side, after: Side) -> list[float] | None:
    """A 95% interval for the difference: redraw the conversation runs of each thread on
    each side, with replacement, many times. None when a side has no thread played more
    than once: there is then nothing to redraw from."""
    if not all(
        any(len(runs) > 1 for runs in side.values()) for side in (before, after)
    ):
        return None
    rng = random.Random(SEED)

    def redraw(side: Side) -> list[list[float]]:
        return [rng.choice(side[t]) for t in sorted(side) for _ in side[t]]

    differences = sorted(
        d
        for d in (
            _difference(measure, redraw(before), redraw(after)) for _ in range(REDRAWS)
        )
        if d is not None
    )
    if not differences:
        return None
    return [percentile(differences, 0.025), percentile(differences, 0.975)]


def compare(before: list[Conversation], after: list[Conversation]) -> list[dict]:
    """One row per requirement measure: each side's value, the difference with its
    interval, p, and the measure for every stored run on its own."""
    if {c.thread for c in before} != {c.thread for c in after}:
        raise CompareError(
            "the two sides played different threads: "
            f"{sorted({c.thread for c in before} ^ {c.thread for c in after})}"
        )
    rows = []
    for measure in MEASURES:
        b, a = _side(measure, before), _side(measure, after)
        observed = _difference(measure, _all(b), _all(a))
        row = {
            "row": measure.row,
            "name": measure.name,
            "unit": measure.unit,
            "before": _summary(measure, _all(b)),
            "after": _summary(measure, _all(a)),
            "difference": observed,
            "interval": None,
            "p": None,
            "spread": None,
            "conversation_runs": [len(_all(b)), len(_all(a))],
            "each_run": [
                _each_run(measure, before),
                _each_run(measure, after),
            ],
        }
        if observed is not None:
            row["interval"] = interval(measure, b, a)
            row.update(relabel(measure, b, a, observed))
        rows.append(row)
    return rows


def _summary(measure: Measure, runs: list[list[float]]) -> dict | None:
    flat = [v for values in runs for v in values]
    if not flat:
        return None
    out = {"value": measure.reduce(flat), "n": len(flat)}
    if measure.unit == "share":
        out["k"] = round(sum(flat))
    return out


def _each_run(measure: Measure, conversations: list[Conversation]) -> list[dict]:
    by_run: dict = defaultdict(list)
    for conversation in conversations:
        by_run[conversation.run].append(conversation)
    return [
        {"run": run, "summary": _summary(measure, _all(_side(measure, group)))}
        for run, group in sorted(by_run.items())
    ]


# ------------------------------------ stored runs ------------------------------------
def load_run(folder: Path) -> tuple[dict, list[Conversation]]:
    """A finished run's manifest and its conversation runs, graded again in memory."""
    path = folder / report.RESULTS_FILE
    if not path.is_file():
        raise CompareError(f"no {report.RESULTS_FILE} in {folder}")
    results = suite.regrade(json.loads(path.read_text(encoding="utf-8")))
    manifest = {**results["manifest"], "scripts": _scripts(results["turns"])}
    threads = {t["id"] for t in manifest["threads"]}
    # as in a run's own report: the long threads, or every thread when none is tagged
    long = {t["id"] for t in manifest["threads"] if "r3" in t["tags"]} or threads
    by_run: dict = defaultdict(list)
    for turn in results["turns"]:
        graded = turn["derived"]
        if graded["kind"] == "thread":
            by_run[(graded["thread"], graded["rep"])].append(graded)
    conversations = [
        Conversation(
            thread,
            manifest["run_id"],
            rep,
            tuple(sorted(turns, key=lambda t: t["turn"])),
            thread in long,
        )
        for (thread, rep), turns in sorted(by_run.items())
    ]
    return manifest, conversations


def _fingerprint(value) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _scripts(turns: list[dict]) -> dict:
    """A fingerprint, per thread, of the script it was played from: the user turns in
    order and the approval given on each. Two runs are the same test only where these
    match. (The labels are not part of it: they are the answer key, applied afresh
    every time a run is graded.)"""
    played: dict = defaultdict(list)
    for turn in sorted(turns, key=lambda t: t["derived"]["turn"]):
        graded = turn["derived"]
        if graded["kind"] == "thread":
            given = suite.approval_given(turn.get("label_as_run") or turn["label"])
            played[(graded["thread"], graded["rep"])].append([turn["user"], given])
    by_thread: dict = defaultdict(set)
    for (thread, _), script in played.items():
        by_thread[thread].add(_fingerprint(script))
    return {thread: "/".join(sorted(prints)) for thread, prints in by_thread.items()}


def _facts(manifest: dict) -> dict:
    """What a run was made with, as short strings."""
    server = manifest.get("model_server") or {}
    if "engine" in server:
        version = " ".join([str(server["engine"]), *server["flags"]])
        models = f"{server['model']} {server['file']}"
    else:  # a run stored from ollama
        version = str(server.get("version"))
        models = ", ".join(
            f"{name} {(digest or '?')[:12]}"
            for name, digest in sorted((server.get("models") or {}).items())
        )
    git = manifest.get("git") or {}
    dirty = " + uncommitted changes" if git.get("dirty") else ""
    return {
        "code": f"{(git.get('commit') or '?')[:12]}{dirty}",
        "thinking": manifest.get("thinking", "auto"),
        "driver": manifest.get("driver", "?"),
        "seed": ((manifest.get("seed") or {}).get("manifest_sha256") or "?")[:12],
        "model server": version,
        "models": models or "?",
        "threads": ", ".join(sorted(t["id"] for t in manifest["threads"])),
        # one fingerprint for all the scripts; a hand-made manifest may carry none
        "scripts": _fingerprint(manifest["scripts"]) if "scripts" in manifest else "?",
        "repetitions": str(manifest.get("reps")),
    }


def sides(before: list[dict], after: list[dict]) -> dict:
    """What the two sides were made with: which facts are the same on both, and which
    differ. A before/after means something when exactly the intended fact differs."""
    facts_before = [_facts(m) for m in before]
    facts_after = [_facts(m) for m in after]
    same, differs = {}, {}
    for key in facts_before[0]:
        b = sorted({f[key] for f in facts_before})
        a = sorted({f[key] for f in facts_after})
        if a == b and len(a) == 1:
            same[key] = a[0]
        else:
            differs[key] = [b, a]
    return {
        "runs": [
            [{"run": m["run_id"], **_facts(m)} for m in before],
            [{"run": m["run_id"], **_facts(m)} for m in after],
        ],
        "same": same,
        "differs": differs,
        "threads_with_other_scripts": _other_scripts([*before, *after]),
    }


def _other_scripts(manifests: list[dict]) -> list[str]:
    """The threads that were not played from one and the same script in every run."""
    seen: dict = defaultdict(set)
    for manifest in manifests:
        for thread, fingerprint in (manifest.get("scripts") or {}).items():
            seen[thread].add(fingerprint)
    return sorted(thread for thread, prints in seen.items() if len(prints) > 1)


def compare_runs(before: list[Path], after: list[Path]) -> dict:
    """Load both sides and compare them. Returns {"sides": ..., "rows": ...}."""
    if not before or not after:
        raise CompareError("each side needs at least one run folder")
    loaded_before = [load_run(folder) for folder in before]
    loaded_after = [load_run(folder) for folder in after]
    return {
        "sides": sides([m for m, _ in loaded_before], [m for m, _ in loaded_after]),
        "rows": compare(
            [c for _, conversations in loaded_before for c in conversations],
            [c for _, conversations in loaded_after for c in conversations],
        ),
    }


# ------------------------------------ the page ------------------------------------
def _show(unit: str, summary: dict | None) -> str:
    if summary is None:
        return "—"
    if unit == "share":
        # rounded as a run's own report rounds it, so the two pages never disagree
        return f"{summary['k']}/{summary['n']} = {round(summary['value'], 4):.1%}"
    return f"{summary['value']:.2f} s (n={summary['n']})"


def _signed(unit: str, value: float) -> str:
    return f"{100 * value:+.1f}" if unit == "share" else f"{value:+.2f}"


def _show_difference(row: dict) -> str:
    if row["difference"] is None:
        return "—"
    unit = row["unit"]
    word = "points" if unit == "share" else "s"
    text = f"{_signed(unit, row['difference'])} {word}"
    if row["interval"]:
        low, high = row["interval"]
        text += f" [{_signed(unit, low)}, {_signed(unit, high)}]"
    return text


def _show_p(row: dict) -> str:
    if row["p"] is None:
        return "—"
    verdict = "shown" if row["p"] < SHOWN_BELOW else "not shown"
    return f"{row['p']:.3f} ({verdict})"


def _show_each(unit: str, runs: list[dict]) -> str:
    def short(summary: dict | None) -> str:
        if summary is None:
            return "—"
        if unit == "share":
            return f"{summary['k']}/{summary['n']}"
        return f"{summary['value']:.2f} s"

    return ", ".join(short(r["summary"]) for r in runs) or "—"


def render(comparison: dict) -> str:
    """The comparison as a page of Markdown."""
    described, rows = comparison["sides"], comparison["rows"]
    lines = ["# Replay comparison", ""]
    for title, runs in zip(("Before", "After"), described["runs"]):
        listed = "; ".join(
            f"`{r['run']}` (code `{r['code']}`, thinking `{r['thinking']}`)"
            for r in runs
        )
        lines.append(report.bullet(f"**{title}:** ", listed))
    if described["differs"]:
        changed = "; ".join(
            f"{key}: {' / '.join(b)} → {' / '.join(a)}"
            for key, (b, a) in described["differs"].items()
        )
        lines.append(report.bullet("**Differs between the sides:** ", changed))
    else:
        lines.append(
            report.bullet(
                "**Differs between the sides:** nothing recorded. This is a repeat of ",
                "the same thing, so every difference below is noise.",
            )
        )
    lines.append(
        report.bullet(
            "**Same on both sides:** ",
            "; ".join(f"{key} {value}" for key, value in described["same"].items()),
        )
    )
    if "seed" in described["differs"] or "models" in described["differs"]:
        lines.append(
            report.bullet(
                "**Not a fair comparison:** the sides ran on different data or a ",
                "different model, so a difference below cannot be put down to the code.",
            )
        )
    other_scripts = described.get("threads_with_other_scripts")
    if other_scripts:
        lines.append(
            report.bullet(
                "**Not a fair comparison:** ",
                ", ".join(f"`{thread}`" for thread in other_scripts),
                " was not played from the same script in every run (other user turns, ",
                "or another approval given), so those conversations are a different ",
                "test on each side.",
            )
        )
    lines.append("")
    lines += report.table(
        [
            "#",
            "Measure",
            "Before",
            "After",
            "Difference [95% interval]",
            "p",
            "Conversation runs",
            "Each run: before",
            "Each run: after",
        ],
        [
            [
                row["row"],
                row["name"],
                _show(row["unit"], row["before"]),
                _show(row["unit"], row["after"]),
                _show_difference(row),
                _show_p(row),
                " vs ".join(str(n) for n in row["conversation_runs"]),
                _show_each(row["unit"], row["each_run"][0]),
                _show_each(row["unit"], row["each_run"][1]),
            ]
            for row in rows
        ],
    )
    lines += [
        report.bullet(
            "Difference is after minus before. The interval and p treat a whole ",
            "conversation run as one unit, because the turns inside one are not ",
            "independent.",
        ),
        report.bullet(
            f"p is the share of {SHUFFLES:,} relabellings of the conversation runs that ",
            f"give a difference at least this large. Below {SHOWN_BELOW} a difference ",
            "counts as shown; above it, it has not been shown, which is not the same ",
            "as shown to be absent.",
        ),
        report.bullet(
            "A row with few conversation runs cannot reach a small p however large the ",
            "change: with 2 vs 2 the smallest possible is about 0.33.",
        ),
        report.bullet(
            "Each run: the measure for every stored run on its own. The spread between ",
            "repeats of one side is the noise.",
        ),
        "",
    ]
    return "\n".join(lines)
