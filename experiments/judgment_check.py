"""Run only fictional examples in a temporary profile against Splash's own model.

From the checkout, use the project's Python to run experiments/judgment_check.py.
Pass --holdout to use the reserve set. Prints JSONL, one line per decision and a
summary. A model failure is never scored as silence.
"""

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from judgment_cases import cases, held_out

ROOT = Path(__file__).resolve().parents[1]


def grade(case, answer):
    if answer is None:
        return "unavailable"
    actual = answer.get("state", "quiet")
    if case.expected == "quiet":
        return "pass" if actual == "quiet" else "unwanted"
    if actual == "quiet":
        return "miss"
    if actual != case.expected:
        return "wrong" if actual == "fallback" else "miss"
    if actual == "question" and (answer.get("question") or "").count("?") != 1:
        return "wrong"
    combined = " ".join(
        answer.get(k) or "" for k in ("summary", "reason", "next_step", "question")
    )
    if not set(case.must_cite).issubset(answer.get("source_ids", [])) or not all(
        token in combined for token in case.must_say
    ):
        return "wrong"
    return "pass"


def run(batch):
    from assistant.today import logistics_choice, logistics_evidence

    totals = Counter()
    for case in batch:
        goal, events, notices, at = case.inputs()
        proof = logistics_evidence.extract(goal, events, notices, at)
        answer = (
            None
            if proof is None
            else (logistics_choice.decide(proof, events, at) or {})
        )
        label = grade(case, answer)
        totals[label] += 1
        print(
            json.dumps(
                {
                    "name": case.name,
                    "expected": case.expected,
                    "grade": label,
                    "actual": answer,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
    print(json.dumps({"total": sum(totals.values()), "results": totals}))
    return int(set(totals) != {"pass"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--holdout", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / "src"))

    def local_only(event, fields):
        # The model answers on a file of this Mac. Every other address has a port.
        if event == "socket.getaddrinfo" or (
            event == "socket.connect" and not isinstance(fields[1], str)
        ):
            raise PermissionError("The decision check uses the model on this Mac only.")

    sys.addaudithook(local_only)
    start = Path.cwd()
    with TemporaryDirectory(prefix="splash-judgment-") as trial:
        os.chdir(trial)
        try:
            for key in list(os.environ):
                if key.startswith(
                    ("ASSISTANT_", "GOOGLE_", "OPENAI_", "ANTHROPIC_", "AWS_")
                ):
                    del os.environ[key]
            os.environ.update(
                ASSISTANT_DB_PATH=str(Path(trial) / "data/assistant.db"),
                HF_HUB_OFFLINE="1",
                NO_PROXY="*",
            )
            return run(held_out() if args.holdout else cases())
        finally:
            os.chdir(start)


if __name__ == "__main__":
    raise SystemExit(main())
