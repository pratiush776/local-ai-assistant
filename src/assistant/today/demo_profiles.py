"""Reviewed fixtures only. Never resolve a path or a grant from owner input."""

import json
from functools import cache
from pathlib import Path

DEFAULT = "demo-mira"
PACKS = {
    "demo-rowan": Path(__file__).with_name("rowan.json"),
    "demo-nell": Path(__file__).with_name("nell.json"),
    "demo-imani": Path(__file__).with_name("imani.json"),
    "demo-sol": Path(__file__).with_name("sol.json"),
    "demo-jules": Path(__file__).with_name("jules.json"),
    "demo-tavi": Path(__file__).with_name("tavi.json"),
    "demo-ren": Path(__file__).with_name("ren.json"),
    "demo-maya": Path(__file__).with_name("maya.json"),
}


PRODUCT_PROFILES = frozenset({"demo-ren", "demo-maya"})


def identity(db) -> str | None:
    row = db.execute(
        "SELECT context FROM morning_demo WHERE id=1 AND json_valid(context)"
    ).fetchone()
    if not row:
        return None
    data = json.loads(row[0])
    if not isinstance(data, dict) or data.get("fictional") is not True:
        return None
    profile = data.get("profile")
    if not isinstance(profile, dict):
        return None
    key = profile.get("id")
    if key == DEFAULT:
        return key
    if isinstance(key, str) and key in PACKS:
        approved = _identity_fields(key)
        if all(
            data.get(k) == approved[k] for k in ("scenario", "profile", "time_zone")
        ):
            return key
    return None


@cache
def _identity_fields(key: str) -> dict:
    # Registered files are packaged fixtures. Cache only the expected
    # identity, never a live permission, goal, note or derived result.
    approved = section(key, "morning")
    return {k: approved[k] for k in ("scenario", "profile", "time_zone")}


def section(key: str, name: str) -> dict:
    """An unregistered identity must never inherit the default person's material."""
    if key not in PACKS:
        raise ValueError("Unknown fictional profile.")
    data = json.loads(PACKS[key].read_text())
    if data["morning"]["profile"]["id"] != key:
        raise ValueError("Mismatched fictional profile.")
    return data[name]


def seed_chat(db):
    """Publish one completed sample conversation in the first setup transaction.

    The chat is the only copy of the commitment available to Today. Deleting
    it removes the project. Its replies never enter the memory harvest.
    """
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    from assistant.conversations import record

    from . import decision_notes

    if (
        not db.in_transaction
        or identity(db) != "demo-maya"
        or not decision_notes.product_enabled(db)
        or decision_notes._exists(db, "today_preparation")
    ):
        raise ValueError("Use a new, disconnected Maya profile.")
    chat = section("demo-maya", "chat")
    thread = uuid4().hex[:12]
    start = datetime.now(UTC) - timedelta(days=1)
    end = start + timedelta(minutes=len(chat["turns"]))
    db.execute(
        """INSERT INTO conversations
        (thread_id,title,status,pinned,created_at,last_message_at,retired_at,extracted_at)
        VALUES(?,?,'retired',1,?,?,?,?)""",
        (
            thread,
            chat["title"],
            start.isoformat(),
            end.isoformat(),
            end.isoformat(),
            end.isoformat(),
        ),
    )
    for index, item in enumerate(chat["turns"]):
        turn = record.new_turn_id()
        at = start + timedelta(minutes=index)
        record._insert(
            db,
            thread,
            turn,
            record.USER,
            {"text": item["user"], "surface": "web"},
            at.isoformat(),
        )
        record._insert(
            db,
            thread,
            turn,
            record.ASSISTANT,
            {
                "text": item["reply"],
                "requests": [],
                "stop_reason": "stop",
                "tokens_read": None,
                "tokens_written": None,
                "interrupted_after": None,
            },
            (at + timedelta(minutes=1)).isoformat(),
        )
