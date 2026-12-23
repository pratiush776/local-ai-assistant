"""What Splash knows about the person: read, corrected, linked and forgotten."""

import pytest
import test_desktop_profile as desktop
from kept_note import keep

from assistant import owner, volatile
from assistant.conversations import store
from assistant.memory import store as memory
from assistant.owner.extract import declines, empty_thought
from assistant.spaces import store as spaces
from assistant.today import daily
from assistant.today.live import desktop_name

profile = desktop.profile


@pytest.fixture
def path(tmp_path):
    path = tmp_path / "app.db"
    yield path
    owner.close(path)


def choose(path, note, action, **changes):
    owner.act(
        path, note["id"], {"revision": note["revision"], "action": action, **changes}
    )


def test_correction_link_and_forget(path):
    note = keep(path, "I am building a dinghy")
    assert note["source"] and note["turn_id"] and not note["spaces"]
    assert note["approval"] == "confirmed" and note["subject"] == "owner"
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
    (edited,) = owner.saved(path)
    assert not edited["source"] and not edited["turn_id"]
    choose(path, edited, "forget")
    assert not owner.context(path) and not spaces.links(path=path)
    assert not memory.list_memories(path=path)


@pytest.mark.parametrize(
    "text", ["", "I don't know", "I like <b>tea</b>", "tea\ncake", "x" * 241]
)
def test_an_edit_needs_one_line_that_says_something(path, text):
    note = keep(path, "I like tea", "fact")
    with pytest.raises(ValueError):
        choose(path, note, "edit", text=text)
    assert owner.saved(path) == [note]


def test_knowledge_changes_propagate(path):
    note = keep(path, "I play piano", "interest")
    mid = int(note["memory_id"].split("-")[1])
    with daily.connect(path, write=True) as db:
        db.execute("UPDATE memories SET essence='I play organ' WHERE id=?", (mid,))
    (changed,) = owner.saved(path)
    assert changed["text"] == "I play organ" and changed["revision"] > note["revision"]
    assert not changed["source"] and not changed["turn_id"]
    assert memory.erase_memory(mid, path=path)
    assert not owner.saved(path)


def test_a_change_is_taken_back_only_while_it_is_the_latest(path):
    note = keep(path, "Jo", "name")
    assert not note["undoable"]
    with pytest.raises(LookupError):
        choose(path, note, "undo")
    owner._undo[path] = {note["id"]: (note["revision"], "Alex")}
    (note,) = owner.saved(path)
    assert note["undoable"]
    choose(path, note, "undo")
    assert owner.context(path) == [{"kind": "name", "text": "Alex"}]
    with pytest.raises(LookupError):
        choose(path, owner.saved(path)[0], "undo")

    owner._undo[path] = {note["id"]: (owner.saved(path)[0]["revision"], "Jo")}
    with daily.connect(path, write=True) as db:
        db.execute("UPDATE desktop_profile SET name='Robin'")
    (renamed,) = owner.saved(path)
    assert not renamed["undoable"]
    with pytest.raises(LookupError):
        choose(path, renamed, "undo")
    assert owner.context(path) == [{"kind": "name", "text": "Robin"}]


def test_a_deleted_chat_takes_its_passage_out_of_the_notes(path):
    note = keep(path, "I teach art", "fact")
    named = keep(path, "Cam", "name", note["thread_id"])
    other = keep(path, "I like camping", "interest")
    thread = note["thread_id"]
    assert store.delete_chat(thread, discard=True, db_path=path) == "deleted"
    left = {n["id"]: n for n in owner.saved(path)}
    gone = {"thread_id": None, "turn_id": None, "source": ""}
    assert left == {n["id"]: {**n, **gone} for n in (note, named)} | {
        other["id"]: other
    }
    with store.connect(path) as db:
        [(marked,)] = db.execute("SELECT thread_id FROM meeting_threads").fetchall()
    assert marked == other["thread_id"]


def test_a_private_chat_reads_and_changes_no_note(path, tmp_path):
    note = keep(path, "I like tea", "fact")
    token = volatile.current.set(volatile.Privacy(tmp_path))
    try:
        assert not owner.saved(path) and not owner.context(path)
        with pytest.raises(LookupError):
            choose(path, note, "forget")
        owner.dropped(path, note["thread_id"])
    finally:
        volatile.current.reset(token)
    assert owner.saved(path) == [note]


def test_the_routes_show_and_change_the_notes_of_a_personal_app(profile):
    path = profile[0]
    web = desktop.client(profile, desktop=False)
    assert web.get("/v0/owner").status_code == 404
    web = desktop.client(profile)
    empty = web.get("/v0/owner")
    assert empty.headers["cache-control"] == "no-store"
    assert empty.json() == {"notes": []}
    note = keep(path, "I paint on weekends", "routine")
    url = "/v0/owner/" + note["id"]
    assert web.get("/v0/owner").json() == {"notes": [note]}
    edit = {"action": "edit", "revision": note["revision"], "text": "I draw"}
    for wrong in (
        {**edit, "revision": True},
        {**edit, "action": "dismiss"},
        {**edit, "text": "<b>"},
        {**edit, "more": 1},
    ):
        assert web.post(url, json=wrong).status_code == 422
    assert web.post(url, json=edit).json() == {}
    assert web.post(url, json=edit).status_code == 409
    assert web.post(url + "x", json=edit).status_code == 409
    web.put("/v0/profile", json={"name": "Jae"}).raise_for_status()
    named, drawn = web.get("/v0/owner").json()["notes"]
    assert (named["kind"], named["text"]) == ("name", "Jae")
    assert drawn["text"] == "I draw" and drawn["approval"] == "edited"
    forget = {"action": "forget", "revision": named["revision"]}
    web.post("/v0/owner/" + named["id"], json=forget).raise_for_status()
    with daily.connect(path) as db:
        assert desktop_name(db) == ""


@pytest.mark.parametrize(
    "text",
    [
        "Please don't remember any of this.",
        "Don’t keep anything from this chat.",
        "No notes please.",
        "I don’t want you to keep any of this.",
        "Don't save this conversation.",
        "Please stop taking notes.",
    ],
)
def test_a_wish_that_nothing_is_kept(text):
    assert declines(text)


@pytest.mark.parametrize(
    "text",
    [
        "I don't remember the title.",
        "I don't remember anything about this movie.",
        "I never remember this password.",
        "Please don't save the file.",
        "Can you remember this?",
        "I don't know which shot to keep.",
        "I don't know if I should keep the first shot.",
        "She said don't save this.",
        "I have no idea what I'm doing.",
    ],
)
def test_normal_request_is_not_a_retention_opt_out(text):
    assert not declines(text)


@pytest.mark.parametrize(
    "text",
    [
        "Um, well, I don’t know…",
        "I don't know.",
        "I don’t know, I guess.",
        "Probably... yeah.",
        "No idea!",
    ],
)
def test_hesitations(text):
    assert empty_thought(text)
    assert not empty_thought("I'm unsure whether to change careers")
