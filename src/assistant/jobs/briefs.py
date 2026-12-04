"""The morning-brief job (Lesson 9.2).

The job makes the brief's four reads itself, as the turn's first step
(`brief_requests`): today's calendar, the reminders, the unread email (as previews,
through the door) and the notes saved to People overnight. The model
gets no tool in this turn, so it writes from those results or not at all, and nothing a
stranger's email says can make it call one. The brief is a job thread in the Inbox,
with a desktop notification. The PROMPT is the learner-written KERNEL — a vague brief
is a brief you turn off, so this prompt is where the quality lives.
"""

from .. import clock
from .runner import Job


def brief_requests() -> list[dict]:
    """The brief's reads, made when the job runs. The unread mail comes as previews
    (each one's sender, subject, date and first lines; the newest of the inbox, adverts
    left out): the brief judges from those, as a person scanning an inbox does, and can
    not open an email (`read_email`); the brief lists the day by date, so `find_event`'s
    title search is never needed.
    `recent_people_notes` is the harvest's 'what I learned' — the notes it saved on its
    own overnight, so every silent write is surfaced to the user in the one place they
    already open."""
    return [
        {"name": "list_events", "arguments": {"date": clock.today()}},
        {"name": "list_reminders", "arguments": {}},
        {"name": "find_emails", "arguments": {"which": "unread", "count": 6}},
        {"name": "recent_people_notes", "arguments": {}},
    ]


# --- KERNEL (learner-written, frontier-critiqued over iterations). ---
# A good brief prompt decides: what to include and in what order; what "needs my
# attention" means for email (and what to SKIP); how to report nothing; grounding
# (only tool data, never echo secrets); and format/length.
BRIEF_PROMPT = """Today's calendar, reminders and unread email, and the notes I saved to \
People on my own overnight, are read for you right after this message (list_events, \
list_reminders, find_emails, recent_people_notes). The unread email comes as \
previews: each one's sender, subject, date and first lines, not its full text; "No \
emails matched" means there is none. Using only what those results \
say — never invent events, emails, attendees, or facts, and never rate an email by how \
urgent its wording sounds — write Emma's morning brief.

Use exactly these four section headers, in this order, and print all four even when \
a section is empty:

## Today's schedule
## Needs your attention
## Reminders due today
## What I learned

Fill each section from the tools:
- Today's schedule — today's events in time order, one line each (time, title, location).
- Needs your attention — only unread email from a real person about Emma's work, \
meetings, or personal commitments that needs a reply or an action; one line each \
(who + what they need). Ignore promotions, marketing, newsletters, event offers, \
social-network notifications, security or verification codes, two-factor codes, and \
password-reset or other automated system email — do not mention them at all. When \
unsure whether a real person's email needs a reply, include it.
- Reminders due today — only reminders dated today.
- What I learned — the notes from recent_people_notes, reproduced EXACTLY as given, one \
per line, so Emma can catch anything I saved that she would not want kept. Do not reword, \
add to, or judge them.

Under an empty section write a single short line (for example "Nothing due today."). \
If a result is an error, write "Couldn't check." under its section instead: "Nothing \
due today." is only for a section whose result came back and was empty. Never print a \
verification code, 2FA code, password, or security number. Keep it plain Markdown, \
scannable, most time-sensitive first — no preamble and no sign-off."""


def morning_brief_job() -> Job:
    return Job(
        id="morning-brief",
        title="Morning brief",
        prompt=BRIEF_PROMPT,
        requests=brief_requests,
        tools=(),
        notify=True,
    )
