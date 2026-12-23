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
        return [stt.Word("Cancel.", offset)]

    monkeypatch.setattr(stt, "decode", words)
    return calls


def resolve(mic, event):
    runtime.run(lambda: None)
    if event["final"]:
        return event["final"]
    return mic.feed(b"")["final"]


def ended(mic, pcm=b""):
    """The final of `pcm`, fed to a microphone whose message can be taken back."""
    mic.feed(pcm + QUIET * 10, patience="open")
    runtime.run(lambda: None)
    final = mic.feed(QUIET * 4, patience="open")["final"]
    assert final is not None
    return final


def test_onset_and_quiet_short_reply(audio):
    mic = listener.Listener("handsfree")
    assert not mic.feed(QUIET * 14)["candidate"]
    start = mic.feed(SPEECH + QUIET)
    assert start["candidate"] and not start["hearing"]
    heard = mic.feed(SPEECH * 2)
    assert heard["hearing"] and not heard["candidate"]
    assert not mic.feed(QUIET * 38)["pending"]
    end = mic.feed(QUIET)
    assert not end["hearing"] and not end["candidate"]
    final = resolve(mic, end)
    assert final["text"] == "Cancel."
    assert final["endpoint_ms"] == 1248
    assert not mic.feed(b"")["final"]  # no resubmission on poll
    assert len(audio[-1][0]) == 9600 * 2 + 4 * FRAME


@pytest.mark.parametrize(
    "levels, clear",
    [
        ([90] * 6, True),
        ([80] * 6, True),
        ([79] * 6, False),
        ([60, 99, 60, 99, 60, 60], False),  # a cough: loud for a moment only
        ([40, 99, 99, 99, 99, 99], True),  # the first sound of a word is weaker
        # quiet inside the turn is not its sound, nor is what came long before it
        ([90, 90, 90, 0, 0, 10, 90, 90], True),
        ([40] * 20 + [0] * 5 + [90] * 6, True),
    ],
)
def test_a_turn_says_whether_it_sounded_clearly_like_speech(
    audio, monkeypatch, levels, clear
):
    monkeypatch.setattr(vad, "Silero", lambda: lambda frame: max(frame) / 100)
    mic = listener.Listener("handsfree")
    frames = b"".join(bytes([level, 0]) * vad.FRAME for level in levels)
    final = resolve(mic, mic.feed(frames + QUIET * 39))
    assert final["text"] == "Cancel." and final["clear"] is clear
    again = resolve(mic, mic.feed(bytes([90, 0]) * vad.FRAME * 6 + QUIET * 39))
    assert again["clear"] is True  # each turn by its own sound


def test_a_word_the_recognizer_is_unsure_of_is_not_clear(audio, monkeypatch):
    turns = iter([[0.9], [0.7], [0.9, 0.7], [0.8, 0.8]])
    monkeypatch.setattr(
        stt,
        "decode",
        lambda *_: [stt.Word(f" yeah{i}", i, s) for i, s in enumerate(next(turns))],
    )
    mic = listener.Listener("handsfree")
    clear = [resolve(mic, mic.feed(SPEECH * 6 + QUIET * 39))["clear"] for _ in range(4)]
    assert clear == [True, False, False, True]


def test_a_word_is_as_certain_as_its_least_certain_letters(monkeypatch):
    heard = [(" Per", 0.95), ("fect", 0.7), (".", 0.3), (" Yeah", 0.9), ("!", 0.2)]
    tokens = [
        SimpleNamespace(text=text, start=i, confidence=sure)
        for i, (text, sure) in enumerate(heard)
    ]
    monkeypatch.setattr(stt, "_loaded", object)
    monkeypatch.setattr(stt, "_generate", lambda *_: SimpleNamespace(tokens=tokens))
    assert stt.decode(SPEECH) == [
        stt.Word(" Perfect.", 0, 0.7),
        stt.Word(" Yeah!", 3, 0.9),
    ]


@pytest.mark.parametrize(
    "text, patience, endpoint_ms",
    [
        ("What is the weather?", "open", 448),
        ("What is the weather", "open", 448),
        ("Send it to Maya.", "open", 448),
        ("What is the weather in?", "open", 1248),
        ("I've been thinking, and", "open", 1248),
        ("What is the weather?", "closed", 1248),
        ("Send it to Maya.", "closed", 1248),
        ("What is the weather in?", "closed", 1248),
    ],
)
def test_the_pause_that_ends_a_turn_follows_the_patience_and_the_words(
    audio, monkeypatch, text, patience, endpoint_ms
):
    def decode(data, offset):
        audio.append((data, offset))
        return [stt.Word(text, offset)]

    monkeypatch.setattr(stt, "decode", decode)
    mic = listener.Listener("handsfree")
    speech = SPEECH * 8
    # 320 ms of quiet, enough for the final padding
    mic.feed(speech + QUIET * 10, patience=patience)
    runtime.run(lambda: None)
    assert audio == [(speech + bytes(300 * 32), 0)]
    for quiet in (b"", QUIET * (endpoint_ms // 32 - 11)):
        event = mic.feed(quiet, patience=patience)
        assert event["hearing"] and not event["pending"]
        assert not event["partial"] and event["final"] is None
    final = mic.feed(QUIET, patience=patience)["final"]
    assert final["text"] == text and final["endpoint_ms"] == endpoint_ms
    assert mic.feed(b"")["final"] is None
    assert len(audio) == 1


def test_resumed_speech_replaces_the_early_decode(audio, monkeypatch):
    phrases = iter(["What is the weather?", "What is the weather in Rome?"])

    def decode(data, offset):
        audio.append((data, offset))
        return [stt.Word(next(phrases), offset)]

    monkeypatch.setattr(stt, "decode", decode)
    mic = listener.Listener("handsfree")
    first = SPEECH * 6 + QUIET * 12
    mic.feed(first, patience="open")
    runtime.run(lambda: None)
    assert len(audio) == 1
    resumed = mic.feed(SPEECH * 4 + QUIET * 10, patience="open")
    assert resumed["hearing"] and not resumed["partial"] and not resumed["final"]
    runtime.run(lambda: None)
    final = mic.feed(QUIET * 4, patience="open")["final"]
    assert final["text"] == "What is the weather in Rome?"
    assert len(audio) == 2 and audio[-1][0] == first + SPEECH * 4 + bytes(300 * 32)


def test_completed_statement_supersedes_an_unfinished_preview(audio, monkeypatch):
    phrases = iter(["Remind me to", "Remind me to stretch."])
    monkeypatch.setattr(stt, "decode", lambda *_: [stt.Word(next(phrases), 0)])
    mic = listener.Listener("handsfree")
    mic.feed(SPEECH * 10)
    runtime.run(lambda: None)
    mic.feed(SPEECH * 4 + QUIET * 10)
    runtime.run(lambda: None)
    waiting = mic.feed(QUIET * 3, patience="open")
    assert waiting["partial"] == "Remind me to" and waiting["hearing"]
    assert not waiting["pending"] and not waiting["final"]
    final = mic.feed(QUIET, patience="open")["final"]
    assert final["text"] == "Remind me to stretch." and final["endpoint_ms"] == 448


def test_the_words_two_decodings_agree_on_are_certain(audio, monkeypatch):
    heard = ["What is", "What is on", "What is on, my", "what is on my list"]
    phrases = iter([*heard, heard[-1], "Next"])
    monkeypatch.setattr(stt, "decode", lambda *_: [stt.Word(next(phrases), 0)])
    mic = listener.Listener("handsfree")
    said = []
    for _ in heard:
        mic.feed(SPEECH * 25)
        runtime.run(lambda: None)
        event = mic.feed(b"")
        said.append((event["partial"], event["certain"]))
    assert [partial for partial, _ in said] == heard
    # as they are written: a comma or a capital makes another word
    assert [certain for _, certain in said] == ["", "What is", "What is", ""]

    ended(mic, b"")
    mic.feed(SPEECH * 25)
    runtime.run(lambda: None)
    event = mic.feed(b"")
    assert (event["partial"], event["certain"]) == ("Next", "")  # another turn


def test_unfinished_preview_holds_a_slow_final_without_resubmission(audio, monkeypatch):
    mic = listener.Listener("handsfree")
    monkeypatch.setattr(stt, "decode", lambda *_: [stt.Word("Remind me to", 0)])
    mic.feed(SPEECH * 10)
    runtime.run(lambda: None)
    jobs = []

    def submit(*args):
        jobs.append(Future())
        return jobs[-1]

    monkeypatch.setattr(runtime.pool, "submit", submit)
    waiting = mic.feed(QUIET * 38, patience="open")
    assert waiting["partial"] == "Remind me to" and waiting["hearing"]
    assert not waiting["pending"] and waiting["final"] is None
    assert len(jobs) == 1
    assert mic.feed(QUIET, patience="open")["pending"]
    assert len(jobs) == 1
    jobs[0].set_result([stt.Word("Remind me to stretch.", 0)])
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
        job.set_result([stt.Word("Where am I?", 0)])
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
    monkeypatch.setattr(stt, "decode", lambda *_: [stt.Word("Actually,", 0)])
    mic = listener.Listener("handsfree")
    mic.feed(SPEECH * 10)
    runtime.run(lambda: None)
    assert mic.feed(QUIET * 32, patience="open")["hearing"]
    assert mic.feed(SPEECH * 4, patience="open")["hearing"]
    assert not mic.feed(QUIET * 38, patience="open")["pending"]
    assert resolve(mic, mic.feed(QUIET, patience="open"))["endpoint_ms"] == 1248


def seconds(data, offset):
    """One word per complete second, numbered by the time it is heard at."""
    if offset:
        assert data.startswith(bytes(9600))
        data, offset = data[9600:], offset + 0.3
    return [
        stt.Word(f" {round(offset) + i}", offset + i)
        for i in range(len(data) // 32_000)
    ]


def test_a_reopened_turn_is_recognised_as_one(audio, monkeypatch):
    monkeypatch.setattr(stt, "decode", lambda *a: (audio.append(a), seconds(*a))[1])
    mic = listener.Listener("handsfree")
    first = SPEECH * 64  # two seconds
    assert ended(mic, first)["reopened"] is False
    kept = mic.last.pcm
    assert kept == first + QUIET * 14
    alone = mic.feed(SPEECH * 40, patience="open")
    assert alone["hearing"] and alone["reopened"] is False

    runtime.run(lambda: None)
    joined = mic.feed(SPEECH, patience="open", reopen=True)
    assert joined["hearing"] and joined["reopened"] is False  # the words of the second
    runtime.run(lambda: None)
    both = mic.feed(SPEECH, patience="open")
    assert both["reopened"] is True and both["partial"].split()[0] == "0"
    assert both["certain"] == ""  # words that were sent before

    final = ended(mic, SPEECH * 30)
    assert final["reopened"] is True
    assert audio[-1] == (kept + SPEECH * 72 + bytes(300 * 32), 0)
    assert final["text"].split() == [str(i) for i in range(len(audio[-1][0]) // 32_000)]
    # The joined sound is the last ended turn now: it goes on in the same way.
    assert mic.last.pcm.startswith(kept)


def test_a_reopened_turn_goes_past_the_window(audio, monkeypatch):
    monkeypatch.setattr(stt, "decode", seconds)
    mic = listener.Listener("handsfree")

    def speak(batches, **asked):
        for i in range(batches):
            mic.feed(SPEECH * 15, patience="open", **(asked if i == 0 else {}))
            runtime.run(lambda: None)

    speak(50)  # 24 s, so its start is held as words alone
    ended(mic)
    assert mic.last.offset == 18 and mic.last.prefix
    speak(3)
    speak(40, reopen=True)
    assert len(mic.pcm) < 13 * 32_000
    final = ended(mic)
    assert final["reopened"] is True
    words = [int(word) for word in final["text"].split()]
    assert words == list(range(len(words))) and len(words) >= 44


def test_what_is_kept_goes_with_time_with_cancel_and_with_the_next_end(
    audio, monkeypatch
):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(listener, "monotonic", lambda: clock.now)
    mic = listener.Listener("handsfree")
    ended(mic, SPEECH * 8)
    clock.now += listener.KEEP_SECONDS - 0.1
    mic.feed(QUIET, patience="open")
    assert mic.last is not None
    clock.now += 0.1
    mic.feed(QUIET, patience="open")
    assert mic.last is None

    ended(mic, SPEECH * 8)
    mic.cancel()
    assert mic.last is None

    mic = listener.Listener("handsfree")
    ended(mic, SPEECH * 8)
    ended(mic, SPEECH * 20)
    assert mic.last.pcm.count(SPEECH) == 20


def test_reopen_changes_nothing_with_nothing_kept_or_nothing_heard(audio):
    mic = listener.Listener("handsfree")
    mic.feed(SPEECH * 8, patience="open", reopen=True)
    assert len(mic.pcm) == 8 * FRAME and not mic.reopened
    ended(mic)
    kept = mic.last
    quiet = mic.feed(QUIET * 2, patience="open", reopen=True)
    assert not quiet["hearing"] and mic.last is kept and not mic.reopened
    # Its start is held as words alone, so nothing can be put in front of it.
    mic.feed(SPEECH * 8, patience="open")
    mic.offset = 9.0
    mic.feed(SPEECH, patience="open", reopen=True)
    assert mic.last is kept and not mic.reopened
    mic.cancel()


def test_a_held_microphone_keeps_no_sound_after_its_end(audio):
    mic = listener.Listener("hold")
    assert resolve(mic, mic.feed(SPEECH * 8, finish=True))["text"] == "Cancel."
    assert mic.last is None


def test_next_utterance_starts_during_pending_final(audio, monkeypatch):
    blocked, release = threading.Event(), threading.Event()

    def decode(*args):
        blocked.set()
        assert release.wait(3)
        return [stt.Word("First", 0)]

    monkeypatch.setattr(stt, "decode", decode)
    mic = listener.Listener("handsfree")
    try:
        assert mic.feed(SPEECH * 4 + QUIET * 39)["pending"]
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
            stt.Word(" " + str((int(offset) + i) % 3), offset + i)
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
    final = resolve(mic, mic.feed(QUIET * 39))
    assert final["text"].split() == [str(i % 3) for i in range(90)]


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


def post(client, *, seq=0, mode="hold", pcm=SPEECH, finish=False, headers=None, **told):
    return client.post(
        URL,
        params={"mode": mode, "seq": seq, "finish": finish, **told},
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


def test_the_page_tells_the_patience_and_the_reopening(api):
    manager, client = api
    fed = []

    class Mic:
        mode = "handsfree"

        def feed(self, pcm, **asked):
            fed.append(asked)
            return {}

        def cancel(self):
            pass

    assert post(client, mode="handsfree").is_success
    next(iter(manager.streams.values())).mic = Mic()
    for seq, told in enumerate(({}, {"patience": "open", "reopen": True}), start=1):
        assert post(client, seq=seq, mode="handsfree", **told).is_success
    assert fed == [
        {"finish": False, "patience": "closed", "reopen": False},
        {"finish": False, "patience": "open", "reopen": True},
    ]
    assert post(client, seq=3, mode="handsfree", patience="short").status_code == 422


def test_earlier_words_are_retained_when_decoder_skips_an_overlap():
    left = [stt.Word("Don't", 10.5), stt.Word(" send", 11.5)]
    right = [stt.Word("the", 13.0), stt.Word(" email.", 13.4)]
    merged = recognition._join(left, right, 10.5)
    assert recognition.text_of(merged) == "Don't send the email."
