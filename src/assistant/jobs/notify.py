"""The desktop notification a background job fires when it has something to show, so
it is noticed without the app in focus."""

import logging
import re
import subprocess
import sys

log = logging.getLogger(__name__)


def preview(body: str) -> str:
    """The one line of `body` a notification shows: the first line that is not a
    Markdown heading (a heading only names a section), without its list marker and
    its bold marks; a heading's text when there is nothing else."""
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    first = next((line for line in lines if not line.startswith("#")), None)
    if first is None:
        first = lines[0].lstrip("#").strip() if lines else ""
    first = re.sub(r"^[-*•]\s+", "", first)
    return first.replace("**", "").replace("__", "")[:200]


def supported() -> bool:
    return sys.platform == "darwin"


def post(title: str, body: str) -> bool:
    """Whether osascript accepted the command. A timeout or signal leaves that unknown."""
    if not supported():
        return False
    shown = preview(body)

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"')

    script = f'display notification "{esc(shown)}" with title "{esc(title)}"'
    result = subprocess.run(["osascript", "-e", script], check=False, timeout=5)
    # Termination by a signal can happen after macOS accepts the request.
    # Report the same uncertainty as a timeout so polls cannot repeat it.
    if result.returncode < 0:
        raise subprocess.SubprocessError("Notification process interrupted")
    return result.returncode == 0


def notify(title: str, body: str) -> None:
    """Best-effort notification for the existing background jobs."""
    if not supported():
        log.info("desktop notification (no-op on %s): %s", sys.platform, title)
        return
    try:
        post(title, body)
    except Exception:
        log.exception("desktop notification failed")
