"""Suggestion eval: does the mail scan propose the right reminder, on the right day?

    uv run evals --suggest              # one sample per email
    uv run evals --suggest --samples 3  # every sample counted, to see the model's spread

`suggest_cases.json` is the answer key: made-up emails, each with the moment it was sent
(`sent`), the day the scan reads it (`today`) and `dates`, every day that agrees with the
email's own words. An empty `dates` means nothing should be proposed: there is no
commitment of the user's, or its day has passed, or the email contradicts itself.

Each sample lands in one of five outcomes:

    right    a proposal whose date is one of `dates`
    wrong    a proposal for a real commitment, on a day the email's words rule out
    false    a proposal where nothing should be proposed
    missed   no proposal for an email that has `dates`
    silent   no proposal where nothing should be proposed

Read `wrong` and `false` first: each is a reminder the user could approve and then be
let down by. A missed commitment costs less; the suggester stays quiet when unsure.
"""

import json
from collections import Counter
from pathlib import Path

from ..jobs.suggest import Proposal, propose_reminder
from ..models import gateway

CASES = Path(__file__).with_name("suggest_cases.json")
OUTCOMES = ("right", "wrong", "false", "missed", "silent")


def load_cases() -> list[dict]:
    return json.loads(CASES.read_text())


def as_email(case: dict) -> dict:
    """The case as the mailbox would hand it to the scan: unread, received mail."""
    return {
        "id": case["id"],
        "timestamp": case["sent"],
        "sender": case["sender"],
        "subject": case["subject"],
        "body": case["body"],
        "read": False,
    }


def outcome(case: dict, proposal: Proposal | None) -> str:
    """Which of the five outcomes one sample is."""
    if proposal is None:
        return "missed" if case["dates"] else "silent"
    if not case["dates"]:
        return "false"
    return "right" if proposal.when in case["dates"] else "wrong"


def summary(counts: Counter) -> dict:
    """The counts, and the two rates read from them."""
    proposals = counts["right"] + counts["wrong"] + counts["false"]
    commitments = counts["right"] + counts["wrong"] + counts["missed"]
    return {
        **{name: counts[name] for name in OUTCOMES},
        "proposals": proposals,
        # Of what was put in front of the user, the share that would mislead them.
        "misleading": (counts["wrong"] + counts["false"]) / proposals
        if proposals
        else 0.0,
        # Of the real commitments, the share proposed on a right day.
        "caught": counts["right"] / commitments if commitments else 0.0,
    }


def run(samples: int = 1) -> dict:
    cases = load_cases()
    model = gateway.primary_model()  # the model that answers, as of this run
    counts: Counter = Counter()
    rows = []

    print(f"\nSuggestions vs {CASES.name}  (model={model}, samples={samples})\n")
    for case in cases:
        proposals = [
            propose_reminder(as_email(case), today=case["today"], model=model)
            for _ in range(samples)
        ]
        outcomes = [outcome(case, p) for p in proposals]
        counts.update(outcomes)
        proposed = ", ".join(p.when if p else "-" for p in proposals)
        expected = ", ".join(case["dates"]) or "nothing"
        rows.append(
            {
                "id": case["id"],
                "outcomes": outcomes,
                "proposed": proposed,
                "expected": expected,
                "what": [p.what if p else None for p in proposals],
                "evidence": [p.evidence if p else None for p in proposals],
            }
        )
        print(
            f"  {'/'.join(outcomes):<8} {case['id']:<38} proposed {proposed:<12}"
            f" expected {expected}"
        )
        if set(outcomes) & {"wrong", "false"}:
            # What the day was worked out from, beside the words the key points at.
            copied = next(p.evidence for p in proposals if p)
            print(
                f"           copied {copied!r}; the key's words {case.get('phrase')!r}"
            )

    result = summary(counts)
    print(
        f"\n  proposals {result['proposals']}:  right {result['right']}  "
        f"wrong date {result['wrong']}  false {result['false']}"
    )
    print(
        f"  no proposal:  missed {result['missed']}  rightly silent {result['silent']}"
    )
    print(
        f"  of the proposals, {result['misleading']:.0%} would mislead "
        "(a wrong date, or nothing to propose)"
    )
    print(
        f"  of the real commitments, {result['caught']:.0%} were proposed on a right day\n"
    )
    return result | {"model": model, "samples": samples, "rows": rows}
