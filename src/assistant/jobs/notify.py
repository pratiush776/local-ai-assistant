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


def notify(title: str, body: str) -> None:
    """Fire a desktop notification. macOS via osascript; a no-op (logged) elsewhere."""
    if sys.platform != "darwin":
        log.info("desktop notification (no-op on %s): %s", sys.platform, title)
        return
    shown = preview(body)

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"')

    script = f'display notification "{esc(shown)}" with title "{esc(title)}"'
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=5)
    except Exception:
        log.exception("desktop notification failed")
