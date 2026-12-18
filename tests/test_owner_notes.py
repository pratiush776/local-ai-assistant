"""Owner evidence, consent, and correction in isolated personal profiles."""

from uuid import uuid4

import pytest

from assistant import owner, volatile
from assistant.conversations import record, store
from assistant.memory import store as memory
from assistant.models import gateway
from assistant.owner import extract
from assistant.spaces import store as spaces
from assistant.today import daily
from assistant.today.live import desktop_name


@pytest.fixture
def intro(tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    thread = store.create_thread(meeting=True, db_path=path)
    monkeypatch.setattr(
        extract.local,
        "structured_output",
        lambda *a, **kw: pytest.fail("Unexpected model call"),
    )
    yield path, thread
    owner.close(path)


def message(intro, text):
    path, thread = intro
    turn = uuid4().hex
    record.append_user(thread, turn, text, surface="chat", db_path=path)
    owner.collect(path, thread, turn, text)
    return turn


def choose(path, note, action, **changes):
    owner.act(
        path, note["id"], {"revision": note["revision"], "action": action, **changes}
    )


def test_only_user_passages_become_temporary_proposals(intro, monkeypatch):
    path, thread = intro
    text = "I’m Jo. I make little films on weekends. I have twenty minutes of footage."
    monkeypatch.setattr(
        extract.local,
        "structured_output",
        lambda *a, **kw: {
            "labels": ["name", "routine"],
            "text": "made up",
            "direct": True,
        },
    )
    turn = message(intro, text)
    first, second = owner.review(*intro)
    assert first["text"] == "Jo" and second["text"] == "I make little films on weekends"
    for row in (first, second):
        assert (
            row["state"] == "pending"
            and row["source"] in text
            and row["turn_id"] == turn
        )
        assert row["subject"] == "owner" and row["purpose"] and row["observed_at"]
    assert not owner.saved(path) and not owner.context(path)
    with daily.connect(path) as db:
        assert not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name IN ('memories','owner_notes','spaces','people')"
        ).fetchone()
        assert daily.read(db) is None and desktop_name(db) == ""
    choose(path, first, "dismiss")
    assert owner.review(*intro) == [second]
    owner.close(path)
    assert not owner.review(*intro)
    owner.collect(path, thread, turn, text)
    assert not owner.review(*intro)


@pytest.mark.parametrize(
    "text",
    [
        "Keep it short, I’m late.",
        "My sister is studying law.",
        "Try this tomorrow.",
        "I'd rather skip that.",
        "I struggle with depression.",
        "I have therapy tonight.",
        "I like rock climbing but don't save this.",
        "Please don't remember this. Call me Jo.",
        "Don't take notes. Please remember I like hiking.",
        "My password is notforreal.",
        "I will be working tomorrow.",
        "Please remember I'm meeting Barry at 3 tomorrow.",
        "Call me later.",
        "Help me translate 'Call me Rex.'",
        "I'm sharing an example. Call me Ji.",
        "Call me from home.",
        "I have a private relationship.",
    ],
)
def test_no_proposals_or_inference_for_sensitive_temporary_or_non_owner_statements(
    intro, text
):
    message(intro, text)
    assert not owner.review(*intro) and not owner.context(intro[0])


def test_explicit_commands_have_reversible_receipts_and_single_source_for_greeting(
    intro,
):
    path, _ = intro
    with daily.connect(path, write=True) as db:
        db.execute("UPDATE desktop_profile SET name='Alex'")
    message(
        intro, "Call me Jo. Please always use short answers. Remember that I like tea."
    )
    notes = owner.review(*intro)
    assert len(notes) == 3
    assert {n["kind"] for n in notes} == {"name", "preference", "fact"}
    assert all(n["state"] == "saved" and n["undoable"] for n in notes)
    with daily.connect(path) as db:
        assert desktop_name(db) == "Jo"
        assert (
            not db.execute("SELECT 1 FROM space_links").fetchone()
            and daily.read(db) is None
        )
    for note in notes:
        choose(path, note, "undo")
    assert owner.context(path) == [{"kind": "name", "text": "Alex"}]
    assert not memory.list_memories(path=path)
    with pytest.raises(LookupError):
        choose(path, notes[0], "undo")
    with daily.connect(path, write=True) as db:
        db.execute("UPDATE desktop_profile SET name='Taylor'")
    assert (
        owner.saved(path)[0]["text"] == "Taylor"
        and owner.saved(path)[0]["source"] == ""
    )


def test_save_correction_link_and_delete_before_replay(intro, monkeypatch):
    path, thread = intro
    monkeypatch.setattr(extract, "_classify", lambda p: ["project"])
    text = "I am building a boat."
    turn = message(intro, text)
    (proposal,) = owner.review(*intro)
    choose(path, proposal, "save", text="I am building a dinghy")
    (note,) = owner.saved(path)
    assert not note["source"] and not note["turn_id"]
    assert note["text"] == "I am building a dinghy" and not note["spaces"]
    owner.close(path)
    assert owner.saved(path) == [note]
    space = spaces.make("Sailing", "", path=path)
    choose(path, note, "link", space_id=f"space-{space.id}")
    assert owner.saved(path)[0]["spaces"] == [f"space-{space.id}"]
    space = spaces.set_state(spaces.get(space.id, path=path), "archived", path=path)
    assert not owner.context(path)
    spaces.set_state(space, "active", path=path)
    with daily.connect(path, write=True) as db:
        daily.configure(db, daily.Preferences(enabled=True, knowledge=True))
        db.execute("""UPDATE today_preparation SET projects='[{"title":"Old"}]'""")
    choose(path, note, "edit", text="I am restoring a dinghy")
    with daily.connect(path) as db:
        assert daily.read(db)["projects"] == "[]"
    assert owner.context(path) == [
        {"kind": "project", "text": "I am restoring a dinghy"}
    ]
    with pytest.raises(LookupError):
        choose(path, note, "forget")
    choose(path, owner.saved(path)[0], "forget")
    assert not owner.context(path) and not spaces.links(path=path)
    owner.close(path)
    owner.collect(path, thread, turn, text)
    assert not owner.review(*intro) and not memory.list_memories(path=path)


def test_knowledge_changes_propagate_and_invalidate_receipts(intro):
    path, _ = intro
    message(intro, "Remember that I play piano.")
    (note,) = owner.saved(path)
    mid = int(note["memory_id"].split("-")[1])
    with daily.connect(path, write=True) as db:
        db.execute("UPDATE memories SET essence='I play organ' WHERE id=?", (mid,))
    (changed,) = owner.saved(path)
    assert changed["text"] == "I play organ" and changed["revision"] > note["revision"]
    assert not changed["source"] and not changed["turn_id"] and not changed["undoable"]
    assert memory.erase_memory(mid, path=path)
    assert not owner.saved(path)


def test_delete_history_retains_only_approved_and_drops_evidence(intro, monkeypatch):
    path, thread = intro
    monkeypatch.setattr(extract, "_classify", lambda p: ["interest"])
    message(intro, "Call me Cam. I like camping. Remember that I teach art.")
    assert len(owner.review(*intro)) == 3
    assert store.delete_chat(thread, discard=True, db_path=path) == "deleted"
    assert not owner.review(*intro)
    assert len(owner.saved(path)) == 2
    assert all(
        not row["source"] and not row["turn_id"] and not row["thread_id"]
        for row in owner.saved(path)
    )


def test_private_ordinary_and_unverified_sources_are_ineligible(intro, tmp_path):
    path, thread = intro
    other = store.create_thread(db_path=path)
    message((path, other), "Call me NotMe.")
    owner.collect(path, thread, "forged", "Call me Someone.")
    owner.collect(
        volatile.PrivatePath(tmp_path / "private"), thread, "x", "Call me Hidden."
    )
    token = volatile.current.set(volatile.Privacy(tmp_path))
    try:
        owner.collect(path, thread, "forged", "Call me Someone.")
        assert not owner.context(path)
    finally:
        volatile.current.reset(token)
    assert not owner.saved(path) and not (tmp_path / "private").exists()


def test_close_during_background_model_does_not_restore_proposals(intro, monkeypatch):
    def slow(_):
        owner.close(intro[0])
        return ["interest"]

    monkeypatch.setattr(extract, "_classify", slow)
    message(intro, "I like to draw.")
    assert not owner.review(*intro)


def test_invalid_model_and_preemption_cannot_promote_facts(intro, monkeypatch):
    monkeypatch.setattr(
        extract.local, "structured_output", lambda *a, **kw: {"labels": ["save"]}
    )
    message(intro, "I like to draw.")
    assert not owner.review(*intro)

    def preempted(_):
        raise gateway.Preempted("owner_notes")

    monkeypatch.setattr(extract, "_classify", preempted)
    message(intro, "Call me Lou. I like to draw.")
    (note,) = owner.review(*intro)
    assert note["text"] == "Lou" and note["undoable"]


@pytest.mark.parametrize(
    "text",
    [
        "Please remember I have a presentation Friday.",
        "I’m going through a breakup.",
        "I have a few minutes left.",
        "If I introduce myself, call me Somebody.",
        "My friend said, call me Al.",
        "Please remember I play guitar. I do not want that saved.",
        "Call me Nate. No notes though.",
        "I’m Al. Don’t put this in your memory.",
    ],
)
def test_declines_hypotheticals_and_dated_requests_take_precedence(intro, text):
    message(intro, text)
    assert not owner.review(*intro)


def test_direct_action_precedes_model_and_permission_does_not_extend_to_other_facts(
    intro, monkeypatch
):
    path, _ = intro

    def classify(passages):
        assert owner.context(path) == [{"kind": "name", "text": "Noa"}]
        assert passages == ["I like cooking"]
        return ["interest"]

    monkeypatch.setattr(extract, "_classify", classify)
    message(intro, "Call me Noa, please. I like cooking and I have diabetes.")
    saved, pending = owner.review(*intro)
    assert saved["undoable"] and pending["state"] == "pending"
    choose(path, saved, "undo")
    assert owner.review(*intro) == [pending]
    message(intro, "Please remember that I have diabetes.")
    (note,) = owner.saved(path)
    assert note["text"] == "I have diabetes" and note["undoable"]


def test_general_rename_supersedes_pending_and_old_receipts(intro, monkeypatch):
    path, _ = intro
    message(intro, "Call me Joe.")
    (previous,) = owner.saved(path)
    message(intro, "Actually, call me Joey instead.")
    (latest,) = owner.saved(path)
    assert latest["text"] == "Joey" and latest["revision"] > previous["revision"]
    assert "Joe." not in latest["source"]
    choose(path, latest, "undo")
    assert not owner.review(*intro)
    assert owner.context(path) == [{"kind": "name", "text": "Joe"}]
    with daily.connect(path, write=True) as db:
        db.execute("UPDATE desktop_profile SET name='Robin'")
    with pytest.raises(LookupError):
        choose(path, previous, "undo")
    assert owner.context(path) == [{"kind": "name", "text": "Robin"}]


@pytest.mark.parametrize(
    "request_text",
    [
        "Please don't remember any of this.",
        "Don’t keep anything from this chat.",
        "No notes please.",
        "I don’t want you to keep any of this.",
        "Don't save this conversation.",
        "Please stop taking notes.",
    ],
)
def test_opt_out_clears_prior_proposals_and_survives_restart(
    intro, monkeypatch, request_text
):
    path, thread = intro
    assert not owner.declined(*intro)
    assert not owner.declines("I don't know if I should keep the first shot.")
    with monkeypatch.context() as fake:
        fake.setattr(extract, "_classify", lambda p: ["interest"])
        message(intro, "I like color grading.")
    assert owner.review(*intro)
    message(intro, request_text)
    assert not owner.review(*intro)
    owner.close(path)
    assert owner.declined(*intro)
    message(intro, "I like documentaries.")
    assert not owner.review(*intro)
    message(intro, "Remember that I teach art. I enjoy documentaries.")
    (only,) = owner.saved(path)
    assert only["text"] == "I teach art"
    assert not owner.declined(path, store.create_thread(meeting=True, db_path=path))
    assert store.delete_chat(thread, discard=True, db_path=path) == "deleted"
    assert not owner.declined(*intro)


@pytest.mark.parametrize(
    "text",
    [
        "I don't remember the title.",
        "I don't remember anything about this movie.",
        "I never remember this password.",
        "Please don't save the file.",
        "Can you remember this?",
        "I don't know which shot to keep.",
        "She said don't save this.",
        "I have no idea what I'm doing.",
    ],
)
def test_normal_request_is_not_a_retention_opt_out(text):
    assert not owner.declines(text)


def test_weekly_hobby_is_reviewable_but_one_saturday_is_not(intro, monkeypatch):
    from assistant.agent import introductions

    monkeypatch.setattr(extract, "_classify", lambda parts: ["routine"] * len(parts))
    hobby = "I play mandolin every Saturday."
    assert introductions.social(hobby)
    assert not introductions.social("Play some mandolin music.")
    message(intro, hobby)
    message(intro, "I play mandolin next Saturday.")
    message(intro, "I play mandolin on Saturday.")
    (note,) = owner.review(*intro)
    assert (
        note["text"] == "I play mandolin every Saturday" and note["state"] == "pending"
    )
    assert owner.saved(intro[0]) == []
