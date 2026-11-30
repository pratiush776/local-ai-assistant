"""The replay suite's command line.

    uv run evals --replay --tier smoke          two short threads, once (a few minutes)
    uv run evals --replay --tier full           every thread, repeated until more than
                                                150 tool-needing turns have been sampled
    uv run evals --replay --threads tiny        named threads only
    uv run evals --replay --list                the threads and what each contains
    uv run evals --replay --check               validate thread files and labels (no model)
    uv run evals --replay --check-tools         answer every scripted read turn with the
                                                backend's own tools (embedding model only)
    uv run evals --replay --rescore RUN_FOLDER  score a finished run again with the current
                                                graders (no model call)
    uv run evals --replay --compare BEFORE AFTER
                                                before against after from finished runs;
                                                each side is one or more run folders or
                                                run ids, comma-separated (no model call)
    uv run evals --replay --freeze-seed         freeze today's data as the seed (once)

Options: --reps N, --data-root PATH (default ./data), --out PATH (default
<data root>/evals/replay/runs/<timestamp>/), --private-fixture PATH (replay points from
a stored session; skipped cleanly when absent), --replay-samples N, --keep-bodies,
--keep-scratch, --model-server URL, --server-log PATH, --no-overhead, --thinking
auto|off|low|high (where the Settings switch for thinking effort is held; default auto),
--driver today|engine (which backend answers: today's `respond()` behind the GUI's glue,
or the new turn loop; default today). The new loop has no thinking classifier, so
`--driver engine` needs --thinking off, low or high.

A run needs a model server and a frozen seed. It writes results.json and report.md and
prints the requirement rows. The exit code says whether the RUN was sound (every turn
ran), not whether the numbers are good: this is a measuring stick, not a gate.
"""

import argparse
import json
import os
import time
from pathlib import Path

from . import compare, hermetic, report, serverlog, suite
from . import threads as thread_files
from .driver import ENGINE_NO_AUTO_THINKING
from .today import THINKING_SETTINGS
from .webfixtures import WebFixtures

MIN_SAMPLES = 150  # the full tier must sample MORE tool-needing turns than this
# The backends a run can drive (worker.DRIVERS), named here so that the command line
# does not load either backend into the process that holds the wire tap.
DRIVERS = ("today", "engine")


def default_reps(selected: list, tier: str) -> int:
    """Smoke runs once. Full repeats until the tool-needing turns exceed MIN_SAMPLES."""
    per_rep = sum(t.count("needs_tool") for t in selected)
    if tier != "full" or not per_rep:
        return 1
    return -(-(MIN_SAMPLES + 1) // per_rep)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="evals --replay",
        description="Multi-turn replay suite: R1 first response, R2 follow-through, "
        "R3 holding the conversation, R6 right look-up answers.",
    )
    parser.add_argument("--tier", choices=("smoke", "full"), default="smoke")
    parser.add_argument(
        "--threads", help="comma-separated thread ids (overrides --tier)"
    )
    parser.add_argument("--reps", type=int, help="repetitions of each thread")
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, help="folder for this run's outputs")
    parser.add_argument(
        "--private-fixture", type=Path, help="a stored session to replay"
    )
    parser.add_argument("--replay-samples", type=int, default=10)
    parser.add_argument("--keep-bodies", action="store_true", help="store full bodies")
    parser.add_argument(
        "--keep-scratch", action="store_true", help="keep scratch trees"
    )
    parser.add_argument(
        "--model-server",
        default=os.environ.get("ASSISTANT_MODEL_SERVER_URL", "http://localhost:11434"),
    )
    parser.add_argument("--server-log", type=Path, default=serverlog.DEFAULT_LOG)
    parser.add_argument("--no-overhead", action="store_true", help="skip the tap probe")
    parser.add_argument(
        "--thinking",
        default="auto",
        choices=THINKING_SETTINGS,
        help="where the Settings switch for thinking effort is held for the whole run",
    )
    parser.add_argument(
        "--driver",
        default="today",
        choices=DRIVERS,
        help="which backend answers: today's (default) or the new turn loop",
    )
    parser.add_argument("--list", action="store_true", help="list the threads and exit")
    parser.add_argument(
        "--check", action="store_true", help="validate threads and exit"
    )
    parser.add_argument(
        "--check-tools",
        action="store_true",
        help="answer every scripted read turn with the backend's own tools, and exit",
    )
    parser.add_argument(
        "--rescore",
        type=Path,
        metavar="RUN_FOLDER",
        help="score a finished run again with the current graders (no model), and exit",
    )
    parser.add_argument(
        "--compare",
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        help="compare finished runs (each side: run folders or run ids, comma-separated)"
        " with the noise between repeats counted, and exit",
    )
    parser.add_argument(
        "--freeze-seed", action="store_true", help="freeze the seed, exit"
    )
    return parser


def _list(threads: dict) -> int:
    print(
        f"{'thread':<22}{'turns':>6}{'tool':>6}{'write':>6}{'plant':>6}{'probe':>6}  tags"
    )
    for t in threads.values():
        print(
            f"{t.id:<22}{len(t.turns):>6}{t.count('needs_tool'):>6}{t.count('writes'):>6}"
            f"{t.count('plants'):>6}{t.count('probes'):>6}  {', '.join(t.tags)}"
        )
    for tier in ("smoke", "full"):
        selected = thread_files.select(threads, tier=tier)
        reps = default_reps(selected, tier)
        sampled = reps * sum(t.count("needs_tool") for t in selected)
        print(
            f"{tier}: {len(selected)} thread(s) x {reps} repetition(s) = "
            f"{reps * sum(len(t.turns) for t in selected)} turns, {sampled} needing a tool"
        )
    return 0


def _check(data_root: Path) -> int:
    """Format and label check of every thread file, against the frozen persona when the
    seed exists and the repository's tracked persona files otherwise."""
    problems: list[str] = []
    threads = {}
    for path in sorted(thread_files.THREADS.glob("*.json")):
        try:
            threads[path.stem] = thread_files.load_thread(path)
        except thread_files.ThreadError as exc:
            problems.append(str(exc))
    seed_persona = hermetic.seed_dir(data_root) / "data" / "assets" / "persona"
    persona = (
        seed_persona if seed_persona.is_dir() else data_root / "assets" / "persona"
    )
    world = thread_files.World.load(persona, WebFixtures.load())
    for thread in threads.values():
        problems += thread_files.verify_labels(thread, world)
    for problem in problems:
        print(f"PROBLEM  {problem}")
    print(
        f"{len(threads)} thread file(s) checked against {persona}: "
        f"{len(problems)} problem(s)"
    )
    return 1 if problems else 0


def _check_tools(args: argparse.Namespace) -> int:
    """Have the backend's own tools answer every scripted read turn, in a scratch tree
    built from the seed. No chat model is called; file look-ups use the embedding model."""
    seed = hermetic.seed_dir(args.data_root)
    problems = hermetic.seed_problems(seed)
    if problems:
        print("the seed is not usable: " + "; ".join(problems[:5]))
        return 2
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = args.out or hermetic.replay_root(args.data_root) / "runs" / f"labels-{stamp}"
    try:
        rows = hermetic.check_labels_in_scratch(
            seed,
            out / "scratch",
            driver=args.driver,
            thinking=args.thinking,
            model_server_url=args.model_server.rstrip("/"),
            today=thread_files.PERSONA_TODAY,
            log_path=out / "label-check.log",
        )
    except hermetic.WorkerError as exc:
        print(f"label check: {exc}")
        return 2
    (out / "label-check.json").write_text(
        json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    failed = [row for row in rows if not row["ok"]]
    for row in rows:
        mark = "ok  " if row["ok"] else "FAIL"
        print(
            f"  {mark} {row['thread']:<16} t{row['turn']:02d} {row['evidence']:<14} "
            f"{row['tool']:<18} {row['detail']}"
        )
    print(
        f"{len(rows)} look-up(s) run through the tools: {len(failed)} failed -> {out}"
    )
    return 1 if failed else 0


def _run_folders(listed: str, data_root: Path) -> list[Path]:
    """The run folders in a comma-separated list. An entry is a folder, or the id of a
    run under the data root."""
    runs = hermetic.replay_root(data_root) / "runs"
    entries = [entry.strip() for entry in listed.split(",") if entry.strip()]
    return [Path(e) if Path(e).is_dir() else runs / e for e in entries]


def _compare(args: argparse.Namespace) -> int:
    before, after = (_run_folders(side, args.data_root) for side in args.compare)
    try:
        comparison = compare.compare_runs(before, after)
    except compare.CompareError as exc:
        print(f"cannot compare: {exc}")
        return 2
    print(compare.render(comparison))
    return 0


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    if args.driver == "engine" and args.thinking == "auto":
        print(ENGINE_NO_AUTO_THINKING)  # before any worker starts
        return 2
    if args.check_tools:
        return _check_tools(args)
    if args.compare:
        return _compare(args)
    if args.rescore:
        if not (args.rescore / report.RESULTS_FILE).is_file():
            print(f"no {report.RESULTS_FILE} in {args.rescore}")
            return 2
        results = suite.rescore(args.rescore)
        for row in report.requirement_rows(results["summary"]):
            print(f"  {row[0]}  {row[1]:<52} {row[2]}  (n={row[3]})")
        return 0
    if args.freeze_seed:
        try:
            seed = hermetic.freeze_seed(args.data_root)
        except (FileExistsError, FileNotFoundError) as exc:
            print(f"cannot freeze the seed: {exc}")
            return 2
        files = hermetic.read_manifest(seed)["files"]
        print(f"froze {len(files)} files into {seed}")
        print(f"manifest sha256 {hermetic.manifest_digest(seed)}")
        return 0
    if args.check:
        return _check(args.data_root)
    try:
        threads = thread_files.load_all()
        if args.list:
            return _list(threads)
        ids = (
            [i.strip() for i in args.threads.split(",") if i.strip()]
            if args.threads
            else None
        )
        selected = thread_files.select(threads, tier=args.tier, ids=ids)
    except thread_files.ThreadError as exc:
        print(f"thread files: {exc}")
        return 2
    if not selected:
        print(f"no threads in tier {args.tier!r}")
        return 2

    tier = "custom" if ids else args.tier
    reps = args.reps or default_reps(selected, tier)
    out = args.out or (
        hermetic.replay_root(args.data_root) / "runs" / time.strftime("%Y%m%d-%H%M%S")
    )
    config = suite.Config(
        data_root=args.data_root,
        out=out,
        threads=selected,
        reps=reps,
        tier=tier,
        model_server=args.model_server.rstrip("/"),
        driver=args.driver,
        thinking=args.thinking,
        keep_bodies=args.keep_bodies,
        keep_scratch=args.keep_scratch,
        private_fixture=args.private_fixture,
        replay_samples=args.replay_samples,
        server_log=args.server_log,
        measure_overhead=not args.no_overhead,
        command=["evals", "--replay", *argv],
    )
    turns = reps * sum(len(t.turns) for t in selected)
    print(
        f"replay: {len(selected)} thread(s) x {reps} repetition(s) = {turns} turns "
        f"-> {out}",
        flush=True,
    )
    try:
        # a line per turn, flushed, so a long run shows progress even through a pipe
        results = suite.run(config, say=lambda line: print(line, flush=True))
    except suite.SuiteError as exc:
        print(f"replay cannot run: {exc}")
        return 2
    print()
    for row in report.requirement_rows(results["summary"]):
        print(f"  {row[0]}  {row[1]:<52} {row[2]}  (n={row[3]})")
    for problem in results["problems"]:
        print(f"  ! {problem}")
    return 1 if results["problems"] else 0
