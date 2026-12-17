"""Check pairing and abstention on scoped fictional excerpts, using a local model."""

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def examples():
    def case(name, goal, material, technique, *, quiet=False, other=None):
        notes = [
            {"role": "technique", "id": "n3", "space": "Practice", "text": technique},
            {"role": "material", "id": "n8", "space": "Desk", "text": material},
        ]
        if other:
            notes.insert(
                0,
                {"role": "material", "id": "n1", "space": "Loose ends", "text": other},
            )
        for n in notes:
            n["available"] = "2026-12-14T17:00:00"
        return {
            "name": name,
            "goal": goal,
            "notes": notes,
            "expected": {} if quiet else {"material": "n8", "technique": "n3"},
        }

    film = "I want to put together a silent film from the market footage. The folder is a mess."
    clips = "Market footage, second camera. A close shot of the scales and a wide shot of the empty stall."
    cut = "Silent film basics. Cut the market footage from a wide shot to a detail. Play both shots once without sound."
    garden = (
        "I’d like to draw a little balcony garden plan from the window measurements."
    )
    glass = (
        "Window measurements for my balcony garden. The east sill is 85 cm by 20 cm."
    )
    plan = "Garden plan. Draw the window to scale using your measurements. Mark the sunny half in pencil."
    return [
        case(
            "competing footage",
            film,
            clips,
            cut,
            other="Market footage of ticker prices for a finance report. Charts and a countdown.",
        ),
        case("hesitating", "I haven’t started. " + garden, glass, plan),
        case(
            "casual guitar",
            "I keep meaning to turn those guitar loops into a chorus, but I get stuck scrolling.",
            "Guitar loops from the train. One riff in G, one in C.",
            "Building a chorus. Pick two guitar loops. Play the second twice and hum over it.",
        ),
        case(
            "study backlog",
            "I’m trying to remember the plant names from my botany cards, even if I get only ten minutes.",
            "Botany cards from the meadow. Yarrow, buttercup, vetch.",
            "Plant names. Sort the botany cards by leaf shape. Cover each name and say it back.",
        ),
        case(
            "stalled craft",
            "I want to finish that patchwork bag from my denim scraps. Short sessions, please.",
            "Denim scraps for the patchwork bag. Two dark cuffs and one light pocket.",
            "Patchwork layout. Arrange the denim scraps by shade. Try a pale strip at the edge.",
        ),
        case(
            "ambiguous shared nouns",
            film,
            "Market footage from the stock exchange. Price graphs from the trading terminal.",
            cut,
            quiet=True,
        ),
        case(
            "other person",
            "My roommate said, “I want to cut a silent film from my market footage.”",
            clips,
            cut,
            quiet=True,
        ),
        case(
            "done in passing",
            film + " Actually, I finished it on the train.",
            clips,
            cut,
            quiet=True,
        ),
        case(
            "no usable method",
            garden,
            glass,
            "Balcony garden plan. I liked the examples at the talk on window measurements.",
            quiet=True,
        ),
        case(
            "old interest",
            "I like silent film and market footage.",
            clips,
            cut,
            quiet=True,
        ),
        case(
            "private owner",
            film,
            "Her market footage and the editor’s borrowed shots.",
            cut,
            quiet=True,
        ),
        case(
            "unrelated advice",
            garden,
            glass,
            "Garden plan and window measurements. Fold the invoice into thirds.",
            quiet=True,
        ),
        case(
            "second thoughts",
            film + " Wait, don’t use those clips.",
            clips,
            cut,
            quiet=True,
        ),
        case(
            "incomplete note",
            garden,
            "My measurements are unavailable after the reset.",
            plan,
            quiet=True,
        ),
    ]


def run(model, batch):
    from assistant.today import personal_match

    totals = Counter()
    for c in batch:
        result = personal_match.discover(c["goal"], c["notes"], model=model)
        expected = c["expected"]
        if result is None:
            grade = "unavailable"
        elif result == expected:
            grade = "pass"
        elif not result:
            grade = "miss"
        else:
            grade = "wrong" if expected else "unwanted"
        totals[grade] += 1
        print(
            json.dumps(
                {
                    "name": c["name"],
                    "expected": expected,
                    "actual": result,
                    "grade": grade,
                    "candidate_pairs": len(
                        personal_match._pairs(c["goal"], c["notes"])
                    ),
                }
            ),
            flush=True,
        )
    print(json.dumps({"total": sum(totals.values()), "results": totals}))
    return int(set(totals) != {"pass"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--holdout", action="store_true")
    group.add_argument("--challenge", action="store_true")
    group.add_argument("--audit", action="store_true")
    group.add_argument("--discovery", action="store_true")
    group.add_argument("--probe", action="store_true")
    group.add_argument("--independent", action="store_true")
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / "src"))

    def local_only(event, fields):
        if event in ("socket.connect", "socket.getaddrinfo"):
            address = fields[1] if event == "socket.connect" else fields
            if address[:2] != ("127.0.0.1", 11434):
                raise PermissionError(
                    "The paired note check uses the local model server only."
                )

    sys.addaudithook(local_only)
    start = Path.cwd()
    with TemporaryDirectory(prefix="splash-continuity-") as trial:
        os.chdir(trial)
        try:
            for key in list(os.environ):
                if key.startswith(
                    ("ASSISTANT_", "GOOGLE_", "OPENAI_", "ANTHROPIC_", "AWS_")
                ):
                    del os.environ[key]
            os.environ.update(
                ASSISTANT_DB_PATH=str(Path(trial) / "data/assistant.db"),
                ASSISTANT_MODEL_SERVER_URL="http://127.0.0.1:11434",
                HF_HUB_OFFLINE="1",
                NO_PROXY="*",
            )
            sets = {
                "reserve": args.holdout,
                "challenge": args.challenge,
                "audit": args.audit,
                "discovery": args.discovery,
                "probe": args.probe,
                "independent": args.independent,
            }
            if batch := next((k for k, selected in sets.items() if selected), None):
                name = f"continuity_{batch}.json"
                return run(
                    args.model, json.loads((ROOT / "experiments" / name).read_text())
                )
            return run(args.model, examples())
        finally:
            os.chdir(start)


if __name__ == "__main__":
    raise SystemExit(main())
