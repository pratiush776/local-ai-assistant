"""The eval commands that read what is stored rather than drive a turn: the trace
review (`assistant-review`) and the options of `uv run evals`.

The review reads the daily trace files from the session's scratch trace directory
(tests/conftest.py) and keeps its notes in a scratch file per test.
"""

import importlib
import inspect
import json
import re
from pathlib import Path

import pytest

from assistant.evals import memory_eval, review, run
from assistant.trace import recorder

NEW = {
    "turn_id": "turn-new",
    "ts": "2026-11-30T09:15:00",
    "query": "what is my copay?",
    "model": "maternion/spark-x2.6:4b",
    "answer": "Your copay is $20 [memory:7].",
    "citations": ["memory:7"],
    "steps": [
        {"type": "call", "tool": "search_knowledge", "args": {"query": "copay"}},
        {
            "type": "result",
            "tool": "search_knowledge",
            "result": "Your copay is $20 [memory:7]\n" + "x" * 1000,
        },
    ],
    "model_calls": [{"id": "c1"}, {"id": "c2"}],
    "timings_ms": {"model_ms": 900, "tools_ms": 12},
    "tokens": {"steps": 2},
}
# A trace stored before the record took the turn loop's shape.
OLD = {
    "turn_id": "turn-old",
    "ts": "2024-05-15T10:00:00",
    "query": "do I like cats?",
    "route": "local",
    "label": "fact",
    "model": None,
    "retrieved": [{"id": "c9", "source": "notes.md", "preview": "…", "kept": True}],
    "kept": ["c9"],
    "answer": "You hate cats.",
    "not_found": False,
    "citations": [],
    "timings_ms": {"route_ms": 3, "total_ms": 9},
    "tokens": {},
}


@pytest.fixture
def stored(monkeypatch, tmp_path):
    """Two daily trace files (old shape, then new) and an old chunk-text sidecar."""
    traces = tmp_path / "traces"
    traces.mkdir()
    (traces / "2024-05-15.jsonl").write_text(json.dumps(OLD) + "\n")
    (traces / "2026-11-30.jsonl").write_text(json.dumps(NEW) + "\n\n")
    (traces / "chunks.jsonl").write_text(json.dumps({"cid": "c9", "text": "t"}) + "\n")
    monkeypatch.setattr(recorder, "TRACE_DIR", traces)
    monkeypatch.setattr(review, "NOTES_FILE", tmp_path / "evals" / "notes.jsonl")
    return traces


def test_the_review_reads_every_daily_trace_and_never_the_old_sidecar(stored):
    assert [r["turn_id"] for r in review.load_traces()] == ["turn-old", "turn-new"]


def test_a_trace_of_the_turn_loop_shows_its_steps_and_answer(stored, capsys):
    review.show(NEW, 2, 2)
    shown = capsys.readouterr().out

    assert "[2/2]  2026-11-30T09:15:00   model=maternion/spark-x2.6:4b" in shown
    assert "Q: what is my copay?" in shown
    call = shown.index('→ search_knowledge({"query": "copay"})')
    result = shown.index("↳ Your copay is $20 [memory:7] xxx")
    answer = shown.index("A (1 citations): Your copay is $20 [memory:7].")
    assert call < result < answer  # in the turn's order
    # the result is cut to its first PREVIEW characters, on one line
    line = next(row for row in shown.splitlines() if "↳" in row)
    assert len(line.split("↳ ", 1)[1]) == review.PREVIEW


def test_a_trace_of_the_old_shape_shows_without_error(stored, capsys):
    review.show(OLD, 1, 2)
    shown = capsys.readouterr().out

    assert "Q: do I like cats?" in shown
    assert "A (0 citations): You hate cats." in shown
    for gone in ("route=", "label=", "not_found", "c9", "KEPT"):
        assert gone not in shown


def test_the_notes_round_trip_and_the_three_modes(stored, monkeypatch, capsys):
    typed = iter(["copay answer is right", ""])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(typed))
    monkeypatch.setattr("sys.argv", ["assistant-review"])

    review.main()  # default: walk the traces with no note yet

    [row] = [json.loads(line) for line in review.NOTES_FILE.read_text().splitlines()]
    assert (row["turn_id"], row["query"], row["note"]) == (
        "turn-old",
        "do I like cats?",
        "copay answer is right",
    )
    assert review.noted_ids() == {"turn-old"}

    capsys.readouterr()
    typed = iter(["q"])
    review.main()  # the noted trace is not walked again
    assert "1 trace(s) to review" in capsys.readouterr().out

    typed = iter(["q"])
    monkeypatch.setattr("sys.argv", ["assistant-review", "--all"])
    review.main()
    assert "2 trace(s) to review" in capsys.readouterr().out

    monkeypatch.setattr("sys.argv", ["assistant-review", "--notes"])
    review.main()
    assert capsys.readouterr().out == (
        "1 notes:\n\n- do I like cats?\n    copay answer is right\n\n"
    )


def test_the_evals_command_has_no_compaction_option():
    assert "--compaction" not in inspect.getsource(run.main)
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("assistant.evals.compaction_eval")


@pytest.mark.parametrize("line", [["--help"], ["--agnet"], ["--agent", "--loop"]])
def test_an_option_the_evals_command_does_not_have_is_an_error(monkeypatch, line):
    """It used to fall through to the golden set and start it against the model."""

    def never(*args, **kwargs):
        raise AssertionError("an eval started")

    for name in ("run_golden", "load_golden"):
        monkeypatch.setattr(run, name, never)
    monkeypatch.setattr(run.agent_eval, "run", never)
    monkeypatch.setattr("sys.argv", ["evals", *line])

    with pytest.raises(SystemExit) as stopped:
        run.main()

    said = str(stopped.value)
    unknown = next(option for option in line if option not in run.OPTIONS)
    assert said.startswith(f"unknown option {unknown}; the options are: ")
    assert "--agent" in said and "--walkthrough" in said


def test_every_option_the_evals_command_reads_is_a_known_one():
    """`OPTIONS` is kept by hand: an option `main` reads and the list lacks would be
    refused as unknown."""
    source = inspect.getsource(run.main)
    read = set(re.findall(r'"(--[a-z-]+)"', source))
    assert read <= run.OPTIONS, sorted(read - run.OPTIONS)
    assert run.OPTIONS - read == set(), sorted(run.OPTIONS - read)


def test_the_memory_eval_keeps_its_own_probes_path():
    assert memory_eval.PROBES == Path("data/assets/memory/longmemeval_32.json")
    assert "PROBES = Path(" in inspect.getsource(memory_eval)
