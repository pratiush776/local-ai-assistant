"""Opt-in investigation, real demo Knowledge, isolated model & publisher doubles."""

import sqlite3
from contextlib import closing
from datetime import date

import pytest
import test_morning_api as api
from test_continuity import post, unchanged
from test_discovery_week import day

from assistant.today import investigation as project
from assistant.today import investigation_decision as policy
from assistant.today import investigation_evidence as evidence
from assistant.today import morning, week
from assistant.today.findings import Source, WebNote

demo = api.demo
ready = api.ready
opening = day


def current(path):
    return next(
        (f for f in morning.access(path).morning.findings if f.kind == "investigation"),
        None,
    )


def execute(path, sql):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(sql)


def run(path):
    return project.prepare(path, allow_public_search=True, model="demo-model")


@pytest.fixture
def fixture(opening, monkeypatch):
    events = []

    def route(goal, notes, topics, *, model):
        assert "metronome" in str(notes) and "private rehearsal" not in str(notes)
        assert "G to Em" in notes[0] and "D to A" not in str(notes)
        events.append("decide")
        return policy.Decision("research", "guitar", (0,))

    def search(topic, allowed, report):
        assert allowed()
        assert topic is project.TOPICS["guitar"]
        assert all(
            "G to Em" not in query and "Mira" not in query for query in topic.queries
        )
        events.append("search")
        return []

    def summarize(topic, goal, notes, pages, *, model):
        assert model == "demo-model" and "poster" not in str(notes)
        events.append("check")
        return WebNote(
            insight="Practice switching between two chords.",
            next_step="Play the G and Em chords with your metronome.",
            checked_on=date.today().isoformat(),
            limit=evidence._LIMIT,
        ), [
            Source(
                title="Acoustic Guitar",
                url=topic.reading_list[0],
                text="Practice smooth chord switches at a steady pace.",
            ),
            Source(
                title="Playing Better Guitar",
                url=topic.reading_list[1],
                text="Use your metronome while switching between two chords.",
            ),
        ]

    monkeypatch.setattr(policy, "decide", route)
    monkeypatch.setattr(project.public_study, "read_topic", search)
    monkeypatch.setattr(evidence, "synthesize", summarize)
    return events


def test_one_run_one_tip_no_side_effects_or_network_on_reads(fixture, demo, ready):
    before = unchanged()
    assert project.prepare(demo) == "needs permission"
    assert fixture == ["decide"] and current(demo) is None
    assert run(demo) == "saved"
    f = current(demo)
    assert f.web and len(f.sources) == 5 and "poster" not in str(f)
    assert not f.idea_id and f.initiative.surface == "context"
    assert project.prepare(demo) == "needs permission" and current(demo) == f
    assert unchanged() == before
    assert not api.get(ready)["nudge"]
    after = post(
        ready, api.get(ready), "dismiss_finding", finding_id=f.id, version=f.version
    )
    assert not current(demo) and run(demo) == "skip"
    post(
        ready, after, "dismiss_finding", status=409, finding_id=f.id, version=f.version
    )
    assert fixture == ["decide", "decide", "search", "check", "decide"]
    assert project.prepare(demo, forget_only=True) == "forgotten"
    post(ready, api.get(ready), "reset")
    assert not current(demo) and unchanged() == before


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE decision_notes SET approved=0 WHERE id='riff'",
        "DELETE FROM week_sources WHERE kind='investigation'",
        "UPDATE week_sources SET allowed=0 WHERE kind='investigation'",
        "DELETE FROM memories WHERE source_trace_id='decision:riff'",
        "UPDATE spaces SET name='Renamed' WHERE name='Rehearsal notebook'",
    ],
)
def test_retire_never_falls_back_to_old_note_or_reseeds(fixture, demo, sql):
    assert run(demo) == "saved"
    execute(demo, sql)
    assert current(demo) is None and run(demo) == "skip"
    assert fixture.count("search") == 1


@pytest.mark.parametrize(
    "path,value",
    [
        ("note.checked_on", "1999-01-01"),
        ("note.checked_on", "2999-01-01"),
        ("catalog_hash", "stale"),
        ("topic", "unchecked"),
        ("links[0].url", "https://unrelated.example/page"),
        ("support[0]", -1),
        ("support[0]", 45),
    ],
)
def test_bad_saved_result(fixture, demo, path, value):
    assert run(demo) == "saved"
    with closing(sqlite3.connect(demo)) as db, db:
        db.execute(
            "UPDATE week_work SET result=json_set(result,?,?) WHERE kind='investigation'",
            ("$." + path, value),
        )
    assert not current(demo)


def test_withdrawal_during_fetch_blocks_synthesis(fixture, monkeypatch, demo):
    def stop(topic, allowed, report):
        assert allowed()
        execute(demo, "UPDATE week_sources SET allowed=0 WHERE kind='investigation'")
        assert not allowed()
        return []

    monkeypatch.setattr(project.public_study, "read_topic", stop)
    assert run(demo) == "changed"
    assert not current(demo) and fixture == ["decide"]


def test_revision_race_discards_result(fixture, monkeypatch, demo):
    original = evidence.synthesize

    def stale(*a, **kw):
        result = original(*a, **kw)
        execute(demo, "UPDATE morning_demo SET revision=revision+1")
        return result

    monkeypatch.setattr(evidence, "synthesize", stale)
    assert run(demo) == "changed" and not current(demo)


def test_failed_recheck_removes_old_web_result(fixture, monkeypatch, demo):
    assert run(demo) == "saved"
    monkeypatch.setattr(evidence, "synthesize", lambda *a, **kw: None)
    assert run(demo) == "insufficient evidence" and not current(demo)


def test_exam_and_project_have_separate_permissions(fixture, demo):
    assert run(demo) == "saved"
    first = current(demo)
    execute(demo, "UPDATE events SET title='Revised exam' WHERE id='exam'")
    assert first and current(demo) == first


def test_new_day_retires_prior_project_and_replaces_inventory(fixture, demo):
    assert run(demo) == "saved"

    def tomorrow():
        m = morning.access(demo).morning
        morning.access(
            demo, morning.ChangeMorning(action="next_day", revision=m.revision)
        )
        assert not current(demo)
        with closing(sqlite3.connect(demo)) as db:
            db.row_factory = sqlite3.Row
            return [x["id"] for x in project._snapshot(db)[1].notes]

    assert "version" in tomorrow()
    last = tomorrow()
    assert "later" in last and "version" not in last


@pytest.mark.parametrize("action", ["ask", "local", "skip"])
def test_non_public_decisions_never_search(fixture, monkeypatch, demo, action):
    monkeypatch.setattr(policy, "decide", lambda *a, **kw: policy.Decision(action))
    assert run(demo) == action and not fixture and not current(demo)


def test_refuses_non_discovery_profile(ready, demo):
    week.seed(demo, deeper=True)
    assert run(demo) == "skip"
