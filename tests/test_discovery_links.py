"""Integration across independent owner messages, real demo Knowledge and Today."""

import json
from unittest.mock import Mock

import pytest
import test_morning_api as api
from test_tavi_profile import OPENING, PROFILE

from assistant.today import (
    connections,
    continuity,
    discovery_links,
    investigation,
    mira,
    morning,
    personal_match,
    task_updates,
    week,
)
from assistant.tools import store

PACKETS = "personal-x9rk"
FEEDERS = "personal-v4ge"
SWAP = "project-j6ak"
BIRDS = "project-a7wt"


def relate(project, goals, notes, *, model):
    # These references are the independent test labels. The matcher itself
    # receives two owner statements and the full eligible pool.
    assert all(set(g) == {"id", "text"} for g in goals)
    assert not any({"series", "role", "linked_idea"} & n.keys() for n in notes)
    ids = {n["id"] for n in notes}
    assert "w8mp" not in ids and not {"l7ra", "n5ew"} <= ids
    assert "series" not in project
    if project["id"] == "j6ak":
        goal, status = "x9rk", "p3sv"
    else:
        goal, status = "v4ge", "n5ew" if "n5ew" in ids else "l7ra"
    if goal not in {g["id"] for g in goals}:
        return {"goal": None, "status": None, "state": "unrelated"}
    if status not in ids:
        return {"goal": goal, "status": None, "state": "unclear"}
    return {
        "goal": goal,
        "status": status,
        "state": "done" if status == "n5ew" else "pending",
    }


def choose(goal, notes, *, model):
    m, t = ("g1hq", "d9me") if "library" in goal else ("r7jb", "z4sw")
    if {m, t} <= {n["id"] for n in notes}:
        return {"material": m, "technique": t}
    return {}


@pytest.fixture
def owner(tmp_path, monkeypatch):
    path = tmp_path / "new.db"
    monkeypatch.setattr(store, "DB_PATH", path)
    monkeypatch.setattr(store, "_db_ready", False)
    monkeypatch.delenv("ASSISTANT_DEMO_CALENDAR", raising=False)
    mira.seed(profile=PROFILE)
    week.seed(path, deeper=True)
    continuity.seed(path, OPENING, discovery=True)
    monkeypatch.setattr(connections, "discover", Mock(side_effect=relate))
    monkeypatch.setattr(personal_match, "discover", Mock(side_effect=choose))
    return path


def prepare(owner):
    return investigation.prepare(owner, model="test-provider", publish_local=True)


def revoke(note):
    with store.connect() as db:
        db.execute("UPDATE decision_notes SET approved=0 WHERE id=?", (note,))


def items(owner):
    return {f.id: f for f in morning.access(owner).morning.findings}


def test_shared_pool_selects_live_proof_only_and_reads_do_not_call_model(owner):
    assert not items(owner)
    assert prepare(owner) == "local"
    ready = items(owner)
    assert set(ready) == {SWAP, BIRDS, PACKETS, FEEDERS}
    assert ready[SWAP].linked_idea == ready[PACKETS].personal.title
    assert ready[BIRDS].linked_idea == ready[FEEDERS].personal.title
    proof = ready[PACKETS].sources
    assert [s.title for s in proof] == [
        "Your conversation",
        "Kitchen",
        "Weekend projects",
        "Shift notes",
    ]
    assert not any("school swap" in s.text or "red trunk" in s.text for s in proof)
    assert prepare(owner) == "current" and items(owner) == ready
    assert connections.discover.call_count == personal_match.discover.call_count == 2
    with store.connect() as db:
        assert "seeds" not in str(
            [tuple(r) for r in db.execute("SELECT * FROM discovered_links")]
        )


@pytest.mark.parametrize("note", ["h2qw", "r7jb", "l7ra"])
def test_withdraw_one_note_preserves_the_other_project(owner, note):
    prepare(owner)
    before = items(owner)
    revoke(note)
    current = items(owner)
    assert current[SWAP] == before[SWAP]
    assert PACKETS in current
    if note == "h2qw":
        assert current == before
    else:
        assert FEEDERS not in current
    if note == "l7ra":
        assert BIRDS not in current


@pytest.mark.parametrize("grant", ["personal", "investigation"])
def test_selective_goal_withdrawal_retains_unrelated_confirmation_and_undo(
    owner, grant
):
    prepare(owner)
    before = items(owner)
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        assert task_updates.change(
            db, OPENING, before[SWAP], "I packed all six seed packets."
        )
        data = json.loads(
            db.execute(
                "SELECT material FROM week_sources WHERE kind=?", (grant,)
            ).fetchone()[0]
        )
        for goal in data["goals"]:
            if goal["id"] in ("v4ge", "a7wt"):
                goal["approved"] = False
        db.execute(
            "UPDATE week_sources SET material=? WHERE kind=?", (json.dumps(data), grant)
        )
    current = items(owner)
    assert current[SWAP].correction and BIRDS not in current and PACKETS not in current
    with store.connect() as db:
        assert task_updates.change(db, OPENING, current[SWAP], None)
    assert PACKETS in items(owner)


def test_retraction_cannot_be_read_as_the_original_intention(owner):
    prepare(owner)
    with store.connect() as db:
        db.execute("""UPDATE morning_demo SET context=json_set(context,'$.messages[1].text',
            json_extract(context,'$.messages[1].text')||' I changed my mind.')""")
    prepare(owner)
    assert set(items(owner)) == {BIRDS, FEEDERS}


def test_permission_change_while_checking_discards_the_whole_batch(owner, monkeypatch):
    def remove(*args, **kwargs):
        revoke("g1hq")
        return relate(*args, **kwargs)

    monkeypatch.setattr(connections, "discover", Mock(side_effect=remove))
    assert prepare(owner) == "changed" and not items(owner)
    assert connections.discover.call_count == 1
    assert not personal_match.discover.called


def test_two_claims_on_one_goal_are_not_applied_twice(owner, monkeypatch):
    monkeypatch.setattr(
        connections,
        "discover",
        Mock(return_value={"goal": "x9rk", "status": "p3sv", "state": "pending"}),
    )
    prepare(owner)
    assert not items(owner) and not personal_match.discover.called


def test_a_private_successor_retires_the_old_report_without_reading_the_new_one(owner):
    prepare(owner)
    revoke("n5ew")
    d = morning.access(owner).morning
    morning.access(owner, morning.ChangeMorning(action="next_day", revision=d.revision))
    prepare(owner)
    current = items(owner)
    assert FEEDERS not in current and current[BIRDS].record == "question"
    assert "goldfinch" not in str(current) and "I washed" not in str(current)
    with store.connect() as db:
        pool = discovery_links.read(db, OPENING.replace(day=17))
        assert not set(pool.notes) & {"l7ra", "n5ew"}


@pytest.mark.parametrize("reply,show", [("No, not yet.", True), ("Yes, I did.", False)])
def test_only_explicit_confirmation_resolves_an_open_question(owner, reply, show):
    revoke("l7ra")
    assert prepare(owner) == "ask"
    web = api.client(owner)
    d = api.get(web)
    finding = next(f for f in d["findings"] if f["id"] == BIRDS)
    assert finding["record"] == "question" and finding["summary"].count("?") == 1
    assert {x["id"] for x in d["ideas"]} == {PACKETS}
    v = finding["version"]
    offer = (
        web.post(
            api.PATH + "/ask",
            json={
                "id": BIRDS,
                "revision": d["revision"],
                "version": v,
                "question": reply,
            },
        )
        .raise_for_status()
        .json()
    )
    assert offer["can_keep"] and api.get(web) == d
    body = {
        "revision": d["revision"],
        "action": "keep_update",
        "finding_id": BIRDS,
        "version": v,
        "keep_token": offer["keep_token"],
    }
    assert (
        web.post(api.PATH + "/morning", json=dict(body, update_text="No")).status_code
        == 409
    )
    saved = (
        web.post(api.PATH + "/morning", json=dict(body, update_text=reply))
        .raise_for_status()
        .json()["morning"]
    )
    assert (FEEDERS in {x["id"] for x in saved["ideas"]}) is show
    assert not saved["nudge"] and saved["items"] == d["items"]
    row = next(f for f in saved["findings"] if f["id"] == BIRDS)
    assert row["record"] == "answer"
    restored = (
        web.post(
            api.PATH + "/morning",
            json={
                "revision": saved["revision"],
                "action": "undo_update",
                "finding_id": BIRDS,
                "version": row["version"],
            },
        )
        .raise_for_status()
        .json()["morning"]
    )
    assert {x["id"] for x in restored["ideas"]} == {PACKETS}


def test_no_question_without_a_verified_next_step(owner):
    revoke("l7ra")
    revoke("r7jb")
    prepare(owner)
    assert set(items(owner)) == {SWAP, PACKETS}
