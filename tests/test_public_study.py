"""One opt-in public comparison. No network, credentials, real profiles or models."""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
import test_continuity as base
import test_morning_api as api

from assistant.today import morning, week_reply
from assistant.today import public_study as study
from assistant.tools.tool import Failure, ToolResult

ready = api.ready
demo = api.demo
trial = base.trial

A, B = study.TOPICS["frames"].reading_list
LEFT = "Rigid beam connections allow frames to resist lateral loads."
RIGHT = "A rigid connection can resist sideways loads through bending of the beams and columns."
IDEA = "Rigid connections allow columns and beams to resist lateral loads."


def finding(demo):
    return next(
        (f for f in morning.access(demo).morning.findings if f.kind == "study"), None
    )


@pytest.fixture
def tools(monkeypatch, trial):
    seen = []

    def search(*, query):
        seen.append(query)
        hits = [
            SimpleNamespace(id=url, text="This is a search snippet only.")
            for url in [A, A, "https://example.invalid/page", B]
        ]
        return ToolResult("", data={"evidence": hits})

    def fetch(*, url, query):
        seen.append(url)
        return ToolResult(
            "",
            data={"evidence": [SimpleNamespace(id=url, text={A: LEFT, B: RIGHT}[url])]},
        )

    def ask(model, task, instruction, data, fields):
        return replies[task]

    replies = {
        "check_local_coverage": {"coverage": "one"},
        "check_public_subject": {"matches": True},
        "check_other_notes": {"alternative": False},
        "select_public_examples": {"first": "1.1", "second": "2.1"},
        "explain_public_examples": {"explanation": IDEA},
        "verify_public_examples": {"supported": True, "conflict": False},
    }
    monkeypatch.setattr(
        study,
        "web",
        SimpleNamespace(
            web_search=SimpleNamespace(run=search), web_fetch=SimpleNamespace(run=fetch)
        ),
    )
    monkeypatch.setattr(study.investigate, "_ask", ask)
    return seen, replies


def test_explicit_run_and_read_only_reuse(demo, tools):
    before = base.unchanged()
    seen, _ = tools
    old = finding(demo)
    assert not old.web and not seen
    assert study.prepare(demo)
    current = finding(demo)
    assert current.version != old.version and current.web.insight == IDEA
    assert [s.url for s in current.sources if s.url] == [A, B]
    assert "search snippet" not in str(current)
    assert week_reply._answers(current)["requirement"].startswith(old.sources[0].text)
    assert IDEA not in week_reply._answers(current)["notes"]
    assert IDEA in week_reply._answers(current)["example"]
    assert "instructor" in week_reply._answers(current)["example"]
    assert finding(demo) == current
    assert seen == [*study.TOPICS["frames"].queries, A, B]
    assert base.unchanged() == before
    assert study.prepare(demo, forget_only=True)
    assert finding(demo) == old and len(seen) == 4


@pytest.mark.parametrize("action", ["revoke", "change", "next", "expired", "invalid"])
def test_expire_and_forget(demo, tools, action):
    assert study.prepare(demo)
    if action == "next":
        api.execute("""UPDATE morning_demo SET progress='{"offset":1}'""")
    elif action == "revoke":
        api.execute("UPDATE morning_demo SET granted=0")
    elif action == "change":
        api.execute("UPDATE week_sources SET allowed=0 WHERE kind='study'")
    else:
        field, value = (
            ("$.note.checked_on", "2001-06-11")
            if action == "expired"
            else ("$.links[0].url", "javascript:alert(0)")
        )
        with closing(sqlite3.connect(demo)) as db, db:
            db.execute(
                "UPDATE week_work SET result=json_set(result,?,?) WHERE kind='public-study'",
                (field, value),
            )
    assert not (finding(demo) and finding(demo).web)
    if action in ("change", "revoke"):
        with closing(sqlite3.connect(demo)) as db:
            assert not db.execute(
                "SELECT 1 FROM week_work WHERE kind='public-study'"
            ).fetchone()


@pytest.mark.parametrize("value", ["two", "uncertain", None])
def test_complete_or_uncertain_does_not_search(demo, tools, value):
    seen, replies = tools
    replies["check_local_coverage"] = {"coverage": value} if value else None
    assert not study.prepare(demo) and not seen
    assert not finding(demo).web


@pytest.mark.parametrize(
    "fault",
    [
        "same",
        "invented",
        "conflict",
        "missing",
        "unsupported",
        "unavailable",
        "copied",
        "withdraw",
    ],
)
def test_nothing_weak_reaches_the_brief(fault, demo, tools, monkeypatch):
    seen, replies = tools
    if fault == "same":
        replies["select_public_examples"]["first"] = "2.1"
    if fault == "invented":
        replies["select_public_examples"]["second"] = "2.9"
    if fault == "conflict":
        replies["verify_public_examples"]["conflict"] = True
    if fault == "missing":
        replies["verify_public_examples"] = None
    if fault == "unsupported":
        replies["explain_public_examples"]["explanation"] = (
            "Paint the front door green."
        )
    if fault == "copied":
        monkeypatch.setitem(globals(), "RIGHT", LEFT)
    if fault in ("unavailable", "withdraw"):

        def stop(**kw):
            if fault == "withdraw":
                api.execute("UPDATE morning_demo SET granted=0")
            raise Failure("offline")

        monkeypatch.setattr(study.web.web_fetch, "run", stop)
    assert not study.prepare(demo)
    assert seen and not (finding(demo) and finding(demo).web)


def test_no_permission_or_no_gap_blocks_before_search(demo, tools):
    seen, _ = tools
    api.execute(
        """UPDATE week_work SET result='["diagonal brace","wood panel"]' WHERE kind='study'"""
    )
    assert not study.prepare(demo)
    api.execute("UPDATE morning_demo SET granted=0")
    assert not study.prepare(demo)
    assert not seen


def test_only_authorized_public_pages():
    topic = study.TOPICS["frames"]
    for url in [
        "http://www.aisc.org",
        "https://aisc.org.bad.invalid/",
        "https://x@aisc.org/",
        "https://aisc.org/?email=invalid",
        "https://127.0.0.1",
    ]:
        assert study.publisher(topic, url) is None


@pytest.mark.parametrize(
    "question",
    [
        "What second method did you find online for my exam?",
        "What did you find on the web?",
        "What's the alternative example?",
    ],
)
def test_explicit_public_requests_keep_the_caveat(demo, tools, question):
    assert study.prepare(demo)
    item = finding(demo)
    reply = week_reply.answer(item, question)
    assert IDEA in reply.answer and "instructor" in reply.answer
    assert sum(bool(s.url) for s in reply.sources) == 2


def test_a_second_explanation_hidden_in_the_other_notes_stops_before_search(
    demo, tools
):
    seen, replies = tools
    replies["check_other_notes"] = {"alternative": True}
    assert not study.prepare(demo)
    assert not seen
