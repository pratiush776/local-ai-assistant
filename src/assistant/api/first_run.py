"""One protected conversation before the personal desktop is unlocked."""

from pathlib import Path

from starlette.responses import JSONResponse

from assistant.conversations import store
from assistant.today.live import desktop_name


class FirstRun:
    """One server owns the personal profile lock. Completion outlives the chat."""

    def __init__(self, path: Path):
        self.thread_id = self._open(path)

    @staticmethod
    def _open(path: Path) -> str | None:
        with store.connect(path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS desktop_onboarding(
                id INTEGER PRIMARY KEY CHECK(id=1), thread_id TEXT, complete INTEGER NOT NULL)""")
            marker = db.execute(
                "SELECT * FROM desktop_onboarding WHERE id=1"
            ).fetchone()
            if marker and marker["complete"]:
                return None

            tables = {
                r[0]
                for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if marker:
                # Only the marked conversation may resume a required introduction.
                # A missing thread (for example, after expiry) needs a new one.
                if (
                    "intro_guide" in tables
                    and db.execute(
                        """SELECT 1 FROM intro_guide g JOIN conversations c USING(thread_id)
                       WHERE thread_id=? AND g.state IN ('active','declined')
                       AND c.status!='deleted'""",
                        (marker["thread_id"],),
                    ).fetchone()
                ):
                    return marker["thread_id"]
            else:
                # Migrate once. An optional later conversation must never put
                # someone who already completed setup behind the gate again.
                completed = (
                    "intro_guide" in tables
                    and db.execute(
                        "SELECT 1 FROM intro_guide WHERE state IN ('finished','declined') LIMIT 1"
                    ).fetchone()
                )
                # An empty greeting has a bookkeeping row but is not an answer.
                saved = (
                    "owner_notes" in tables
                    and db.execute(
                        "SELECT 1 FROM owner_notes WHERE kind!='name' LIMIT 1"
                    ).fetchone()
                )
                if completed or desktop_name(db) or saved:
                    db.execute("INSERT INTO desktop_onboarding VALUES(1,NULL,1)")
                    return None
                # Keep a genuine draft. A legacy thread with no answers stays
                # in history and the new welcome begins with the name prompt.
                if "intro_guide" in tables:
                    row = db.execute("""SELECT thread_id FROM intro_guide JOIN conversations USING(thread_id)
                        WHERE state='active' AND sources!='{}' AND status!='deleted'
                        ORDER BY intro_guide.rowid DESC LIMIT 1""").fetchone()
                    if row:
                        db.execute(
                            "INSERT INTO desktop_onboarding VALUES(1,?,0)", (row[0],)
                        )
                        return row[0]
        return store.create_thread(
            title="Getting to know you",
            meeting=True,
            guided=True,
            initial=True,
            db_path=path,
        )


class DuringSetup:
    """Restrict requests to this introduction, its live stream and voice."""

    def __init__(self, app, setup: FirstRun, prefix: str):
        self.app = app
        self.setup = setup
        self.prefix = prefix

    async def __call__(self, scope, receive, send):
        ident = self.setup.thread_id
        if (
            ident
            and scope["type"] == "http"
            and scope["path"].startswith(self.prefix + "/")
        ):
            path = scope["path"][len(self.prefix) :]
            thread = f"/threads/{ident}"
            meeting = f"/meeting/{ident}"
            allowed = (
                (
                    scope["method"] == "GET"
                    and path
                    in {
                        "/profile",
                        "/settings",
                        "/status",
                        "/voice",
                        "/features",
                        thread,
                        thread + "/events",
                        thread + "/speech",
                        meeting,
                    }
                )
                or (
                    scope["method"] == "POST"
                    and path
                    in {
                        thread + "/messages",
                        thread + "/stop",
                        thread + "/take-back",
                        thread + "/speech/played",
                        meeting + "/finish",
                        meeting + "/portrait",
                        "/voice/transcribe",
                        "/voice/timings",
                    }
                )
                or path.startswith("/voice/listen/")
            )
            if not allowed:
                await JSONResponse({"error": "setup_required"}, status_code=409)(
                    scope, receive, send
                )
                return
        await self.app(scope, receive, send)
