"""The generated mailbox, and the package standing on its own."""

import json
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from gmail_double import generate
from gmail_double.mailbox import load
from gmail_double.tools import Double

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "gmail_double"


def test_the_generator_gives_the_same_bytes_for_a_seed_and_the_double_loads_them(
    tmp_path,
):
    first, second, other = (tmp_path / n for n in ("a.json", "b.json", "c.json"))
    subprocess.run(
        [sys.executable, "-m", "gmail_double.generate", str(first)],
        cwd=tmp_path,
        check=True,
        timeout=60,
    )
    generate.main([str(second), "--count", "300", "--seed", "1"])
    generate.main([str(other), "--seed", "2"])
    assert first.read_bytes() == second.read_bytes() != other.read_bytes()

    emails = json.loads(first.read_text())["emails"]
    assert len(emails) == 300
    sent = sum(e["status"] == "sent" for e in emails)
    unread = sum(not e["read"] for e in emails)
    long = sum(len(e["body"].split()) >= 800 for e in emails)
    assert 40 <= sent <= 80 and 50 <= unread <= 100 and 15 <= long <= 50
    assert all(50 <= len(e["body"].split()) <= 2000 for e in emails)
    addresses = [
        a for e in emails for a in [e["sender"], *e["recipients"], *e["cc"], *e["bcc"]]
    ]
    assert all(
        re.fullmatch(r".+ <[a-z.]+@example\.(com|org|net)>", a) for a in addresses
    )
    anchor = datetime(2024, 5, 15)
    times = [datetime.fromisoformat(e["timestamp"]) for e in emails]
    assert all(anchor - timedelta(days=120) <= t < anchor for t in times)

    d = Double(load(first))
    assert (
        d.search_threads({"view": "THREAD_VIEW_IDS_ONLY"})["resultCountEstimate"]
        == "300"
    )
    assert generate.mailbox(5, 1, date(2024, 5, 15)) == generate.mailbox(
        5, 1, date(2024, 5, 15)
    )


def test_nothing_in_the_package_imports_the_assistant():
    importing = re.compile(r"^\s*(?:from|import)\s+assistant(?:[.\s,]|$)", re.MULTILINE)
    files = list(PACKAGE.rglob("*.py"))
    assert files
    assert [p.name for p in files if importing.search(p.read_text())] == []
    assert importing.search("from assistant.mcp import hub\n")
    assert not importing.search("from gmail_double import tools\n")
