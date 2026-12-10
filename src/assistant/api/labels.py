"""The sentence the screen shows while a tool runs, by tool name: a look-up, or a change
being made after the user's yes."""

WORKING = "Working…"

LABELS = {
    "list_events": "Checking your calendar…",
    "find_event": "Checking your calendar…",
    "add_event": "Adding the event…",
    "update_event": "Changing the event…",
    "delete_event": "Deleting the event…",
    "create_calendar_event": "Adding the event and sending the invitations…",
    "list_reminders": "Checking your reminders…",
    "add_reminder": "Adding the reminder…",
    "add_reminder_from_now": "Adding the reminder…",
    "update_reminder": "Changing the reminder…",
    "delete_reminder": "Deleting the reminder…",
    "find_emails": "Searching your email…",
    "read_email": "Reading an email…",
    "mark_emails": "Changing your emails…",
    "screen": "Moving around the app…",
    "list_drafts": "Checking your drafts…",
    "draft_email": "Writing a draft…",
    "update_draft": "Changing the draft…",
    "delete_draft": "Deleting the draft…",
    "search_knowledge": "Searching your files…",
    "deep_search": "Searching your files…",
    "delete_file": "Deleting the file…",
    "find_people": "Looking through your people…",
    "recent_people_notes": "Looking through your people…",
    "add_person": "Adding them to People…",
    "update_person": "Changing People…",
    "delete_person": "Removing them from People…",
    "web_search": "Searching the web…",
    "web_fetch": "Reading the page…",
    "calculate": "Working it out…",
    "shift_date": "Working it out…",
    "days_between": "Working it out…",
    "current_time": "Checking the time…",
}


def label(name: str) -> str:
    """The sentence for the tool `name`, or `WORKING` for a tool not in the table."""
    return LABELS.get(name, WORKING)
