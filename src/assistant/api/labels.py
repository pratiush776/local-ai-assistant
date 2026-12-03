"""The sentence the screen shows while a tool runs, by tool name."""

WORKING = "Working…"

LABELS = {
    "list_events": "Checking your calendar…",
    "find_event": "Checking your calendar…",
    "list_reminders": "Checking your reminders…",
    "search_emails": "Reading your mail…",
    "get_unread_emails": "Reading your mail…",
    "get_email": "Reading your mail…",
    "list_drafts": "Checking your drafts…",
    "draft_email": "Writing a draft…",
    "update_draft": "Writing a draft…",
    "search_knowledge": "Searching your files…",
    "deep_search": "Searching your files…",
    "find_people": "Looking through your people…",
    "recent_people_notes": "Looking through your people…",
    "web_search": "Searching the web…",
    "web_fetch": "Reading the page…",
    "calculate": "Working it out…",
    "shift_date": "Working it out…",
    "days_between": "Working it out…",
}


def label(name: str) -> str:
    """The sentence for the tool `name`, or `WORKING` for a tool not in the table."""
    return LABELS.get(name, WORKING)
