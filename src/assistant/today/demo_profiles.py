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
}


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
