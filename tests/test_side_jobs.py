"""When a small job of Splash's own begins (`assistant.api.runs`): the notes, a chat's
name. The model hears nothing while it reads, so none begins when it is the person's turn
to speak."""

import threading
import time
import types

import httpx
import pytest
import test_notebook as noted
from fake_model_server import reply
from test_api_app import new_thread, read_thread, until, whole_turn
from test_chat_titles import named
from test_notes import answer

from assistant.api import runs
from assistant.api.runs import Runs
from assistant.models import gateway

db, data, start, ran = noted.db, noted.data, noted.start, noted.ran
quick, embedded = noted.quick, noted.embedded
model_server, namer, noter = noted.model_server, noted.namer, noted.noter
client = noted.client


def answered(ago, *, heard=None, ended=True):
    """The run of a message sent `ago` seconds ago. Its answer is spoken when `heard`
    says how many seconds from now its last sound is over."""
    now = time.monotonic()
    speech = None
    if heard is not None:
        speech = types.SimpleNamespace(heard_until=lambda: now + heard)
    return types.SimpleNamespace(started=now - ago, ended=ended, speech=speech)


@pytest.fixture
def talk(tmp_path):
    """`talk(run, …, spoke=…)`: whether it is their turn after these runs, when they
    were last heard to begin `spoke` seconds ago."""

    def theirs(*seen, spoke=None):
        live = Runs(tmp_path / "app.db")
        live._runs = {str(n): run for n, run in enumerate(seen)}
        if spoke is not None:
            live._heard_at = time.monotonic() - spoke
        return live._theirs()

    return theirs


def test_nothing_is_said_yet(talk):
    assert talk() is False


def test_an_answer_is_under_way(talk):
    assert talk(answered(1, ended=False)) is True
    assert talk(answered(9), answered(1, heard=5, ended=False)) is True


def test_who_types_is_not_waited_for(talk):
    """What they type is not known before they send it."""
    assert talk(answered(1)) is False


@pytest.mark.parametrize(
    ("heard", "theirs"), [(4, False), (0.5, True), (-2, True), (-7, True), (-9, False)]
)
def test_after_a_spoken_answer_it_is_their_turn(talk, heard, theirs):
    assert talk(answered(12, heard=heard)) is theirs


def test_the_last_answer_counts(talk):
    assert talk(answered(60, heard=-50), answered(12, heard=-2)) is True
    assert talk(answered(60, heard=-50), answered(12, heard=4)) is False


def test_they_speak_while_splash_is_still_heard(talk):
    assert talk(answered(12, heard=4), spoke=1) is True
    assert talk(answered(12, heard=4), spoke=20) is False  # that was the message before


def test_they_think_between_their_words(talk):
    assert talk(answered(30, heard=-20), spoke=5) is True
    assert talk(answered(30, heard=-20), spoke=9) is False
    assert talk(spoke=2) is True  # the first words of all


# ---------- the jobs wait for it ----------


@pytest.fixture
def turn_to_speak(monkeypatch):
    """Set while it is their turn."""
    theirs = threading.Event()
    monkeypatch.setattr(Runs, "_theirs", lambda self: theirs.is_set())
    monkeypatch.setattr(runs, "_TURN_SECONDS", 0.01)
    return theirs


def test_a_turns_first_notes_come_at_once_and_older_ones_when_nobody_talks(
    client, model_server, noter, turn_to_speak
):
    thread_id = new_thread(client)
    model_server.script(reply("Good."), reply("And?"))
    noter.script(gateway.Preempted("notes"))
    turn_to_speak.set()
    whole_turn(client, thread_id, "I run.", "m1")
    until(lambda: len(noter.replies) == 1, "the first try")

    noter.script(answer(noted.RUNNING), answer(noted.VEGETARIAN))
    whole_turn(client, thread_id, "I eat no meat.", "m2")
    until(lambda: len(noter.replies) == 2, "the oldest message")
    time.sleep(0.1)
    assert len(noter.replies) == 2 and read_thread(client, thread_id)["noting"] is True

    turn_to_speak.clear()
    noted.noted(client, thread_id)
    assert set(noted.about(client)) == {noted.RUNNING, noted.VEGETARIAN}


@pytest.mark.parametrize(("spoke", "waits"), [(1, True), (20, False), (None, False)])
def test_a_turns_first_notes_wait_for_who_already_says_more(
    tmp_path, monkeypatch, spoke, waits
):
    """They talk over the end of the answer: the model would not hear them."""
    order = []
    monkeypatch.setattr(
        Runs, "_wait_for_a_moment", lambda *_: order.append("waits") or True
    )
    monkeypatch.setattr(Runs, "_note_next", lambda *_: order.append("notes"))
    live = Runs(tmp_path / "app.db")
    live._runs = {"1": answered(12, heard=4)}
    if spoke is not None:
        live._heard_at = time.monotonic() - spoke
    live._note_all("thread", threading.Event(), lambda: False)
    assert order == (["waits", "notes"] if waits else ["notes"])


def test_one_message_alone_is_through_with_its_notes(
    client, model_server, noter, turn_to_speak
):
    thread_id = new_thread(client)
    model_server.script(reply("Good."))
    noter.script(answer(noted.RUNNING))
    turn_to_speak.set()
    whole_turn(client, thread_id, "I run.", "m1")
    noted.noted(client, thread_id)  # nothing waits: so says the page at once
    assert noted.about(client) == [noted.RUNNING]


def test_a_chat_that_waits_leaves_the_pen_to_another(
    client, model_server, noter, turn_to_speak
):
    first, second = new_thread(client), new_thread(client)
    model_server.script(reply("Good."), reply("Good."))
    noter.script(gateway.Preempted("notes"), answer(noted.VEGETARIAN))
    turn_to_speak.set()
    whole_turn(client, first, "I run.", "m1")
    until(lambda: len(noter.replies) == 1, "the first try")
    time.sleep(0.05)

    whole_turn(client, second, "I eat no meat.", "m2")

    noted.noted(client, second)
    assert noted.about(client) == [noted.VEGETARIAN]
    assert read_thread(client, first)["noting"] is True


def test_a_chats_name_waits_too(client, model_server, namer, turn_to_speak):
    thread_id = new_thread(client)
    model_server.script(reply("Good."))
    namer.script(named("Running"))
    turn_to_speak.set()
    whole_turn(client, thread_id, "I run.", "m1")
    noted.noted(client, thread_id)
    time.sleep(0.05)
    assert namer.replies == [] and read_thread(client, thread_id)["naming"] is True

    turn_to_speak.clear()
    until(lambda: read_thread(client, thread_id)["title"] == "Running", "the name")


def test_the_page_says_that_they_begin_to_speak(client, monkeypatch):
    heard = []
    monkeypatch.setattr(Runs, "begins", lambda self: heard.append(self))
    body = {"thread_id": new_thread(client), "text": "", "screen": None}
    client.post("/v0/ahead", json=body)
    assert len(heard) == 1


# ---------- what they begin with ----------


def test_it_is_read_as_the_app_starts(client, model_server, noter, namer, behind):
    """So nobody waits for it in the middle of their first talk."""
    behind.run()
    seen = {
        call.purpose: call.lane
        for server in (model_server, noter, namer)
        for call in server.chats
        if call.purpose != "read_ahead"
    }
    assert seen == dict.fromkeys(("goodbye", "notes", "chat_title"), "background")
    assert noter.replies == namer.replies == []
    for file in ("goodbye-1-*", "notes-1-*"):  # a name is another stand-in's here
        assert len([*model_server.folder.glob(file)]) == 1


def test_a_job_that_finds_no_pause_reads_it_itself(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(gateway, "read_instructions", lambda *said: asked.append(said))
    monkeypatch.setattr(gateway, "wait_unwanted", lambda *_, **__: False)
    Runs(tmp_path / "app.db").read_instructions()
    assert asked == []


def test_one_that_can_not_be_read_leaves_the_others(tmp_path, monkeypatch, caplog):
    asked = []

    def read(purpose, instructions):
        asked.append(purpose)
        if purpose == "notes":
            raise httpx.ConnectError("no model")

    monkeypatch.setattr(gateway, "read_instructions", read)
    monkeypatch.setattr(gateway, "wait_unwanted", lambda *_, **__: True)
    Runs(tmp_path / "app.db").read_instructions()
    assert asked == ["goodbye", "notes", "chat_title"]
    assert "what the notes begin with was not read" in caplog.text
