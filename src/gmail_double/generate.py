"""`python -m gmail_double.generate <out-file> [--count 300] [--seed 1] [--anchor 2024-05-15]`

Writes a larger mailbox in the double's input shape, for measuring result sizes. The
people are invented (made-up names at example.com, example.org and example.net). About
a fifth of the mail is sent and a quarter unread; dates spread over the 120 days before
the anchor; most bodies run 50 to 150 words and about one in ten 800 to 2,000. The same
seed gives the same bytes.
"""

import argparse
import json
import random
from datetime import date, datetime, timedelta
from pathlib import Path

OWNER = ("Robin Vale", "robin.vale@example.com")
PEOPLE = [
    ("Ada Quill", "ada.quill@example.com"),
    ("Bram Holloway", "bram.holloway@example.org"),
    ("Cleo Marsh", "cleo.marsh@example.net"),
    ("Dario Fenn", "dario.fenn@example.com"),
    ("Edie Thorne", "edie.thorne@example.org"),
    ("Felix Arden", "felix.arden@example.net"),
    ("Greta Lowe", "greta.lowe@example.com"),
    ("Hugo Pike", "hugo.pike@example.org"),
    ("Ines Corran", "ines.corran@example.net"),
    ("Jonah Wrexley", "jonah.wrexley@example.com"),
    ("Kira Dunmore", "kira.dunmore@example.org"),
    ("Lev Ashby", "lev.ashby@example.net"),
    ("Mina Calloway", "mina.calloway@example.com"),
    ("Nico Brightwater", "nico.brightwater@example.org"),
    ("Orla Finch", "orla.finch@example.net"),
    ("Pax Ember", "pax.ember@example.com"),
]
TOPICS = [
    "budget review",
    "garden party",
    "quarterly plan",
    "book club",
    "flight times",
    "dentist visit",
    "team offsite",
    "invoice question",
    "weekend hike",
    "piano lesson",
    "roof repair",
    "project kickoff",
]
OPENERS = [
    "Quick note on",
    "Following up on",
    "Thoughts about",
    "Question about",
    "Re:",
]
WORDS = [
    "the",
    "a",
    "we",
    "our",
    "plan",
    "next",
    "week",
    "meeting",
    "notes",
    "draft",
    "time",
    "place",
    "agenda",
    "share",
    "update",
    "review",
    "morning",
    "afternoon",
    "evening",
    "list",
    "items",
    "budget",
    "schedule",
    "call",
    "room",
    "ticket",
    "garden",
    "book",
    "lesson",
    "visit",
    "trip",
    "team",
    "detail",
    "idea",
    "question",
    "answer",
    "change",
    "order",
    "reply",
    "send",
    "check",
    "confirm",
    "early",
    "late",
    "soon",
    "later",
    "today",
    "tomorrow",
    "monday",
    "friday",
    "thanks",
    "please",
    "could",
    "would",
    "should",
    "maybe",
    "also",
    "still",
    "again",
    "before",
    "after",
    "during",
]
DAYS = 120
SECONDS_IN_SPAN = DAYS * 24 * 3600


def _named(person: tuple[str, str]) -> str:
    return f"{person[0]} <{person[1]}>"


def _body(rng: random.Random) -> str:
    count = rng.randint(800, 2000) if rng.random() < 0.1 else rng.randint(50, 150)
    sentences, left = [], count
    while left > 0:
        length = min(left, rng.randint(6, 16))
        sentence = " ".join(rng.choice(WORDS) for _ in range(length))
        sentences.append(sentence[0].upper() + sentence[1:] + ".")
        left -= length
    paragraphs = [" ".join(sentences[i : i + 4]) for i in range(0, len(sentences), 4)]
    return "\n\n".join(paragraphs)


def mailbox(count: int, seed: int, anchor: date) -> dict:
    rng = random.Random(seed)
    start = datetime.combine(anchor, datetime.min.time())
    emails = []
    for n in range(1, count + 1):
        roll = rng.random()
        sent, unread = roll < 0.2, 0.2 <= roll < 0.45
        other = rng.choice(PEOPLE)
        cc = [_named(p) for p in rng.sample(PEOPLE, rng.choice((0, 0, 0, 1, 2)))]
        bcc = [_named(rng.choice(PEOPLE))] if rng.random() < 0.05 else []
        when = start - timedelta(seconds=rng.randint(1, SECONDS_IN_SPAN))
        emails.append(
            {
                "id": str(n),
                "timestamp": when.isoformat(timespec="seconds"),
                "sender": _named(OWNER if sent else other),
                "recipients": [_named(other if sent else OWNER)],
                "cc": cc,
                "bcc": bcc,
                "subject": f"{rng.choice(OPENERS)} {rng.choice(TOPICS)}",
                "body": _body(rng),
                "status": "sent" if sent else "received",
                "read": not unread,
            }
        )
    return {"account_email": OWNER[1], "emails": emails}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m gmail_double.generate",
        description="Write a mailbox of invented mail for measuring result sizes.",
    )
    parser.add_argument("out", type=Path, help="the mailbox file to write")
    parser.add_argument("--count", type=int, default=300)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--anchor", type=date.fromisoformat, default=date(2024, 5, 15))
    args = parser.parse_args(argv)
    data = mailbox(args.count, args.seed, args.anchor)
    args.out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
