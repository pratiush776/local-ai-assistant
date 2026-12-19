"""Streaming microphone contract with deterministic frames and an isolated worker."""

import io
import threading
import wave
from concurrent.futures import Future
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from assistant.api import listen, private_chat
from assistant.voice import listener, recognition, runtime, stt, vad

URL = "/v0/voice/listen/abcdefgh01234567"
FRAME = 2 * vad.FRAME
SPEECH = b"\x01\x00" * vad.FRAME
QUIET = bytes(FRAME)


@pytest.fixture
def audio(monkeypatch):
    monkeypatch.setattr(vad, "Silero", lambda: lambda frame: 0.9 if any(frame) else 0.0)
    calls = []

    def words(data, offset):
        calls.append((data, offset))
        return [stt.Word("Cancel.", offset, 1.0)]

    monkeypatch.setattr(stt, "decode", words)
    return calls


def resolve(mic, event):
    runtime.run(lambda: None)
    if event["final"]:
        return event["final"]
    return mic.feed(b"")["final"]


def test_onset_and_quiet_short_reply(audio):
    mic = listener.Listener("handsfree")
    assert not mic.feed(QUIET * 14)["candidate"]
    start = mic.feed(SPEECH + QUIET)
    assert start["candidate"] and not start["hearing"]
    heard = mic.feed(SPEECH * 2)
    assert heard["hearing"] and not heard["candidate"]
    assert not mic.feed(QUIET * 19)["pending"]
    end = mic.feed(QUIET)
    assert not end["hearing"] and not end["candidate"]
    final = resolve(mic, end)
    assert final["text"] == "Cancel." and not final["review"]
    assert final["endpoint_ms"] == 640
    assert not mic.feed(b"")["final"]  # no resubmission on poll
    assert len(audio[-1][0]) == 9600 * 2 + 4 * FRAME


@pytest.mark.parametrize(
    "text, endpoint_ms",
    [
        ("What is the weather?", 448),
        ("How does rain form.", 448),
        ("What is the weather", 640),
        ("When do I send it?", 640),
        ("What is the weather in?", 1248),
    ],
)
def test_early_decode_stays_private_until_endpoint(
    audio, monkeypatch, text, endpoint_ms
):
    def decode(data, offset):
        audio.append((data, offset))
        return [stt.Word(text, offset, 1)]

    monkeypatch.setattr(stt, "decode", decode)
    mic = listener.Listener("handsfree")
    speech = SPEECH * 8
    mic.feed(speech + QUIET * 10)  # 320 ms of quiet, enough for the final padding
    runtime.run(lambda: None)
    assert audio == [(speech + bytes(300 * 32), 0)]
    for event in (mic.feed(b""), mic.feed(QUIET * (endpoint_ms // 32 - 11))):
        assert event["hearing"] and not event["pending"]
        assert not event["partial"] and event["final"] is None
    final = mic.feed(QUIET)["final"]
    assert final["text"] == text and final["endpoint_ms"] == endpoint_ms
    assert mic.feed(b"")["final"] is None
    assert len(audio) == 1


def test_resumed_speech_replaces_the_early_decode(audio, monkeypatch):
    phrases = iter(["What is the weather?", "What is the weather in Rome?"])

    def decode(data, offset):
        audio.append((data, offset))
        return [stt.Word(next(phrases), offset, 1)]

    monkeypatch.setattr(stt, "decode", decode)
    mic = listener.Listener("handsfree")
    first = SPEECH * 6 + QUIET * 12
    mic.feed(first)
    runtime.run(lambda: None)
    assert len(audio) == 1
    resumed = mic.feed(SPEECH * 4 + QUIET * 10)
    assert resumed["hearing"] and not resumed["partial"] and not resumed["final"]
    runtime.run(lambda: None)
    final = mic.feed(QUIET * 4)["final"]
    assert final["text"] == "What is the weather in Rome?"
    assert len(audio) == 2 and audio[-1][0] == first + SPEECH * 4 + bytes(300 * 32)


def test_completed_statement_supersedes_an_unfinished_preview(audio, monkeypatch):
    phrases = iter(["Remind me to", "Remind me to stretch."])
    monkeypatch.setattr(stt, "decode", lambda *_: [stt.Word(next(phrases), 0, 1)])
    mic = listener.Listener("handsfree")
    mic.feed(SPEECH * 10)
    runtime.run(lambda: None)
    mic.feed(SPEECH * 4 + QUIET * 10)
    runtime.run(lambda: None)
    waiting = mic.feed(QUIET * 9)
    assert waiting["partial"] == "Remind me to" and waiting["hearing"]
    assert not waiting["pending"] and not waiting["final"]
    final = mic.feed(QUIET)["final"]
    assert final["text"] == "Remind me to stretch." and final["endpoint_ms"] == 640


def test_unfinished_preview_holds_a_slow_final_without_resubmission(audio, monkeypatch):
    mic = listener.Listener("handsfree")
    monkeypatch.setattr(stt, "decode", lambda *_: [stt.Word("Remind me to", 0, 1)])
    mic.feed(SPEECH * 10)
    runtime.run(lambda: None)
    jobs = []

    def submit(*args):
        jobs.append(Future())
        return jobs[-1]

    monkeypatch.setattr(runtime.pool, "submit", submit)
    waiting = mic.feed(QUIET * 38)
    assert waiting["partial"] == "Remind me to" and waiting["hearing"]
    assert not waiting["pending"] and waiting["final"] is None
    assert len(jobs) == 1
    assert mic.feed(QUIET)["pending"]
    assert len(jobs) == 1
    jobs[0].set_result([stt.Word("Remind me to stretch.", 0, 1)])
    final = mic.feed(b"")["final"]
    assert final["text"] == "Remind me to stretch." and final["endpoint_ms"] == 1248


@pytest.mark.parametrize("running", [False, True])
def test_cancel_discards_queued_and_running_early_decode(audio, monkeypatch, running):
    job = Future()
    monkeypatch.setattr(runtime.pool, "submit", lambda *args: job)
    mic = listener.Listener("handsfree")
    mic.feed(SPEECH * 5 + QUIET * 10)
    assert mic.candidate is not None
    if running:
        job.set_running_or_notify_cancel()
    mic.cancel()
    assert mic.candidate is None and not mic.pcm
    if running:
        job.set_result([stt.Word("Where am I?", 0, 1)])
    else:
        assert job.cancelled()
    event = mic.feed(b"")
    assert not event["hearing"] and not event["pending"]
    assert not event["partial"] and event["final"] is None


def test_hold_carries_a_pause_and_flushes_tail_once(audio):
    mic = listener.Listener("hold")
    mic.feed(SPEECH * 9)
    runtime.run(lambda: None)
    event = mic.feed(QUIET * 60)
    assert event["partial"] == "Cancel."
    assert event["hearing"] and not event["final"]
    mic.feed(SPEECH[:144])
    final = resolve(mic, mic.feed(SPEECH[144:] + SPEECH[:2], finish=True))
    assert final["text"] == "Cancel."
    assert len(audio[-1][0]) == 71 * FRAME


def test_hesitation_extends_the_pause_without_issuing_an_action(audio, monkeypatch):
    monkeypatch.setattr(stt, "decode", lambda *_: [stt.Word("Actually,", 0, 1)])
    mic = listener.Listener("handsfree")
    mic.feed(SPEECH * 10)
    runtime.run(lambda: None)
    assert mic.feed(QUIET * 32)["hearing"]
    assert mic.feed(SPEECH * 4)["hearing"]
    assert not mic.feed(QUIET * 38)["pending"]
    assert resolve(mic, mic.feed(QUIET))["endpoint_ms"] == 1248


def test_next_utterance_starts_during_pending_final(audio, monkeypatch):
    blocked, release = threading.Event(), threading.Event()

    def decode(*args):
        blocked.set()
        assert release.wait(3)
        return [stt.Word("First", 0, 1)]

    monkeypatch.setattr(stt, "decode", decode)
    mic = listener.Listener("handsfree")
    try:
        assert mic.feed(SPEECH * 4 + QUIET * 20)["pending"]
        assert blocked.wait(3)
        e = mic.feed(SPEECH * 4)
        assert e["hearing"] and e["pending"] and e["final"] is None
    finally:
        release.set()
    runtime.run(lambda: None)
    event = mic.feed(SPEECH)
    assert event["hearing"] and event["final"]["text"] == "First"
    mic.cancel()


def test_detector_during_decode_failure_and_silence(audio, monkeypatch):
    mic = listener.Listener("hold")
    assert mic.feed(QUIET * 5, finish=True)["final"]["error"] == "silence"

    def fail(*args):
        raise RuntimeError("secret")

    monkeypatch.setattr(stt, "decode", fail)
    final = resolve(mic, mic.feed(SPEECH * 5, finish=True))
    assert final["error"] == "failed" and not final["text"]
    assert "secret" not in str(final)


def test_ninety_seconds_of_continuous_speech_is_one_bounded_turn(audio, monkeypatch):
    # One word per complete second, repeated words distinguish the overlap.
    def decode(data, offset):
        if offset:
            assert data.startswith(bytes(9600))
            data = data[9600:]
            offset += 0.3
        return [
            stt.Word(" " + str((int(offset) + i) % 3), offset + i, 1.0)
            for i in range(len(data) // 32_000)
        ]

    monkeypatch.setattr(stt, "decode", decode)
    mic = listener.Listener("handsfree")
    for _ in range(188):
        e = mic.feed(SPEECH * 15)
        runtime.run(lambda: None)
        assert e["hearing"] and not e["pending"] and not e["final"]
        assert len(mic.pcm) < 13 * 32_000
    assert mic.offset >= 72
    final = resolve(mic, mic.feed(QUIET * 20))
    assert final["text"].split() == [str(i % 3) for i in range(90)]


@pytest.mark.parametrize(
    ("word", "label"),
    [
        ("not", "negation"),
        ("don't", "negation"),
        ("No", "negation"),
        ("4:15", "number"),
        ("Thursday", "number"),
        ("five", "number"),
        ("Maria", "name"),
        ("apple", "unclear"),
    ],
)
def test_uncertain_details_are_not_silently_changed(word, label):
    words = [stt.Word("Choose", 0, 1), stt.Word(" " + word, 0.5, 0.45)]
    assert recognition.review(words, ()) == (label, None)
    assert recognition.text_of(words) == "Choose " + word


def test_garbled_negation_before_an_action_is_flagged_even_if_not_in_dictionary():
    words = [
        stt.Word("Do", 0, 1),
        stt.Word(" knot", 0.2, 0.64),
        stt.Word(" send", 0.4, 1),
    ]
    assert recognition.review(words, ()) == ("negation", None)


def test_ephemeral_name_suggestion_needs_evidence_and_never_overwrites_input():
    vocabulary = listen._names("Maya%20Gupta%0A123%0ANeha%0A%3Cjunk%3E")
    assert vocabulary == ("Maya", "Gupta", "Neha")
    words = [stt.Word("Call", 0, 1), stt.Word(" Maia.", 0.4, 0.67)]
    assert recognition.review(words, vocabulary) == ("name", "Call Maya.")
    assert recognition.review(words, ()) == ("name", None)
    assert recognition.text_of(words) == "Call Maia."
    words[1] = stt.Word(" Maia.", 0.4, 0.99)
    assert recognition.review(words, vocabulary) == (None, None)


def test_clip_compatibility_never_opens_a_temp_file(monkeypatch):
    encoded = io.BytesIO()
    with wave.open(encoded, "wb") as wav:
        wav.setparams((1, 2, 48000, 0, "NONE", ""))
        wav.writeframes(SPEECH * 3)
    captured = []
    monkeypatch.setattr(stt, "_model", object())

    def generate(model, pcm):
        captured.append(pcm)
        return SimpleNamespace(text=" Hello ")

    monkeypatch.setattr(stt, "_generate", generate)
    assert stt._recognise_blocking(encoded.getvalue(), 16000) == "Hello"
    assert len(captured[0]) == FRAME


@pytest.fixture
def api(audio):
    app = FastAPI()
    manager = listen.install(app, prefix="/v0", ready=lambda: True)
    with TestClient(app) as client:
        yield manager, client
    manager.clear()


def post(client, *, seq=0, mode="hold", pcm=SPEECH, finish=False, headers=None):
    return client.post(
        URL,
        params={"mode": mode, "seq": seq, "finish": finish},
        content=pcm,
        headers=headers,
    )


def test_wire_protocol_and_close_race(api):
    manager, client = api
    response = post(client, pcm=SPEECH * 3, finish=True)
    assert (
        response.status_code == 200 and response.headers["cache-control"] == "no-store"
    )
    runtime.run(lambda: None)
    result = response.json()["final"] or post(client, seq=1, pcm=b"").json()["final"]
    assert result["text"] == "Cancel."
    assert client.delete(URL).status_code == 204
    assert not manager.streams
    assert post(client).status_code == 409


def test_cancel_can_beat_the_first_frame(api):
    manager, client = api
    client.delete(URL)
    assert post(client).status_code == 409 and not manager.streams


def test_reordering_expires_the_stream_before_more_audio_is_used(api):
    manager, client = api
    assert post(client).status_code == 200
    assert post(client, seq=2).status_code == 409
    assert not manager.streams


def test_rejected_packets_and_loss_of_readiness(api):
    manager, client = api
    assert post(client, pcm=b"1").status_code == 422
    assert post(client, pcm=bytes(16002)).status_code == 413
    manager.ready = lambda: False
    response = post(client)
    assert response.status_code == 409 and response.json()["error"] == "voice_off"
    assert not manager.streams


def test_only_this_private_microphone_is_closed(audio, tmp_path):
    app = FastAPI()
    listeners = listen.install(app, prefix="/v0", ready=lambda: True)
    live = SimpleNamespace(
        speaking=lambda: False, away=lambda: False, turn_settings=lambda: None
    )
    sessions = private_chat.Sessions(
        tmp_path / "test.db", live, None, False, lambda: False
    )
    sessions.install(app, clear_voice=listeners.clear)
    sessions.start()
    try:
        with TestClient(app) as client:
            token = client.post("/v0/private").json()["token"]
            h = {private_chat.HEADER: token}
            before = sessions.items[token].touched
            assert post(client, headers=h, pcm=QUIET).status_code == 200
            assert post(client, headers=h, seq=1, pcm=b"").status_code == 200
            assert sessions.items[token].touched == before
            assert post(client).status_code == 200
            assert len(listeners.streams) == 2
            assert client.delete("/v0/private", headers=h).status_code == 204
            assert len(listeners.streams) == 1
            assert post(client, seq=1).status_code == 200
            assert post(client, seq=2, headers=h).status_code == 410
    finally:
        sessions.shutdown()
        listeners.clear()


def test_a_screen_change_updates_and_clears_names_without_resending_every_packet(api):
    manager, client = api
    header = "X-Splash-Vocabulary"
    assert post(client, headers={header: "Maya"}).is_success
    mic = next(iter(manager.streams.values())).mic
    assert mic.vocabulary == ("Maya",)
    assert post(client, seq=1).is_success
    assert mic.vocabulary == ("Maya",)
    assert post(client, seq=2, headers={header: "Emilie%20Chen"}).is_success
    assert mic.vocabulary == ("Emilie", "Chen")
    assert post(client, seq=3, headers={header: ""}).is_success
    assert not mic.vocabulary
    client.delete(URL)
    assert not mic.pcm and not mic.rest and not mic.partial and mic.probability is None


def test_earlier_words_are_retained_when_decoder_skips_an_overlap():
    left = [stt.Word("Don't", 10.5, 1), stt.Word(" send", 11.5, 1)]
    right = [stt.Word("the", 13.0, 1), stt.Word(" email.", 13.4, 1)]
    merged = recognition._join(left, right, 10.5)
    assert recognition.text_of(merged) == "Don't send the email."


@pytest.mark.parametrize(
    "time, option",
    [
        ("attend", "ten"),
        ("at to", "two"),
        ("at for", "four"),
        ("at won", "one"),
        ("ate", "eight"),
        ("at too", "two"),
    ],
)
def test_ambiguous_times_prompt_instead_of_changing_a_reminder(time, option):
    sentence = f"Remind me tomorrow {time} to call home."
    words = [stt.Word(sentence, 0, 1)]
    assert recognition.review(words, ()) == (
        "time",
        f"Remind me tomorrow at {option} to call home.",
    )
    assert recognition.text_of(words) == sentence
    assert recognition.review([stt.Word("I plan to attend tomorrow.", 0, 1)], ()) == (
        None,
        None,
    )
