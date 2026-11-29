"""The persona loaders slide Emma's fixtures onto today() so the live demo stays current, and
a pinned run (today == PERSONA_ANCHOR, which conftest sets) loads them byte-for-byte unchanged.
Synthetic fixtures (not the git-ignored persona files), so this is CI-safe."""

import json

from assistant.agent import tools


def test_event_rows_slide_start_and_end_with_the_clock(monkeypatch):
    seed = {
        "events": [
            {
                "id": "1",
                "title": "Yoga",
                "start": "2024-05-14T18:00",
                "end": "2024-05-14T19:00",
            }
        ]
    }
    monkeypatch.setenv("ASSISTANT_TODAY", "2024-05-15")  # == anchor -> unchanged
    assert tools._event_rows(seed)[0][2:4] == ("2024-05-14T18:00", "2024-05-14T19:00")

    monkeypatch.setenv("ASSISTANT_TODAY", "2024-05-19")  # +4 days
    row = tools._event_rows(seed)[0]
    assert row[2] == "2024-05-18T18:00" and row[3] == "2024-05-18T19:00"


def test_inbox_slides_timestamps_with_the_clock(monkeypatch, tmp_path):
    inbox = tmp_path / "inbox.json"
    inbox.write_text(
        json.dumps(
            {
                "emails": [
                    {"id": "1", "timestamp": "2024-05-14T09:30:00", "subject": "s"}
                ]
            }
        )
    )
    monkeypatch.setattr(tools, "INBOX", inbox)
    tools._inbox_raw.cache_clear()  # drop any real-inbox read cached by an earlier test

    monkeypatch.setenv("ASSISTANT_TODAY", "2024-05-15")  # == anchor -> unchanged
    assert tools._inbox()[0]["timestamp"] == "2024-05-14T09:30:00"

    monkeypatch.setenv(
        "ASSISTANT_TODAY", "2024-05-20"
    )  # +5 days, time preserved (per call)
    assert tools._inbox()[0]["timestamp"] == "2024-05-19T09:30:00"
    tools._inbox_raw.cache_clear()  # don't leak the tmp mailbox into later tests
