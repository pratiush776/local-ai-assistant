"""The persona loaders slide Emma's fixtures onto today() so the live demo stays current, and
a pinned run (today == PERSONA_ANCHOR, which conftest sets) loads them byte-for-byte unchanged.
Synthetic fixtures (not the git-ignored persona files), so this is CI-safe. (The mailbox's
dates slide in the Gmail double: tests/gmail_double/, and the pinned day reaching it in
tests/test_email_tools.py.)"""

from assistant.tools import store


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
    assert store._event_rows(seed)[0][2:4] == ("2024-05-14T18:00", "2024-05-14T19:00")

    monkeypatch.setenv("ASSISTANT_TODAY", "2024-05-19")  # +4 days
    row = store._event_rows(seed)[0]
    assert row[2] == "2024-05-18T18:00" and row[3] == "2024-05-18T19:00"
