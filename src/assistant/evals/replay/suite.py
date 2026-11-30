"""The suite: run threads through a driver, collect both boundaries, score, report.

One thread run = one fresh scratch tree + one fresh worker process. The parent keeps the
wire tap, tells it which turn is running before each message is submitted, and collects
that turn's wire calls when the turn returns. Scoring happens once at the end, because
two things need the whole run: matching wire calls to the model server's log, and
calibrating request size against the server's token counts.

Thread runs are strictly one after another: the model server has one slot, and a second
conversation in flight would change every timing the suite reports.
"""

import json
import platform
import shutil
import statistics
import subprocess
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from . import classify, hermetic, metrics, report, serverlog
from .threads import Thread, load_all
from .wiretap import WireTap

REPO_ROOT = Path(__file__).resolve().parents[4]
# The earliest user turn long enough that finding it in a request is not a coincidence.
ANCHOR_MIN_CHARS = 20
LABELLED_OUTPUTS = "evals/backend-diagnosis-20261129/p1_results*.jsonl"
OVERHEAD_SAMPLES = 10
PARTIAL_FILE = "records.partial.jsonl"


class SuiteError(RuntimeError):
    """The run cannot start, or cannot be trusted."""


@dataclass
class Config:
    data_root: Path
    out: Path
    threads: list[Thread]
    reps: int = 1
    tier: str = "smoke"
    model_server: str = "http://localhost:11434"
    driver: str = "today"
    # Where the Settings switch for thinking effort is held: auto | off | low | high.
    thinking: str = "auto"
    keep_bodies: bool = False
    keep_scratch: bool = False
    private_fixture: Path | None = None
    replay_samples: int = 10
    server_log: Path = serverlog.DEFAULT_LOG
    turn_timeout_s: float = 900.0
    web_fixtures: Path | None = None
    measure_overhead: bool = True
    command: list[str] = field(default_factory=list)


def anchor_index(watch: list[str], before: int) -> int | None:
    """Which earlier user turn to look for in later requests: the first one long enough
    to be unmistakable. None while no such turn has been said yet."""
    for index, text in enumerate(watch[:before]):
        if len(text.strip()) >= ANCHOR_MIN_CHARS:
            return index
    return None


def _git() -> dict:
    def git(*args: str) -> str | None:
        try:
            done = subprocess.run(
                ["git", "-C", str(REPO_ROOT), *args],
                capture_output=True,
                text=True,
                timeout=20,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip()

    commit, status = git("rev-parse", "HEAD"), git("status", "--porcelain")
    return {
        "root": str(REPO_ROOT),
        "commit": commit,
        "dirty": bool(status) if status is not None else None,
    }


def _server_facts(base: str, models: set[str]) -> dict:
    """Version of the model server and the digest of each model seen on the wire."""
    facts: dict = {"url": base, "version": None, "models": {}}
    try:
        with httpx.Client(timeout=10, trust_env=False) as client:
            facts["version"] = client.get(base + "/api/version").json().get("version")
            listed = client.get(base + "/api/tags").json().get("models", [])
    except (httpx.HTTPError, ValueError):
        return facts
    digests = {m.get("name"): m.get("digest") for m in listed}
    for name in sorted(m for m in models if m):
        facts["models"][name] = digests.get(name) or digests.get(f"{name}:latest")
    return facts


def _progress(record: dict) -> str:
    result = record["result"]
    events = result["events"]
    first = next(
        (e for e in events if e["kind"] in ("delta", "tool_call", "approval_request")),
        None,
    )
    tools = [e["text"] for e in events if e["kind"] == "tool_call"]
    signal = f"{first['t']:5.1f}s" if first else "   — "
    need = "needs tool" if record["label"]["needs_tool"] else "          "
    return (
        f"  [{record['thread']} r{record['rep'] + 1} t{record['turn_index'] + 1:02d}] "
        f"first {signal} total {result['duration_s']:5.1f}s {need} "
        f"tools={','.join(tools) or '-'} calls={len(record['calls'])}"
    )


def _drive(config: Config, tap: WireTap, seed: Path, plan: dict, say) -> list[dict]:
    """Run one worker through a list of steps and return one raw record per step.

    `plan` = {name, today, steps}; a step = {thread, rep, turn_index, kind, context,
    open (thread key + starting history, when this step begins a conversation), key,
    text, approval, label, watch, anchor}. After a worker failure the remaining steps of
    the plan are returned unrun, carrying the error."""
    scratch = hermetic.build_scratch(seed, config.out / "scratch" / plan["name"])
    worker = hermetic.WorkerDriver(
        scratch,
        driver=config.driver,
        model_server_url=tap.url,
        today=plan["today"],
        log_path=config.out / "logs" / f"{plan['name']}.log",
        web_fixtures=config.web_fixtures,
        thinking=config.thinking,
        turn_timeout_s=config.turn_timeout_s,
    )
    records: list[dict] = []
    error: str | None = None
    try:
        try:
            worker.start()
        except hermetic.WorkerError as exc:
            error = f"worker did not start: {exc}"
        for step in plan["steps"]:
            record = {
                **{
                    k: step[k] for k in ("thread", "rep", "turn_index", "kind", "label")
                },
                "user": step.get("stored_user"),
                "anchor": step["anchor"],
                "result": None,
                "calls": [],
                "error": error,
                "blocked_network": [],
            }
            if error is None:
                tap.set_context(step["context"], step["watch"])
                before = tap.count()
                try:
                    if step.get("open") is not None:
                        worker.open(step["key"], step["open"])
                    result = worker.send(step["key"], step["text"], step["approval"])
                    record["result"] = result.to_json()
                except hermetic.WorkerError as exc:
                    error = record["error"] = str(exc).splitlines()[0][:300]
                tap.settle()
                record["calls"] = tap.calls(before)
                record["blocked_network"] = list(worker.blocked_network)
                if record["result"] is not None:
                    say(_progress(record))
            records.append(record)
    finally:
        worker.close()
        tap.set_context({"phase": "idle"})
        if not config.keep_scratch:
            shutil.rmtree(scratch, ignore_errors=True)
            if not any(scratch.parent.iterdir()):
                scratch.parent.rmdir()  # leave no empty folder behind
    if error is not None:
        say(f"  ! {plan['name']}: {error}")
    return records


def thread_plan(thread: Thread, rep: int) -> dict:
    watch = [turn.user for turn in thread.turns]
    steps = []
    for index, turn in enumerate(thread.turns):
        steps.append(
            {
                "thread": thread.id,
                "rep": rep,
                "turn_index": index,
                "kind": "thread",
                "context": {
                    "phase": "thread",
                    "thread": thread.id,
                    "rep": rep,
                    "turn": index + 1,
                },
                "open": [] if index == 0 else None,
                "key": thread.id,
                "text": turn.user,
                "stored_user": turn.user,
                # a write nobody asked for is declined, as a person would
                "approval": turn.write.decision if turn.write else "deny",
                "label": turn.label(),
                "watch": watch,
                "anchor": anchor_index(watch, index),
            }
        )
    return {"name": f"{thread.id}-r{rep + 1}", "today": thread.today, "steps": steps}


def replay_point_plans(fixture_path: Path, samples: int, say) -> list[dict]:
    """Replay points from a stored session: its history up to a chosen user message is
    handed to the driver as the starting history, then that message is sent `samples`
    times, each time on a fresh copy of the history.

    Which messages, and whether each needs a tool, comes from the labels file beside the
    fixture (`<fixture>.labels.json`). The fixture is private: its text goes to the
    driver and nowhere else — stored records refer to messages by id."""
    if not fixture_path.is_file():
        say(f"  (no private fixture at {fixture_path}; replay points skipped)")
        return []
    labels_path = fixture_path.with_suffix(".labels.json")
    if not labels_path.is_file():
        say(f"  (no labels file {labels_path.name}; replay points skipped)")
        return []
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    labels = json.loads(labels_path.read_text(encoding="utf-8"))
    messages = {m["id"]: m for m in fixture["messages"]}
    plans = []
    for label in labels["labels"]:
        if not (label.get("needs_tool") and label.get("replay", True)):
            continue
        target = label["message_id"]
        segment = next(
            s for s in labels["segments"] if s["from_id"] <= target <= s["to_id"]
        )
        history = [
            {"role": messages[i]["role"], "content": messages[i]["content"]}
            for i in sorted(messages)
            if segment["from_id"] <= i < target
        ]
        watch = [m["content"] for m in history if m["role"] == "user"]
        name = f"replay-{fixture['thread_id']}-m{target}"
        write = label.get("write")
        steps = [
            {
                "thread": name,
                "rep": sample,
                "turn_index": len(watch),
                "kind": "replay_point",
                "context": {
                    "phase": "replay_point",
                    "thread": name,
                    "rep": sample,
                    "sample": sample,
                    "turn": len(watch) + 1,
                },
                "open": history,
                "key": f"{name}-s{sample}",
                "text": messages[target]["content"],
                "stored_user": None,  # private: referred to by message id only
                # a declined write changes nothing, so every sample starts alike
                "approval": "deny",
                "label": {
                    "needs_tool": True,
                    "tools": label.get("tools", []),
                    "write": {
                        "decision": "deny",
                        "must_execute": list(write["must_execute"]),
                        "args_match": list(write.get("args_match", [])),
                    }
                    if write
                    else None,
                    "plants": [],
                    "probes": [],
                    "source": {"fixture_message_id": target},
                },
                "watch": watch,
                "anchor": anchor_index(watch, len(watch)),
            }
            for sample in range(samples)
        ]
        plans.append(
            {"name": name, "today": labels.get("today", "2024-05-15"), "steps": steps}
        )
    return plans


def measure_overhead(tap: WireTap, upstream: str, like: dict | None) -> dict:
    """What the tap itself costs: the same request sent straight to the model server
    and through the tap, alternating. Two probes: a model-free one (the server's version
    endpoint), which isolates the proxy, and a one-token chat request repeated until it
    is fully cached, which is the brief's "same cached request" both ways.

    The chat probe copies the model, window and overflow settings of the run's own
    calls, so it cannot make the server reload the model."""

    def timed_ms(send) -> float:
        started = time.perf_counter()
        send()
        return (time.perf_counter() - started) * 1000

    def compare(direct, tapped, n: int) -> dict:
        # alternate the two, so drift on the machine falls on both sides alike
        direct_ms, tapped_ms = [], []
        for _ in range(n):
            direct_ms.append(timed_ms(direct))
            tapped_ms.append(timed_ms(tapped))
        d, t = statistics.median(direct_ms), statistics.median(tapped_ms)
        return {
            "direct_ms": round(d, 3),
            "tapped_ms": round(t, 3),
            "overhead_ms": round(t - d, 3),
            "n": n,
        }

    tap.set_context({"phase": "overhead"})
    probes: dict = {}
    try:
        with httpx.Client(timeout=300, trust_env=False) as client:
            probes["GET /api/version (no model)"] = compare(
                lambda: client.get(upstream + "/api/version").raise_for_status(),
                lambda: client.get(tap.url + "/api/version").raise_for_status(),
                OVERHEAD_SAMPLES * 2,
            )
            if like is not None:
                payload = {
                    "model": like["model"],
                    "messages": [
                        {"role": "user", "content": "Reply with one word: ok"}
                    ],
                    "think": False,
                    "stream": False,
                    "options": {
                        "num_ctx": like["options"]["num_ctx"],
                        "temperature": 0,
                        "num_predict": 1,
                    },
                }
                for key in ("truncate", "shift"):
                    if like.get(key) is not None:
                        payload[key] = like[key]
                client.post(upstream + "/api/chat", json=payload).raise_for_status()
                probes["POST /api/chat, cached, one token"] = compare(
                    lambda: client.post(
                        upstream + "/api/chat", json=payload
                    ).raise_for_status(),
                    lambda: client.post(
                        tap.url + "/api/chat", json=payload
                    ).raise_for_status(),
                    OVERHEAD_SAMPLES,
                )
    except httpx.HTTPError as exc:
        return {"skipped": f"probe failed: {type(exc).__name__}", "probes": probes}
    finally:
        tap.settle()
        tap.set_context({"phase": "idle"})
    return {"probes": probes}


def _classifier_agreement(data_root: Path) -> dict | None:
    rows = []
    for path in sorted(data_root.glob(LABELLED_OUTPUTS)):
        with path.open(encoding="utf-8") as f:
            rows += [json.loads(line) for line in f if line.strip()]
    return classify.agreement(rows) if rows else None


def approval_given(label: dict) -> str:
    """The approval a turn's label makes the suite give. A write nobody scripted is
    declined, as a person would."""
    return (label.get("write") or {}).get("decision") or "deny"


def labels_now(turns: list[dict], scripted: dict[str, Thread]) -> dict:
    """The labels today's thread files give the stored scripted turns, keyed by
    (thread, repetition, turn number).

    A label is the answer key, so a corrected one has to reach runs that are already
    stored, or old and new runs are graded by different rules. That is only sound while
    the run played the script the file still holds: the same user turns in the same
    order, with the same approval given. A conversation run whose script has since
    changed is left out, and keeps the labels it was run with."""
    played: dict = defaultdict(list)
    for turn in turns:
        graded = turn["derived"]
        if graded["kind"] == "thread":
            played[(graded["thread"], graded["rep"])].append(turn)
    current = {}
    for (thread_id, rep), stored in played.items():
        thread = scripted.get(thread_id)
        if thread is None or len(thread.turns) != len(stored):
            continue
        stored.sort(key=lambda turn: turn["derived"]["turn"])
        fresh = [turn.label() for turn in thread.turns]
        same_script = all(
            was["user"] == now.user
            # what was played is in the label the turn was run with
            and approval_given(was.get("label_as_run") or was["label"])
            == approval_given(label)
            for was, now, label in zip(stored, thread.turns, fresh)
        )
        if same_script:
            for was, label in zip(stored, fresh):
                current[(thread_id, rep, was["derived"]["turn"])] = label
    return current


def _without_expected_answer(label: dict) -> dict:
    """A label minus what a right answer says: the part R1, R2 and R3 are graded on."""
    return {key: value for key, value in label.items() if key != "answer_match"}


def regrade(results: dict) -> dict:
    """Grade stored results again, in place, with the graders as they are now. No model
    is called and nothing is written: the stored results hold every turn's surface events
    and wire records, which is all the graders read.

    The labels in the thread files are part of the graders. Where a stored conversation
    run played the script its thread file still holds, each turn is graded against the
    file's label of today; the label it was run with is kept beside it as `label_as_run`
    when the two differ. That is also how a run stored before a row existed gains the
    row: an expected answer written later reaches it like any other label."""
    turns = results["turns"]
    calls = [call for turn in turns for call in turn["wire"]]
    # every run stored before the engine driver existed was a run of today's backend
    driver = results["manifest"].get("driver", "today")
    per_token = metrics.chars_per_token(calls)
    current = labels_now(turns, load_all())
    said: dict = {}
    compacted: dict = {}
    for turn in turns:
        old = turn["derived"]
        label = current.get((old["thread"], old["rep"], old["turn"]))
        if label is not None and label != turn["label"]:
            turn.setdefault("label_as_run", turn["label"])
            turn["label"] = label
        run_key = (old["thread"], old["rep"])
        earlier = said.setdefault(run_key, [])
        stored = turn["result"]
        pieces = [
            {"t": t, "kind": "delta", "text": "", "data": {}}
            for t in stored["delta_times"]
        ]
        result = {
            **stored,
            "events": sorted([*stored["events"], *pieces], key=lambda e: e["t"]),
        }
        # runs scored before the anchor was stored: recompute it from what was said
        anchor = turn.get("anchor", anchor_index(earlier, len(earlier)))
        turn["derived"] = metrics.derive_turn(
            thread=old["thread"],
            rep=old["rep"],
            label=turn["label"],
            result=result,
            calls=turn["wire"],
            turn_index=old["turn"] - 1,
            kind=old["kind"],
            anchor=anchor,
            compaction_before=compacted.get(run_key, False),
            chars_per_token=per_token,
            driver=driver,
        )
        compacted[run_key] = (
            compacted.get(run_key, False) or turn["derived"]["compaction"]
        )
        earlier.append(turn["user"] or "")
    derived_turns = [t["derived"] for t in turns]
    # Two ways a label can differ from the one a turn was run with. A correction changes
    # what the rows the run already had are graded on. An expected answer written since
    # (`answer_match`) changes none of those: it only gives the turn a grade for R6.
    regraded = [(t["label_as_run"], t["label"]) for t in turns if "label_as_run" in t]
    results["manifest"]["labels_corrected_since_run"] = sum(
        _without_expected_answer(was) != _without_expected_answer(now)
        for was, now in regraded
    )
    results["manifest"]["answers_expected_since_run"] = sum(
        was.get("answer_match") != now.get("answer_match") for was, now in regraded
    )
    long_threads = {
        t["id"] for t in results["manifest"]["threads"] if "r3" in t["tags"]
    }
    results["summary"].update(
        r1=metrics.summarise_r1(derived_turns),
        r2=metrics.summarise_r2(derived_turns),
        r3=metrics.summarise_r3(derived_turns, long_threads),
        r6=metrics.summarise_r6(derived_turns),
        health=metrics.summarise_health(derived_turns, calls, driver=driver),
        chars_per_token=round(per_token, 3) if per_token else None,
    )
    return results


def rescore(out: Path, say=print) -> dict:
    """Grade a finished run again and rewrite its results.json and report.md. This is
    what keeps a baseline comparable after a grader changes."""
    path = out / report.RESULTS_FILE
    results = regrade(json.loads(path.read_text(encoding="utf-8")))
    results["manifest"]["rescored"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    results_path, report_path = report.write(out, results)
    say(f"rescored {len(results['turns'])} turns")
    say(f"results  {results_path}")
    say(f"report   {report_path}")
    return results


def _checkpoint(path: Path, records: list[dict]) -> None:
    """Append one thread run's raw records to the run's partial file."""
    with path.open("a", encoding="utf-8") as f:
        for record in records:
            result = record["result"]
            if result is not None and record["user"] is None:
                result = {**result, "text": None}  # a private request stays private
            f.write(json.dumps({**record, "result": result}, ensure_ascii=False) + "\n")


def run(config: Config, say=print) -> dict:
    """Run the configured threads, write results.json and report.md, return the results."""
    seed = hermetic.seed_dir(config.data_root)
    problems = hermetic.seed_problems(seed)
    if problems:
        raise SuiteError("the seed is not usable: " + "; ".join(problems[:5]))
    try:
        with httpx.Client(timeout=10, trust_env=False) as client:
            client.get(config.model_server + "/api/version").raise_for_status()
    except httpx.HTTPError as exc:
        raise SuiteError(
            f"no model server at {config.model_server} ({type(exc).__name__})"
        ) from exc

    config.out.mkdir(parents=True, exist_ok=True)
    started_wall = time.time()
    started = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    log_start = serverlog.mark(config.server_log)
    bodies = config.out / "bodies" if config.keep_bodies else None
    records: list[dict] = []
    # A full run takes over an hour and is scored only at the end. What each thread run
    # collected is appended here as it finishes, so a run that dies keeps its raw data;
    # the file is removed once results.json exists.
    partial = config.out / PARTIAL_FILE
    with WireTap(config.model_server, bodies_dir=bodies) as tap:
        tap.set_context({"phase": "idle"})
        plans = [
            thread_plan(thread, rep)
            for rep in range(config.reps)
            for thread in config.threads
        ]
        if config.private_fixture is not None:
            plans += replay_point_plans(
                config.private_fixture, config.replay_samples, say
            )
        for number, plan in enumerate(plans, 1):
            say(f"{plan['name']}  ({number}/{len(plans)}, {len(plan['steps'])} turns)")
            collected = _drive(config, tap, seed, plan, say)
            records += collected
            _checkpoint(partial, collected)

        turn_calls = [call for record in records for call in record["calls"]]
        answering = [
            c
            for c in turn_calls
            if metrics.call_kind(c) == "agent" and metrics.window(c)
        ]
        like = None
        if answering:
            common = Counter(
                (c["model"], metrics.window(c), c.get("truncate"), c.get("shift"))
                for c in answering
            ).most_common(1)[0][0]
            like = {
                "model": common[0],
                "options": {"num_ctx": common[1]},
                "truncate": common[2],
                "shift": common[3],
            }
        if config.measure_overhead:
            say("measuring the wire tap's own overhead")
            overhead = measure_overhead(tap, config.model_server, like)
        else:
            overhead = {"skipped": "not requested"}
        other_calls = [
            c
            for c in tap.calls()
            if c["context"].get("phase") not in ("thread", "replay_point")
        ]
    log_end = serverlog.mark(config.server_log)
    window = serverlog.read_window(config.server_log, log_start, log_end)
    if window.get("available"):
        # every call the tap saw claims its own line, so that what is left over between
        # two of ours can only be another program's
        serverlog.attribute(turn_calls + other_calls, window["requests"])

    # ---- score ----
    per_token = metrics.chars_per_token(turn_calls)
    compacted: dict = {}
    turns, not_run = [], []
    for record in records:
        if record["result"] is None:
            not_run.append(record)
            continue
        run_key = (record["thread"], record["rep"])
        derived = metrics.derive_turn(
            thread=record["thread"],
            rep=record["rep"],
            label=record["label"],
            result=record["result"],
            calls=record["calls"],
            turn_index=record["turn_index"],
            kind=record["kind"],
            anchor=record["anchor"],
            compaction_before=compacted.get(run_key, False),
            chars_per_token=per_token,
            driver=config.driver,
        )
        compacted[run_key] = compacted.get(run_key, False) or derived["compaction"]
        stored = report.compact_result(record["result"])
        if record["user"] is None:
            stored["text"] = None  # a private request: kept by message id only
        turns.append(
            {
                "user": record["user"],
                "label": record["label"],
                "anchor": record["anchor"],
                "derived": derived,
                "result": stored,
                "wire": record["calls"],
            }
        )
    derived_turns = [t["derived"] for t in turns]
    blocked = sorted({host for record in records for host in record["blocked_network"]})
    summary = {
        "r1": metrics.summarise_r1(derived_turns),
        "r2": metrics.summarise_r2(derived_turns),
        "r3": metrics.summarise_r3(
            derived_turns, {t.id for t in config.threads if "r3" in t.tags}
        ),
        "r6": metrics.summarise_r6(derived_turns),
        "health": metrics.summarise_health(
            derived_turns, turn_calls, driver=config.driver
        ),
        "server_log": serverlog.summarise(window, turn_calls),
        "tap_overhead": overhead,
        "classifier_agreement": _classifier_agreement(config.data_root),
        "blocked_network": blocked,
        "chars_per_token": round(per_token, 3) if per_token else None,
    }
    run_problems = [
        f"{r['thread']} repetition {r['rep'] + 1} turn {r['turn_index'] + 1} did not "
        f"run: {r['error']}"
        for r in not_run
    ]
    if blocked:
        run_problems.append(f"the network guard blocked: {', '.join(blocked)}")

    manifest = {
        "schema": "replay-results/1",
        "run_id": config.out.name,
        "command": config.command,
        "tier": config.tier,
        "driver": config.driver,
        "thinking": config.thinking,
        "reps": config.reps,
        "threads": [
            {
                "id": t.id,
                "turns": len(t.turns),
                "needs_tool": t.count("needs_tool"),
                "writes": t.count("writes"),
                "plants": t.count("plants"),
                "probes": t.count("probes"),
                "tags": list(t.tags),
            }
            for t in config.threads
        ],
        "replay_samples": config.replay_samples if config.private_fixture else None,
        "git": _git(),
        "model_server": _server_facts(
            config.model_server, {c.get("model") for c in turn_calls}
        ),
        "options_on_the_wire": summary["health"]["options_seen"],
        "seed": {
            "name": seed.name,
            "path": str(seed),
            "manifest_sha256": hermetic.manifest_digest(seed),
            "frozen_at": hermetic.read_manifest(seed).get("frozen_at"),
        },
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "started": started,
        "ended": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "duration_s": round(time.time() - started_wall, 1),
    }
    results = {
        "manifest": manifest,
        "summary": summary,
        "problems": run_problems,
        "turns": turns,
        "other_calls": other_calls,
        "server_log_window": {k: v for k, v in window.items() if k != "requests"},
    }
    results_path, report_path = report.write(config.out, results)
    partial.unlink(missing_ok=True)
    say("")
    say(f"results  {results_path}")
    say(f"report   {report_path}")
    return results
