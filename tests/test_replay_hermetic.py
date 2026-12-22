"""Hermetic runs (acceptance item 6): the scratch tree is built from the seed, and live
paths are untouched. The last test runs the whole suite — real backend in a worker
process, wire tap, metrics, report — against a scripted model server: no model needed."""

import json
import shutil
import socket
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest
from replay_fakes import ScriptedModel, stand_ins

from assistant.evals.replay import (
    cli,
    compare,
    hermetic,
    metrics,
    report,
    suite,
    threads,
)
from assistant.evals.replay.cli import default_reps
from assistant.evals.replay.hermetic import NetworkGuard
from assistant.models import server

REPO = Path(__file__).resolve().parents[1]
PERSONA = REPO / "data" / "assets" / "persona"


def tree(root: Path) -> dict[str, str]:
    """Every file under root with its hash: a picture to compare before and after."""
    return {
        str(p.relative_to(root)): hermetic.sha256(p)
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture
def live(tmp_path) -> Path:
    """A stand-in for the live data root: the knowledge database, the persona files,
    and the things a run must never touch (application database, traces)."""
    root = tmp_path / "live" / "data"
    # Only the three persona files the repository tracks. A developer's checkout holds
    # more under data/ (documents, a persona note); copying the whole folder made this
    # fixture, and the manifest test below, depend on whose machine ran it.
    persona = root / "assets" / "persona"
    persona.mkdir(parents=True)
    for name in ("calendar.json", "inbox.json", "files_index.json"):
        shutil.copy2(PERSONA / name, persona / name)
    sqlite3.connect(root / "rag.db").close()  # an empty knowledge database
    (root / "assistant.db").write_bytes(b"the live application database")
    (root / "traces").mkdir()
    (root / "traces" / "2026-11-29.jsonl").write_text('{"real": "turn"}\n')
    return root


# ------------------------------- the seed -------------------------------
def test_freezing_copies_the_knowledge_database_and_persona_with_a_manifest(live):
    before = tree(live)
    seed = hermetic.freeze_seed(live)

    assert seed == live / "evals" / "replay" / "seed-20261129"
    manifest = hermetic.read_manifest(seed)
    assert set(manifest["files"]) == {
        "data/rag.db",
        "data/assets/persona/calendar.json",
        "data/assets/persona/inbox.json",
        "data/assets/persona/files_index.json",
    }
    for name, entry in manifest["files"].items():
        assert entry["sha256"] == hermetic.sha256(seed / name)
        assert entry["bytes"] == (seed / name).stat().st_size
    assert manifest["files"]["data/assets/persona/inbox.json"]["sha256"] == (
        hermetic.sha256(PERSONA / "inbox.json")
    )
    assert hermetic.seed_problems(seed) == []
    assert len(hermetic.manifest_digest(seed)) == 64
    # the application database is not part of the seed, and freezing changed nothing
    assert not (seed / "data" / "assistant.db").exists()
    assert {k: v for k, v in tree(live).items() if not k.startswith("evals/")} == before


def test_a_seed_is_never_rewritten_and_tampering_is_noticed(live):
    seed = hermetic.freeze_seed(live)
    with pytest.raises(FileExistsError):
        hermetic.freeze_seed(live)

    (seed / "data" / "assets" / "persona" / "inbox.json").write_text("{}")
    (seed / "data" / "rag.db-wal").write_bytes(b"left by opening the seed in place")
    (seed / "data" / "assets" / "persona" / "calendar.json").unlink()
    assert hermetic.seed_problems(seed) == [
        "missing: data/assets/persona/calendar.json",
        "not in the manifest: data/rag.db-wal",
        "changed: data/assets/persona/inbox.json",
    ]
    assert hermetic.seed_problems(live / "nowhere")[0].startswith("no seed at")


def test_a_database_with_a_pending_write_ahead_log_is_copied_whole(tmp_path):
    source = tmp_path / "source.db"
    conn = sqlite3.connect(source)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (x)")
    conn.execute("INSERT INTO t VALUES ('still in the log')")
    conn.commit()  # the row now sits in source.db-wal, not in source.db
    assert (tmp_path / "source.db-wal").stat().st_size > 0
    hermetic._copy_database(source, tmp_path / "copy.db")
    conn.close()
    copied = sqlite3.connect(tmp_path / "copy.db")
    assert copied.execute("SELECT x FROM t").fetchall() == [("still in the log",)]
    copied.close()


# ------------------------------- scratch -------------------------------
def test_the_scratch_tree_is_a_copy_of_the_seed_and_writes_stay_in_it(live, tmp_path):
    seed = hermetic.freeze_seed(live)
    frozen, before = tree(seed), tree(live)
    scratch = hermetic.build_scratch(seed, tmp_path / "run" / "scratch" / "a-r1")

    assert tree(scratch / "data") == {
        name.removeprefix("data/"): digest
        for name, digest in frozen.items()
        if name != "manifest.json"
    }
    assert not (
        scratch / "data" / "assistant.db"
    ).exists()  # the backend makes it fresh
    with pytest.raises(FileExistsError):
        hermetic.build_scratch(seed, scratch)  # every run gets a new tree

    # what a run does: open the knowledge database, write state next to it
    (scratch / "data" / "assistant.db").write_bytes(b"scratch state")
    conn = sqlite3.connect(scratch / "data" / "rag.db")
    conn.execute("CREATE TABLE scribble (x)")
    conn.commit()
    conn.close()
    assert tree(seed) == frozen and hermetic.seed_problems(seed) == []
    assert tree(live) == before


def test_the_worker_environment_points_into_scratch_and_carries_no_secrets(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    monkeypatch.setenv("DEF_B", "0")
    monkeypatch.setenv("ASSISTANT_SOME_FUTURE_SETTING", "on")
    monkeypatch.setenv("ASSISTANT_DB_PATH", "/live/data/assistant.db")
    monkeypatch.setenv("ASSISTANT_TODAY", "2031-01-01")
    scratch = tmp_path / "scratch"
    env = hermetic.worker_environment(
        scratch, model_server_url="http://127.0.0.1:5555", today="2024-05-15"
    )
    assert env["ASSISTANT_DB_PATH"] == str(scratch / "data" / "assistant.db")
    assert env["ASSISTANT_DEMO_CALENDAR"] == "1"
    assert env["ASSISTANT_TODAY"] == "2024-05-15"
    assert env["ASSISTANT_MODEL_SERVER_URL"] == "http://127.0.0.1:5555"
    assert env["RETRIEVAL_BACKEND"] == "sqlite" and env["HF_HUB_OFFLINE"] == "1"
    assert (
        env["ASSISTANT_SOME_FUTURE_SETTING"] == "on"
    )  # configures the system under test
    assert not {"ANTHROPIC_API_KEY", "HTTPS_PROXY", "DEF_B"} & set(env)
    assert "PATH" in env


# ------------------------------- the network guard -------------------------------
def test_the_network_guard_refuses_everything_but_this_machine():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    guard = NetworkGuard().install()
    try:
        with pytest.raises(OSError, match="hermetic"):
            socket.create_connection(("93.184.216.34", 80), timeout=1)
        with pytest.raises(socket.gaierror, match="hermetic"):
            socket.getaddrinfo("example.com", 443)
        blocked = socket.socket()
        with pytest.raises(OSError, match="hermetic"):
            blocked.connect(("10.0.0.7", 22))
        blocked.close()
        assert guard.blocked == ["93.184.216.34", "example.com", "10.0.0.7"]
        # this machine stays reachable: the wire tap lives here
        local = socket.create_connection(listener.getsockname(), timeout=2)
        local.close()
        assert socket.getaddrinfo("localhost", 80)
    finally:
        guard.remove()
        listener.close()
    assert socket.socket.connect is not None and guard.blocked[-1] == "10.0.0.7"
    # removed: the real functions are back
    assert socket.getaddrinfo.__module__ in ("socket", "_socket")


def test_the_network_guard_lets_a_socket_file_through():
    folder = Path(tempfile.mkdtemp(prefix="replay-"))  # tmp_path is too long for one
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(folder / "model.sock"))
    listener.listen(2)
    guard = NetworkGuard().install()
    try:
        for connect in ("connect", "connect_ex"):
            with socket.socket(socket.AF_UNIX) as caller:
                assert not getattr(caller, connect)(str(folder / "model.sock"))
        assert guard.blocked == []
    finally:
        guard.remove()
        listener.close()
        shutil.rmtree(folder)


# ------------------------------- the whole pipeline -------------------------------
MODEL = ScriptedModel(
    [
        (
            "calendar today",
            ("list_events", {"date": "2024-05-15"}),
            "You have Team Sync at 10, lunch at 12:30 and an introductory meeting at 3.",
        ),
        (
            "set a reminder",
            ("add_reminder", {"text": "print my boarding pass", "date": "2024-05-16"}),
            "Done, the reminder is set for tomorrow.",
        ),
        ("flight number", "Your flight is TP1361.", None),
        ("TP1361", "Noted: TP1361 to Lisbon on the 30th.", None),
        (
            "explain this repo",
            "One moment, I'll open that repository and read through it.",
            None,
        ),
    ]
)


def write_private_fixture(folder: Path) -> Path:
    """A synthetic stand-in for the stored real session, with its labels file."""
    fixture = folder / "thread_synthetic.json"
    messages = [
        (1, "user", "hello, this is the opening message of the stored session"),
        (2, "assistant", "Hi! How can I help?"),
        (3, "user", "tell me about harbors"),
        (4, "assistant", "Harbors shelter ships."),
        (
            5,
            "user",
            "can you explain this repo: https://github.com/tidewater-labs/harborlight",
        ),
        (6, "assistant", "(what was said at the time)"),
    ]
    fixture.write_text(
        json.dumps(
            {
                "thread_id": "synthetic",
                "messages": [
                    {"id": i, "role": role, "content": text}
                    for i, role, text in messages
                ],
            }
        )
    )
    fixture.with_suffix(".labels.json").write_text(
        json.dumps(
            {
                "today": "2024-05-15",
                "segments": [{"from_id": 1, "to_id": 6}],
                "labels": [
                    {"message_id": 1, "needs_tool": False},
                    {"message_id": 3, "needs_tool": False},
                    {"message_id": 5, "needs_tool": True, "tools": ["web_fetch"]},
                ],
            }
        )
    )
    return fixture


@pytest.mark.skipif(
    sys.platform == "win32", reason="the worker protocol uses POSIX pipes"
)
def test_the_whole_suite_runs_against_a_scripted_model_and_leaves_live_data_alone(
    live, tmp_path, monkeypatch
):
    seed = hermetic.freeze_seed(live)
    before = tree(live)
    out = tmp_path / "run"
    tiny = threads.load_all()["tiny"]
    lines: list[str] = []
    chat, embeddings = stand_ins(monkeypatch, MODEL)
    results = suite.run(
        suite.Config(
            data_root=live,
            out=out,
            threads=[tiny],
            tier="custom",
            keep_scratch=True,
            private_fixture=write_private_fixture(tmp_path),
            replay_samples=2,
            turn_timeout_s=120,
        ),
        say=lines.append,
    )
    # the servers were the run's own: stopped with it
    assert not chat.running and not embeddings.running

    # ---- hermetic: live data and the seed are exactly as they were ----
    assert tree(live) == before and hermetic.seed_problems(seed) == []
    scratch = out / "scratch" / "tiny-r1"
    assert (scratch / "data" / "assistant.db").is_file()  # fresh state, in scratch
    reminders = sqlite3.connect(scratch / "data" / "assistant.db")
    assert reminders.execute("SELECT text, date FROM reminders").fetchall() == [
        ("print my boarding pass", "2024-05-16")
    ]
    reminders.close()
    # the conversation is kept in the thread record, in scratch too
    threads_kept = sqlite3.connect(scratch / "data" / "assistant.db")
    assert threads_kept.execute(
        "SELECT count(*) FROM thread_entries WHERE kind = 'user'"
    ).fetchone() == (4,)
    threads_kept.close()
    assert results["summary"]["blocked_network"] == [] and results["problems"] == []
    assert (out / "logs" / "tiny-r1.log").is_file()
    # the raw records kept while the run was going are gone once it has been scored
    assert not (out / suite.PARTIAL_FILE).exists()

    # ---- every model call went through the tap, to the scripted server ----
    turns = results["turns"]
    wire = [call for turn in turns for call in turn["wire"]]
    probe_posts = (
        1 + 10 + 10
    )  # the overhead probe: one to prime, then 10 direct, 10 tapped
    seen_by_model_servers = chat.paths() + embeddings.paths()
    assert len(seen_by_model_servers) == len(wire) + probe_posts
    assert all(call["status"] == 200 for call in wire)
    scripted = [t for t in turns if t["derived"]["kind"] == "thread"]
    # one answering call per turn; the calendar's list ends its turn on code's line
    # after the small call that reads whether the person asked something about it and
    # one more call, whose reply (no tool asked) is dropped; the approved reminder is
    # followed by one more call too, whose reply is dropped and the turn ends on the
    # receipt; nothing else
    assert [len(t["wire"]) for t in scripted] == [3, 1, 2, 1]
    assert [[metrics.purpose(c) for c in t["wire"]] for t in scripted] == [
        ["agent_step", "show_or_question", "agent_step"],
        ["agent_step"],
        ["agent_step", "agent_step"],
        ["agent_step"],
    ]

    # ---- R1: the first turn is cold, the rest warm ----
    r1 = results["summary"]["r1"]
    assert r1["warm"]["first_signal_s"]["n"] == 3
    assert r1["cold"]["first_signal_s"]["n"] == 1 and r1["cold_reasons"] == {
        "first_turn": 1
    }
    first = scripted[0]["derived"]
    assert (
        first["signal_kind"] == "tool_call"
        and first["t_first_signal"] < first["t_total"]
    )
    assert scripted[2]["derived"]["signal_kind"] == "approval_request"

    # ---- R2: both scripted tool turns acted; the replayed request announced and stopped
    r2 = results["summary"]["r2"]
    assert r2["n"] == 4
    assert r2["classes"]["acted"] == 2 and r2["classes"]["announce_and_stop"] == 2
    assert r2["by_position"]["replay point"]["k"] == 2
    assert r2["approved_writes_executed"]["k"] == 1
    assert r2["write_arguments_as_asked"] == {
        "k": 1,
        "n": 1,
        "p": 1.0,
        "ci": r2["write_arguments_as_asked"]["ci"],
    }
    write = scripted[2]["derived"]["write"]
    # the receipt is the confirmation: the turn's answer is the change's fact line,
    # which says it was done
    assert write["executed"] == ["add_reminder"] and write["claims_done"] is True

    # ---- R3: the planted flight number is recalled; nothing dropped or cut ----
    r3 = results["summary"]["r3"]
    assert r3["all_threads"]["probe_recall"]["k"] == 1
    assert r3["all_threads"]["silent_drop_turns"] == 0
    # the approved reminder's turn ends on its receipt, a complete turn
    assert r3["all_threads"]["cut_off_turns"] == 0
    assert [t["derived"]["cut_off"] for t in scripted] == [[], [], [], []]
    assert scripted[2]["derived"]["answer_head"] == (
        'Added: "print my boarding pass", Thursday, May 16.'
    )
    assert [t["derived"]["anchor_present"] for t in scripted] == [
        None,
        True,
        True,
        True,
    ]

    # ---- R6: the calendar turn names what a right answer states, and the reply says it
    r6 = results["summary"]["r6"]
    assert scripted[0]["label"]["answer_match"] == list(tiny.turns[0].answer_match)
    assert [t["derived"]["answer_right"] for t in scripted] == [True, None, None, None]
    assert r6["n"] == 1 and r6["right"]["k"] == 1
    assert r6["acted_with_a_right_answer"] == r6["right"]
    assert r6["by_follow_through"] == {"acted": r6["right"]}
    assert r6["by_thread"] == {"tiny": r6["right"]}

    # ---- replay points: stored history in, one request sampled twice, no private text
    points = [t for t in turns if t["derived"]["kind"] == "replay_point"]
    assert len(points) == 2 and {t["derived"]["rep"] for t in points} == {0, 1}
    for point in points:
        assert point["derived"]["answer_right"] is None  # no expected answer to grade
        assert point["user"] is None and point["result"]["text"] is None
        assert point["label"]["source"] == {"fixture_message_id": 5}
        assert point["derived"]["r2_class"] == "announce_and_stop"
        assert point["derived"]["warm"] is False
        answering = next(c for c in point["wire"] if c["has_tools"])
        assert answering["n_messages"] == 6  # system + 4 stored messages + the request
        assert answering["watch_present"] == [True, True]
    stored = (out / "results.json").read_text()
    assert "opening message of the stored session" not in stored

    # ---- the outputs ----
    manifest = results["manifest"]
    assert manifest["threads"][0] == {
        "id": "tiny",
        "turns": 4,
        "needs_tool": 2,
        "writes": 1,
        "plants": 1,
        "probes": 1,
        "tags": ["dev"],
    }
    assert manifest["seed"]["manifest_sha256"] == hermetic.manifest_digest(seed)
    assert manifest["model_server"] == {
        "model": server.MODEL,
        "file": "fake-model.gguf",
        "engine": None,  # the stand-in has no engine to ask
        "flags": ["-c", "32768"],
    }
    assert {(c["model"], c["options"]["num_ctx"]) for c in wire if c["has_tools"]} == {
        (server.MODEL, server.WINDOW)
    }
    # a new run is the one driver's, at the app's default thinking level
    assert manifest["git"]["commit"] and manifest["driver"] == "engine"
    assert manifest["thinking"] == "off"
    assert {call["think"] for call in wire if call["has_tools"]} == {False}
    assert json.loads(stored)["summary"]["r2"] == r2
    text = (out / "report.md").read_text()
    assert (
        "## Requirement rows" in text
        and "| R1 | First response signal, warm: median" in text
    )
    assert (
        "| R6 | Look-up answers that are right (scripted reads) | 1/1 = 100.0% " in text
        and "## R6 — is the look-up answer right" in text
    )
    assert "## Failing turns (2)" in text and "replay-synthetic-m5" in text
    assert "I'll open that repository" in text  # the reply head, to trace the failure
    assert (
        f"Model: `{server.MODEL}` from `fake-model.gguf`, engine version unknown, "
        "run with `-c 32768`"
    ) in text
    # a run has no server log; one stored from ollama has, and its report says how often
    # another program's request got in between ours
    assert "server_log" not in results["summary"]
    assert "Server log" not in text and "Another program's" not in text
    with_log = {
        "available": True,
        "server_starts_all_clients": 0,
        "server_starts_by_model_and_window": {},
        "requests_matched_to_this_run": 7,
        "ours_forced_full_reread": 0,
        "ours_truncated": 0,
        "others_between_ours": 3,
        "ours_after_others": 2,
    }
    summary = {**results["summary"], "server_log": with_log}
    assert (
        "Another program's requests on the model server in between ours: 3, just "
        "before 2 of our calls; turns set aside as cold for it: 0"
    ) in report.render({**results, "summary": summary})
    # a run stored before those requests were counted has no such figure to show
    del with_log["others_between_ours"]
    assert "Another program's" not in report.render({**results, "summary": summary})
    summary["server_log"] = {"available": False, "reason": "no readable log"}
    assert "Server log: not used (no readable log)" in report.render(
        {**results, "summary": summary}
    )
    overhead = results["summary"]["tap_overhead"]
    assert {name: probe["n"] for name, probe in overhead["probes"].items()} == {
        "GET /health (no model)": 20,
        "POST /v1/chat/completions, cached, one token": 10,
    }
    probes = [c for c in results["other_calls"] if c["method"] == "POST"]
    # beside the conversation, not in its place
    assert [c["place"] for c in probes] == ["side"] * 10
    assert {c["options"]["num_predict"] for c in probes} == {1}
    assert any("tiny r1 t01" in line for line in lines)

    # ---- scoring the stored run again gives the same numbers, with no model ----
    again = suite.rescore(out, say=lambda _: None)
    for part in ("r1", "r2", "r3", "r6", "health"):
        assert again["summary"][part] == results["summary"][part], part
    assert [t["derived"] for t in again["turns"]] == [t["derived"] for t in turns]
    assert again["manifest"]["rescored"] and "## Requirement rows" in (
        (out / "report.md").read_text()
    )

    # ---- a label corrected after the run reaches the stored run ----
    assert again["manifest"]["labels_corrected_since_run"] == 0
    stale = json.loads((out / "results.json").read_text())
    file_label = stale["turns"][0]["label"]
    run_with = {**file_label, "needs_tool": not file_label["needs_tool"]}
    stale["turns"][0]["label"] = run_with  # as if the thread file said so back then
    regraded = suite.regrade(stale)
    assert regraded["turns"][0]["label"] == file_label
    assert regraded["turns"][0]["label_as_run"] == run_with
    assert regraded["turns"][0]["derived"]["needs_tool"] is file_label["needs_tool"]
    assert regraded["manifest"]["labels_corrected_since_run"] == 1
    assert regraded["manifest"]["answers_expected_since_run"] == 0
    assert "Graded with 1 label(s) corrected after the run" in report.render(regraded)

    # ---- an expected answer written after the run reaches it too: the run gains the
    # row, and that is not counted as a correction of what it was graded on ----
    older = json.loads((out / "results.json").read_text())
    del older["turns"][0]["label"]["answer_match"]  # stored before the key existed
    del older["summary"]["r6"]
    gained = suite.regrade(older)
    assert gained["turns"][0]["label"] == file_label
    assert "answer_match" not in gained["turns"][0]["label_as_run"]
    assert gained["turns"][0]["derived"]["answer_right"] is True
    assert gained["summary"]["r6"] == r6
    for part in ("r1", "r2", "r3"):
        assert gained["summary"][part] == results["summary"][part], part
    assert gained["manifest"]["labels_corrected_since_run"] == 0
    assert gained["manifest"]["answers_expected_since_run"] == 1
    page = report.render(gained)
    assert "graded against 1 expected answer(s) written after the run" in page
    assert "corrected after the run" not in page

    # ---- the stored run compared with itself: a repeat, in which nothing differs ----
    comparison = compare.compare_runs([out], [out])
    assert comparison["sides"]["differs"] == {}
    assert comparison["sides"]["threads_with_other_scripts"] == []
    assert "scripts" in comparison["sides"]["same"]
    assert {row["difference"] for row in comparison["rows"]} <= {0, None}
    assert {row["p"] for row in comparison["rows"]} <= {1.0, None}
    assert cli.main(["--compare", str(out), str(out)]) == 0
    assert cli.main(["--compare", str(out), str(tmp_path / "no-such-run")]) == 2


@pytest.mark.skipif(
    sys.platform == "win32", reason="the worker protocol uses POSIX pipes"
)
def test_a_run_holds_one_thinking_level_throughout(live, tmp_path, monkeypatch):
    hermetic.freeze_seed(live)
    out = tmp_path / "run"
    stand_ins(monkeypatch, MODEL)
    results = suite.run(
        suite.Config(
            data_root=live,
            out=out,
            threads=[threads.load_all()["tiny"]],
            tier="custom",
            thinking="low",
            turn_timeout_s=120,
            measure_overhead=False,
        ),
        say=lambda _: None,
    )
    assert results["problems"] == [] and results["manifest"]["thinking"] == "low"
    turns = results["turns"]
    answering = [call for turn in turns for call in turn["wire"] if call["has_tools"]]
    assert answering and {call["think"] for call in answering} == {"low"}
    # every answering call of every turn is at that level; the one other call is the
    # small one about a list shown, thinking off
    others = [
        call
        for turn in turns
        for call in turn["wire"]
        if metrics.purpose(call) != "agent_step"
    ]
    assert [(metrics.purpose(c), c["think"]) for c in others] == [
        ("show_or_question", False)
    ]
    assert {t["derived"]["thinking"] for t in turns} == {"low"}
    assert "thinking `low`" in (out / "report.md").read_text()


def test_a_missing_seed_or_model_server_stops_the_run_before_it_starts(
    live, tmp_path, monkeypatch
):
    chat, embeddings = stand_ins(monkeypatch, MODEL)
    tiny = threads.load_all()["tiny"]
    config = suite.Config(data_root=live, out=tmp_path / "run", threads=[tiny])
    with pytest.raises(suite.SuiteError, match="--freeze-seed"):
        suite.run(config, say=lambda _: None)
    assert chat.stops == embeddings.stops == 0  # nothing was started for it
    hermetic.freeze_seed(live)

    def in_use():
        raise server.NotRunning("in_use", "another Splash on this Mac uses the model")

    monkeypatch.setattr(embeddings, "address", in_use)
    with pytest.raises(suite.SuiteError, match="another Splash on this Mac"):
        suite.run(config, say=lambda _: None)
    assert not (tmp_path / "run").exists()
    assert not chat.running and chat.stops == 1  # the one that did start is stopped


def test_the_model_servers_stop_when_the_run_breaks(live, tmp_path, monkeypatch):
    hermetic.freeze_seed(live)
    chat, embeddings = stand_ins(monkeypatch, MODEL)

    def interrupted(*args):
        assert chat.running and embeddings.running
        raise KeyboardInterrupt

    monkeypatch.setattr(suite, "_drive", interrupted)
    tiny = threads.load_all()["tiny"]
    config = suite.Config(data_root=live, out=tmp_path / "run", threads=[tiny])
    with pytest.raises(KeyboardInterrupt):
        suite.run(config, say=lambda _: None)
    assert not chat.running and not embeddings.running


def test_the_manifest_names_the_engine_that_ran(tmp_path, monkeypatch):
    chat, _ = stand_ins(monkeypatch, MODEL)
    chat.engine = tmp_path / "engine"
    chat.engine.write_text("#!/bin/sh\necho 'version: 1.2 (build 3, commit abc)' >&2\n")
    chat.engine.chmod(0o755)
    assert suite._server_facts()["engine"] == "1.2 (build 3, commit abc)"


def test_the_full_tier_repeats_until_more_than_150_tool_turns_are_sampled():
    tiny = threads.load_all()["tiny"]  # 2 tool-needing turns
    assert default_reps([tiny], "smoke") == 1
    assert default_reps([tiny], "full") == 76  # 76 x 2 = 152 > 150
    assert default_reps([tiny] * 5, "full") == 16  # 16 x 10 = 160
    assert default_reps([], "full") == 1
