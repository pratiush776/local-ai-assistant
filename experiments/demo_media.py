"""Small offline artwork from the Storage design, only for the disposable Ren demo.

The clips animate the illustration layers at 24 fps. These are sample assets, not
model outputs or quality benchmarks. Use the normal chat and media records so a
viewer can edit, play, keep or remove any version without a mock UI.
"""

import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from assistant.api import app
from assistant.conversations import attachments, record, store
from assistant.machine import Machine
from assistant.media import jobs
from assistant.today import decision_notes, demo_profiles

ART = Path(__file__).resolve().with_name("demo-media")
# Days since the last message, pin status, and each change from the previous image.
EXAMPLES = (
    (
        "Paper boat",
        22,
        False,
        (
            "Add a low sun and warm the water to apricot.",
            "Add two birds above the ridge and soften the sky.",
            "Let the boat drift right on gentle ripples for four seconds.",
        ),
    ),
    (
        "Blue hour",
        15,
        True,
        (
            "Add a setting sun behind the mountains.",
            "Deepen the blues and add birds over the lake.",
            "Animate four seconds of twilight as the sun goes down.",
        ),
    ),
    (
        "Alpine lake",
        8,
        False,
        (
            "Put the sun in the gap between the peaks.",
            "Add two birds and give the light a golden tint.",
        ),
    ),
)


def _chat(db, path, tid, title, last, pinned, prompts):
    # Completed fictional chats have no pending extraction or rendering work.
    first = last - timedelta(minutes=len(prompts))
    saved = (last + timedelta(hours=6)).isoformat()
    db.execute(
        """INSERT INTO conversations
        (thread_id,title,status,pinned,created_at,last_message_at,retired_at,extracted_at)
        VALUES(?,?,'retired',?,?,?,?,?)""",
        (tid, title, pinned, first.isoformat(), last.isoformat(), saved, saved),
    )
    stem = title.lower().replace(" ", "-")
    folder = attachments.folder_for_review(tid, db_path=path)
    if folder is None:
        raise ValueError("Use the demo's own media folder.")

    def asset(suffix, at):
        data = (ART / (stem + suffix)).read_bytes()
        key = attachments.save(tid, data, db_path=path)["id"]
        os.utime(folder / key, (at.timestamp(), at.timestamp()))
        return key

    source = asset("-0.png", first)
    for index, prompt in enumerate(prompts, 1):
        video = index == 3
        turn = record.new_turn_id()
        start = (first + timedelta(minutes=index - 1)).isoformat()
        finish = first + timedelta(minutes=index)
        output = asset(".mp4" if video else f"-{index}.png", finish)
        user = {
            "text": prompt,
            "surface": "web",
            "attachments": attachments.described(tid, [source], db_path=path),
            "animate" if video else "edit": True,
        }
        record._insert(db, tid, turn, record.USER, user, start)
        job = jobs._insert(
            db,
            tid,
            turn,
            prompt,
            "4" if video else "medium",
            jobs.PIECE_STEPS if video else 8,
            kind=jobs.VIDEO if video else jobs.KIND,
            source_ids=(source,),
            hashes=jobs.source_hashes(tid, [source], db_path=path),
        )
        line = "Your clip is ready." if video else "Your edit is ready."
        db.execute(
            """UPDATE media_jobs SET state='done', step=steps, held=NULL,
            stage=?, made_at=?, started_at=?, ended_at=?, attachment_id=?, done_line=?
            WHERE id=?""",
            (
                "joining" if video else "drawing",
                start,
                start,
                finish.isoformat(),
                output,
                line,
                job.id,
            ),
        )
        answer = {
            "text": line,
            "requests": [],
            "stop_reason": "stop",
            "tokens_read": None,
            "tokens_written": None,
            "interrupted_after": None,
        }
        record._insert(db, tid, turn, record.ASSISTANT, answer, finish.isoformat())
        source = output


def seed(work: Path, machine: Machine) -> None:
    """Seed once, including when an older demo resumes. Never undo a deletion."""
    work = work.resolve()
    path = work / "data/assistant.db"
    settings = path.parent / app.SETTINGS_FILE
    if (
        work != Path.cwd()
        or not (work / ".splash-mira").is_file()
        or (work / "connections.json").exists()
        or path.resolve() != path
        or settings.resolve() != settings
        or (path.parent / attachments.FOLDER).is_symlink()
    ):
        raise ValueError("Use a separate, disconnected demo profile.")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if (
            not decision_notes.product_enabled(db)
            or demo_profiles.identity(db) not in demo_profiles.PRODUCT_PROFILES
        ):
            raise ValueError(
                "Media samples require an isolated fictional product profile."
            )

    # Initialize both schemas before the single transaction that publishes all
    # three chats and the seed marker. Storage uses real elapsed time, not the
    # stepped morning clock. Age the examples without changing the user's chats.
    with store.connect(path):
        pass
    created = []
    try:
        with jobs._connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS demo_media_seed (id INTEGER PRIMARY KEY)"
            )
            if not db.execute(
                "INSERT OR IGNORE INTO demo_media_seed VALUES (1)"
            ).rowcount:
                return
            now = datetime.now(UTC)
            for title, age, pinned, prompts in EXAMPLES:
                tid = uuid4().hex[:12]
                created.append(tid)
                _chat(db, path, tid, title, now - timedelta(days=age), pinned, prompts)
            pictures = machine.pictures
            if (
                not settings.exists()
                and pictures
                and (jobs.usable(pictures) or jobs.edit_usable(pictures))
            ):
                app._save_settings(
                    {"model": machine.chat.default, "pictures_on": True}, path
                )
    except BaseException:
        for tid in created:
            attachments.remove(tid, db_path=path)
        raise
