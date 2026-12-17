"""Ready-to-use choices for Mira's fictional day. None authorize a nudge."""

from datetime import datetime, time, timedelta

from . import personal_timing
from .findings import Finding, Initiative, Personal, Source, fingerprint


def _preference(idea: str, text: str) -> dict:
    return {
        "author": "owner",
        "profile": "demo-mira",
        "applies_on": "2026-12-16",
        "text": text,
        "idea": idea,
        "use": "today_options",
        "allowed": True,
    }


# Fictional owner statements and their reviewed scope. No inference from chat,
# Space membership or mail. These grants are separate from access to the notes.
PREFERENCES = [
    _preference(
        "sketch",
        "I sketch buildings for fun. Add a little light and shadow study to "
        "Wednesday’s ideas. I’ll pick it up if I feel like drawing.",
    ),
    _preference(
        "music",
        "I love spotting layers in songs I already know. Put a listening game "
        "in Wednesday’s ideas, but don’t remind me about it.",
    ),
]


def _allowed(context: dict, idea: str) -> bool:
    preferences = context.get("preferences")
    profile = context.get("profile")
    if (
        context.get("fictional") is not True
        or not isinstance(profile, dict)
        or not isinstance(preferences, list)
    ):
        return False
    matches = [p for p in preferences if isinstance(p, dict) and p.get("idea") == idea]
    if len(matches) != 1:
        return False
    choice = matches[0]
    return (
        choice.get("allowed") is True
        and choice.get("author") == "owner"
        and choice.get("use") == "today_options"
        and choice.get("profile") == profile.get("id") == "demo-mira"
        and choice.get("applies_on") == context.get("local_date") == "2026-12-16"
        and isinstance(choice.get("text"), str)
        and bool(choice["text"].strip())
    )


def proposals(context: dict, *, bridge_ready: bool) -> list[dict]:
    """Return fresh, unscheduled options. The caller verifies the quiz grant."""
    options = []
    if bridge_ready:
        options.append(
            {
                "id": "bridge",
                "title": "Bridge practice",
                "summary": "Two questions from your bridge notes.",
                "minutes": 5,
                "reason": "You asked for short practice before Friday’s structures exam.",
                "steps": [],
            }
        )
    if _allowed(context, "sketch"):
        options.append(
            {
                "id": "sketch",
                "title": "One door, two moods",
                "summary": "Draw the same door in two lights.",
                "minutes": 8,
                "reason": "Here’s a light and shadow study for your building sketches.",
                "steps": [
                    "Draw two matching doorways side by side, each the size of a stamp.",
                    "Give one a pool of light inside. Let a long shadow spill out of the other.",
                    "Circle the door you’d open and label the detail that made you choose it.",
                ],
            }
        )
    if _allowed(context, "music"):
        options.append(
            {
                "id": "music",
                "title": "Inside a chorus",
                "summary": "Hear a familiar song in layers.",
                "minutes": 4,
                "reason": "You like finding hidden layers in songs you know. Try following just one.",
                "steps": [
                    "Play the first chorus of a favorite song. Pick one sound behind the melody.",
                    "Skip to the last chorus. Does that sound grow, fade or stay the same?",
                    "Give it a one-line review, like “The extra voices make it feel like a crowd.”",
                ],
            }
        )
    return options


def explain_option(
    context: dict, at: datetime, facts: dict, idea: dict
) -> Finding | None:
    """Keep requested exercises distinct from newly discovered project work."""
    if not _allowed(context, idea["id"]):
        return None
    pref = next(p for p in context["preferences"] if p["idea"] == idea["id"])
    until = datetime.combine(at.date() + timedelta(days=1), time.min)
    timing = personal_timing.explain(
        key=idea["id"],
        at=at,
        until=until,
        minutes=idea["minutes"],
        free=facts["minutes_free"],
        items=facts["items"],
    )
    return Finding(
        kind="personal",
        id="option-" + idea["id"],
        idea_id=idea["id"],
        version=fingerprint([pref, idea, timing]),
        expires_at=until.isoformat(),
        summary=idea["title"] + ". " + idea["summary"],
        sources=[
            Source(title="Your request", text=pref["text"]),
            Source(title="Built-in exercise", text=" ".join(idea["steps"])),
        ],
        initiative=Initiative(surface="context", reason=idea["reason"] + " " + timing),
        personal=Personal(
            title=idea["title"],
            material=idea["summary"],
            minutes=idea["minutes"],
            timing=timing,
            steps=idea["steps"],
        ),
    )
