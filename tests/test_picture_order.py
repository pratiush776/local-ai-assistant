"""The order of a picture (or a video) asked for in a turn: it starts only once the turn
is over and the chat's answer is no longer being spoken (`runs.Runs.job_held`,
`speech.Speech.over`); with the machine file's `put_away`, the chat models and the voice
are put away before the engine runs and brought back after it (`keeper.Keeper`); and
what Splash says once it ended is recorded in its chat after whatever came since
(`engine.add_said`), never inside a running turn.

The picture engine is test_pictures' fake; nothing reaches a model server or a speech
engine.
"""

import asyncio
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
import test_pictures

from assistant import voice
from assistant.agent import between_turns, engine
from assistant.api import runs, speech
from assistant.conversations import record
from assistant.conversations import store as conversations
from assistant.media import jobs
from assistant.media.keeper import Keeper
from assistant.models import gateway

db = test_pictures.db
picture_engine = test_pictures.picture_engine
FOX = test_pictures.FOX


def until(condition, what, seconds=10.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.02)


# ---------- a speech is over when the page says so, or at its bound ----------


def read_out(spoken: speech.Speech, seconds: float) -> None:
    """Have the speech's one reader read it to its end: a piece of `seconds` of audio."""
    chunk = voice.AudioChunk(
        sample_rate=24000,
        pcm=np.zeros(4, dtype=np.int16),
        text="Hi.",
        duration_s=seconds,
    )
    spoken.speaker = SimpleNamespace(
        chunks=lambda: iter([chunk]),
        taken_at=time.monotonic(),
        taken=1,
        starts={},
        sounds=lambda ready, seconds: None,
        cancel=lambda: None,
    )
    assert spoken.claim()

    async def read():
        return [piece async for piece in spoken.read()]

    asyncio.run(read())


def a_speech() -> speech.Speech:
    return speech.Speech(time.monotonic(), voice.TTSConfig(voice="nina", style="warm"))


def test_a_speech_nobody_reads_is_over_at_once():
    assert a_speech().over()


def test_a_speech_being_read_is_not_over_until_the_page_says_it_played():
    spoken = a_speech()
    assert spoken.claim()
    assert not spoken.over()
    spoken.played()
    assert spoken.over()


def test_without_the_pages_word_a_speech_is_over_its_audio_and_margin_after_its_end(
    monkeypatch,
):
    monkeypatch.setattr(speech, "PLAY_MARGIN_SECONDS", 0.1)
    spoken = a_speech()
    read_out(spoken, 0.3)
    assert not spoken.over()  # its audio may still be playing
    until(spoken.over, "the bound", seconds=2)


def test_a_speech_taken_but_never_read_is_over_at_the_cap(monkeypatch):
    monkeypatch.setattr(speech, "PLAY_CAP_SECONDS", 0.2)
    spoken = a_speech()
    assert spoken.claim()  # a reader took it and went away before its first piece
    assert not spoken.over()
    until(spoken.over, "the cap", seconds=2)


def test_a_speech_being_read_is_not_over_however_long_its_next_piece_takes(monkeypatch):
    monkeypatch.setattr(speech, "PLAY_CAP_SECONDS", 0.1)
    spoken = a_speech()
    go_on = threading.Event()

    def chunks():
        go_on.wait(5)  # a slow first sentence, or a long look-up before it
        return
        yield

    spoken.speaker = SimpleNamespace(
        chunks=chunks, taken_at=time.monotonic(), cancel=lambda: None
    )
    assert spoken.claim()

    async def read():
        return [piece async for piece in spoken.read()]

    reading = threading.Thread(target=lambda: asyncio.run(read()))
    reading.start()
    until(lambda: spoken._reading, "the reading to begin")
    time.sleep(0.3)  # longer than the cap, with no piece
    assert not spoken.over()
    go_on.set()
    reading.join(5)
    until(spoken.over, "the bound after its end", seconds=5)


def test_a_long_speech_is_over_at_the_cap(monkeypatch):
    monkeypatch.setattr(speech, "PLAY_CAP_SECONDS", 0.2)
    spoken = a_speech()
    read_out(spoken, 600.0)
    assert not spoken.over()
    until(spoken.over, "the cap", seconds=2)


# ---------- what holds a job ----------


def test_a_job_is_held_by_its_run_then_by_the_chats_speech(db):
    live = runs.Runs(db)
    spoken = a_speech()
    run = runs.Run("chat-1", "draw me a fox", "c1", speech=spoken)
    live._runs["chat-1"] = run
    # made in the run before its job message was published: the chat's run holds it
    assert live.job_held("chat-1", "job-1") == "turn"
    live._jobs["job-1"] = run.over
    assert live.job_held("chat-1", "job-1") == "turn"
    run.over.set()
    assert live.job_held("chat-1", "job-1") is None  # nobody took its speech
    live._jobs["job-1"] = run.over
    assert spoken.claim()
    assert live.job_held("chat-1", "job-1") == "speech"
    spoken.played()
    assert live.job_held("chat-1", "job-1") is None
    assert "job-1" not in live._jobs  # let start: not asked about again


def test_a_held_job_waits_and_starts_once_nothing_holds_it(db, picture_engine):
    holding = {"why": "speech"}
    asked = []

    def hold(job):
        asked.append(job.id)
        return holding["why"]

    worker = jobs.Worker(picture_engine.engine, db_path=db, hold=hold)
    worker.start()
    try:
        job, _ = worker.add("chat-1", "t1", FOX, "small")
        assert (job.state, job.held) == ("waiting", "turn")
        until(lambda: jobs.get(job.id, db_path=db).held == "speech", "the hold")
        time.sleep(jobs.HOLD_SECONDS * 2)
        assert jobs.get(job.id, db_path=db).state == "waiting"
        assert jobs.page(jobs.get(job.id, db_path=db), db_path=db)["held"] == "speech"
        assert test_pictures.runs_of(picture_engine) == []
        holding["why"] = None
        until(lambda: jobs.get(job.id, db_path=db).state == "done", "the picture")
        done = jobs.get(job.id, db_path=db)
        assert done.held is None and len(asked) >= 2
        assert jobs.page(done, db_path=db)["held"] is None
    finally:
        worker.stop()


def test_only_the_job_first_in_line_reads_as_held(db):
    first, _ = jobs.make("chat-1", "t1", FOX, "small", 8, db_path=db)
    second, _ = jobs.make("chat-1", "t2", "a cat", "small", 8, db_path=db)
    assert jobs.page(first, db_path=db)["held"] == "turn"
    assert jobs.get(second.id, db_path=db).held == "turn"
    assert jobs.page(second, db_path=db)["held"] is None  # it waits behind the first


def test_the_failed_line_keeps_splash_a_name_and_lowers_the_rest(db):
    restarted, _ = jobs.make("chat-1", "t1", FOX, "small", 8, db_path=db)
    jobs._take(restarted.id, db)
    jobs._fail(restarted.id, jobs.RESTARTED, 1.0, db)
    assert jobs.said(jobs.get(restarted.id, db_path=db)) == (
        "I couldn't draw that picture: "
        "Splash was restarted before the picture was finished."
    )
    short, _ = jobs.make("chat-1", "t2", FOX, "small", 8, db_path=db)
    jobs._take(short.id, db)
    jobs._fail(short.id, jobs.NO_MEMORY, 1.0, db)
    assert jobs.said(jobs.get(short.id, db_path=db)) == (
        "I couldn't draw that picture: there was not enough memory to make the picture."
    )


# ---------- what is put away before the engine runs ----------


@pytest.fixture
def steps(monkeypatch):
    """What the keeper does to the models and the voice, in order."""
    done: list[str] = []
    monkeypatch.setattr(gateway, "put_away", lambda: done.append("models put away"))
    monkeypatch.setattr(gateway, "settled", lambda: True)
    monkeypatch.setattr(gateway, "release", lambda: done.append("models unloaded"))
    monkeypatch.setattr(gateway, "bring_back", lambda: done.append("models back"))
    monkeypatch.setattr(voice, "hold", lambda why: done.append(f"voice held: {why}"))
    monkeypatch.setattr(voice, "release", lambda why: done.append(f"voice back: {why}"))
    return done


def drawn_in(worker: jobs.Worker, steps: list[str]) -> list[str]:
    draw = worker._draw

    def noted(job, folder, began):
        steps.append("engine runs")
        draw(job, folder, began)

    worker._draw = noted
    return steps


@pytest.mark.parametrize("put_away", [True, False])
def test_with_put_away_the_models_and_the_voice_go_before_the_engine_and_come_back(
    db, picture_engine, steps, put_away
):
    ended: list[str] = []
    keeper = Keeper(running=lambda: False, warm=lambda: steps.append("model warmed"))
    worker = jobs.Worker(
        replace(picture_engine.engine, put_away=put_away),
        db_path=db,
        keeper=keeper,
        on_end=lambda job: ended.append(steps[-1]),
    )
    drawn_in(worker, steps)
    worker.start()
    try:
        job, _ = worker.add("chat-1", "t1", FOX, "small")
        until(lambda: ended, "the end of the job")
    finally:
        worker.stop()
    assert jobs.get(job.id, db_path=db).state == "done"
    if put_away:
        assert steps == [
            "models put away",
            "models unloaded",
            "voice held: picture",
            "engine runs",
            "voice back: picture",
            "models back",
            "model warmed",
        ]
        assert ended == ["model warmed"]  # Splash speaks once all is back
    else:
        assert steps == ["engine runs"]


# ---------- what Splash says, recorded ----------


def a_chat(db) -> tuple[str, str]:
    thread_id = conversations.create_thread(title="", db_path=db)
    turn_id = record.new_turn_id()
    record.append_user(thread_id, turn_id, "draw me a fox", surface="web", db_path=db)
    record.append_assistant(
        thread_id, turn_id, "I'm on it.", stop_reason="stop", db_path=db
    )
    return thread_id, turn_id


def test_the_line_waits_for_a_running_turn_and_lands_after_it(db):
    thread_id, turn_id = a_chat(db)
    lock = between_turns.thread_lock(thread_id)
    lock.acquire()  # a turn runs in the chat
    added = []
    adding = threading.Thread(
        target=lambda: added.append(
            engine.add_said(
                thread_id, turn_id, "Your picture is ready.", job_id="j1", db_path=db
            )
        )
    )
    adding.start()
    time.sleep(0.3)
    assert added == []  # not inside the running turn
    later = record.new_turn_id()
    record.append_user(thread_id, later, "and a cat?", surface="web", db_path=db)
    record.append_assistant(thread_id, later, "Sure.", stop_reason="stop", db_path=db)
    lock.release()
    adding.join(5)
    assert added == ["recorded"]
    texts = [
        (e.turn_id, e.payload["text"])
        for e in record.entries(thread_id, db_path=db)
        if e.kind == "assistant"
    ]
    assert texts == [
        (turn_id, "I'm on it."),
        (later, "Sure."),
        (turn_id, "Your picture is ready."),
    ]
    # the page reads it from the job, not as a part of its turn; history has it
    assert engine.turns(thread_id, db_path=db)[0]["parts"] == [
        {"type": "text", "text": "I'm on it."}
    ]
    assert engine.history(thread_id, db_path=db)[1]["content"] == (
        "I'm on it.\n\nYour picture is ready."
    )


def test_no_line_for_a_deleted_chat(db):
    thread_id, turn_id = a_chat(db)
    conversations.delete_chat(thread_id, discard=True, db_path=db)
    assert (
        engine.add_said(
            thread_id, turn_id, "Your picture is ready.", job_id="j1", db_path=db
        )
        == "gone"
    )


def test_the_line_is_busy_when_the_chat_stays_held(db):
    thread_id, turn_id = a_chat(db)
    lock = between_turns.thread_lock(thread_id)
    lock.acquire()
    try:
        outcome = engine.add_said(
            thread_id,
            turn_id,
            "Your picture is ready.",
            job_id="j1",
            settings=replace(engine.DEFAULTS, turn_seconds=0.1),
            db_path=db,
        )
    finally:
        lock.release()
    assert outcome == "busy"
    assert said_count(thread_id, db) == 0


def said_count(thread_id, db) -> int:
    return sum(
        1
        for e in record.entries(thread_id, db_path=db)
        if e.kind == "assistant" and e.payload["text"] == "Your picture is ready."
    )
