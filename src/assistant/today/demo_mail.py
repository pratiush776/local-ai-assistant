"""Sample messages for a disconnected product profile.

Mail and chat read this through the usual local Gmail double. This is separate
from permission to read mail overnight. No change to the morning's grants, no
copying conversation or Knowledge records into a different source.
"""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from assistant import clock
from assistant.mcp import demo

from . import demo_profiles
from .morning import Morning


def seed(work: Path, morning: Morning) -> None:
    """Create only the standard fallback mailbox in a fresh, isolated product profile."""
    work = work.resolve()
    target = work / demo.MAILBOX
    db = work / "data/assistant.db"
    if (
        work != Path.cwd()
        or not (work / ".splash-mira").is_file()
        or (work / "connections.json").exists()
        or target.resolve() != target
        or db.resolve() != db
    ):
        raise ValueError("Use a separate, disconnected demo profile.")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
        identity = demo_profiles.identity(con)
        if identity not in demo_profiles.PRODUCT_PROFILES:
            raise ValueError(
                "This mailbox belongs only to the fictional Ren or Maya profiles."
            )

    # The double shifts naive UTC timestamps from its anchor to the pinned day.
    # Keep all messages on their original dates even if serving a later day.
    day = demo_profiles.section(identity, "morning")["local_date"]
    anchor = datetime.fromisoformat(clock.PERSONA_ANCHOR) + (
        datetime.fromisoformat(day) - datetime.fromisoformat(morning.at[:10])
    )
    account = identity.removeprefix("demo-") + "@example.invalid"
    received = {"recipients": [account], "cc": [], "bcc": [], "status": "received"}
    if identity == "demo-maya":
        latest = anchor.replace(hour=12, minute=17)
        messages = [
            {
                **received,
                **item,
                "timestamp": (latest - timedelta(minutes=35 * i)).isoformat(),
            }
            for i, item in enumerate(demo_profiles.section(identity, "inbox"))
        ]
    else:
        messages = [
            {
                **received,
                "id": "ren-soup",
                "timestamp": anchor.replace(hour=12, minute=17).isoformat(),
                "sender": "Pip <pip@example.invalid>",
                "subject": "Soup at The Red Door",
                "body": "Hi Ren, see you at The Red Door at 6 tonight for soup. I'll save us a table by the window.\n\nPip",
                "read": False,
            },
            {
                **received,
                "id": "ren-shift",
                "timestamp": (anchor - timedelta(hours=3)).isoformat(),
                "sender": "Oriole Theatre <boxoffice@oriole.example.invalid>",
                "subject": "Wednesday box office shift",
                "body": "Thanks for covering the box office, Ren. You're on from noon to 4:30 pm on Wednesday at Oriole Theatre.",
                "read": True,
                "starred": True,
            },
        ]
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as stream:
        json.dump({"account_email": account, "emails": messages}, stream)
