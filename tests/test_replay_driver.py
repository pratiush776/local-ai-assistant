"""Today's driver against a scripted fake backend (acceptance item 5): the flattening,
compaction replacement, and the approve and deny paths — plus a parity check that runs
the same event streams through the GUI's own glue and expects the same history."""

from dataclasses import dataclass, field

import pytest

from assistant import deliberation
from assistant.evals.replay.driver import TurnResult
from assistant.evals.replay.today import (
    SURFACE_ERROR_TAIL,
    TodayDriver,
    normalise,
    set_thinking,
    surface_text,
)


@dataclass
class Ev:
    """The shape of a backend event: kind, text, data."""

    kind: str
    text: str = ""
    data: dict = field(default_factory=dict)


def approval(tool="add_reminder", **more):
    data = {
        "args": {"text": "print boarding pass", "date": "2024-05-16"},
        "state": [{"role": "system", "content": "working state"}],
        "tainted": True,
        "resume": {"steps": 1},
        "warnings": ["careful"],
        **more,
    }
    return Ev("approval_request", tool, data)


class FakeBackend:
    """`respond` plays the next scripted stream; `respond_resume` plays the next resume
    stream. Both record how they were called."""

    def __init__(self, turns=(), resumes=()):
        self.turns = list(turns)
        self.resumes = list(resumes)
        self.respond_calls = []
        self.resume_calls = []

    def respond(self, text, history, *, force_escalate=False, use_memory=False):
        self.respond_calls.append(
            {
                "text": text,
                "history": [dict(m) for m in history],
                "force_escalate": force_escalate,
                "use_memory": use_memory,
            }
        )
        yield from self.turns.pop(0)

    def respond_resume(
        self, state, name, args, approved, *, tainted=False, resume=None
    ):
        self.resume_calls.append(
            {
                "state": state,
                "name": name,
                "args": args,
                "approved": approved,
                "tainted": tainted,
                "resume": resume,
            }
        )
        yield from self.resumes.pop(0)


def driver_for(backend, **hooks) -> TodayDriver:
    driver = TodayDriver(backend.respond, backend.respond_resume, **hooks)
    driver.open("t")
    return driver


TOOL_TURN = [
    Ev("status", "Reading your message…"),
    Ev(
        "route",
        "route=local label=action",
        {"route": "local", "label": "action", "confidence": 0.9},
    ),
    Ev("delta", "Let me check."),
    Ev("tool_call", "list_events", {"args": {"date": "2024-05-17"}}),
    Ev("tool_result", "list_events", {"result": "14:00 Client Presentation", "ms": 3}),
    Ev("delta", "You have "),
    Ev("delta", "one event."),
    Ev("timing", "", {"total_ms": 900, "steps": 2}),
    Ev("done", "You have one event.", {"label": "action", "model": "m"}),
]


# ------------------------------- the flattening -------------------------------
def test_the_surface_keeps_the_user_text_and_the_visible_answer_and_nothing_else():
    backend = FakeBackend([TOOL_TURN, [Ev("delta", "Sure."), Ev("done", "Sure.")]])
    driver = driver_for(backend)

    first = driver.send("t", "  what's on friday?  ", "deny")
    # every streamed piece glued together, exactly as the GUI shows it: no space
    # between the lead-in and the answer, and no trace of the tool call
    assert first.answer == "Let me check.You have one event."
    assert driver.held("t") == [
        {"role": "user", "content": "what's on friday?"},
        {"role": "assistant", "content": "Let me check.You have one event."},
    ]
    assert first.held_messages == 2 and first.stop_state is None

    driver.send("t", "thanks", "deny")
    # the next turn is handed that flattened history — tool call and result are gone
    assert backend.respond_calls[1]["history"] == [
        {"role": "user", "content": "what's on friday?"},
        {"role": "assistant", "content": "Let me check.You have one event."},
    ]
    assert backend.respond_calls[1]["use_memory"] is True
    assert backend.respond_calls[1]["force_escalate"] is False
    assert len(driver.held("t")) == 4


def test_the_final_text_is_used_only_when_nothing_streamed():
    backend = FakeBackend(
        [
            [Ev("tool_call", "list_reminders"), Ev("done", "No reminders set.")],
            # pieces streamed before a step limit: the canned ending is NOT shown
            [Ev("delta", "Let me look."), Ev("done", "I reached my step limit.")],
        ]
    )
    driver = driver_for(backend)
    assert driver.send("t", "any reminders?", "deny").answer == "No reminders set."
    assert driver.send("t", "and next week?", "deny").answer == "Let me look."


def test_events_come_back_timestamped_in_order_with_the_tool_activity():
    result = driver_for(FakeBackend([TOOL_TURN])).send("t", "what's on friday?", "deny")
    assert isinstance(result, TurnResult)
    kinds = [e.kind for e in result.events]
    assert kinds == [e.kind for e in TOOL_TURN]
    times = [e.t for e in result.events]
    assert times == sorted(times) and times[0] >= 0
    assert result.duration_s == times[-1] and result.submitted_at > 1_600_000_000
    call = next(e for e in result.events if e.kind == "tool_call")
    assert call.text == "list_events" and call.data == {"args": {"date": "2024-05-17"}}
    done = next(e for e in result.events if e.kind == "tool_result")
    assert done.data == {
        "ok": True,
        "chars": 25,
        "preview": "14:00 Client Presentation",
        "ms": 3,
    }
    assert TurnResult.from_json(result.to_json()) == result  # survives the worker pipe


# ------------------------------- compaction -------------------------------
def test_a_compaction_event_that_carries_a_history_replaces_what_is_held():
    recap = [{"role": "assistant", "content": "Earlier conversation summary:\n…"}]
    backend = FakeBackend(
        [
            [Ev("delta", "one"), Ev("done", "one")],
            [
                Ev(
                    "compaction",
                    "Compacted older conversation history.",
                    {"history": recap, "summary": "…", "before_tokens_est": 7000},
                ),
                Ev("delta", "two"),
                Ev("done", "two"),
            ],
        ]
    )
    driver = driver_for(backend)
    driver.send("t", "first", "deny")
    result = driver.send("t", "second", "deny")
    assert driver.held("t") == [
        *recap,
        {"role": "user", "content": "second"},
        {"role": "assistant", "content": "two"},
    ]
    event = next(e for e in result.events if e.kind == "compaction")
    # the signal is kept; the recap text is not copied into the record
    assert event.data == {"replaced_history": True, "before_tokens_est": 7000}


def test_a_compaction_event_without_a_history_leaves_it_alone():
    backend = FakeBackend(
        [
            [Ev("delta", "one"), Ev("done", "one")],
            [
                Ev("compaction", "Summary unavailable.", {"error": "ReadTimeout"}),
                Ev("done", "two"),
            ],
        ]
    )
    driver = driver_for(backend)
    driver.send("t", "first", "deny")
    result = driver.send("t", "second", "deny")
    assert [m["content"] for m in driver.held("t")] == ["first", "one", "second", "two"]
    event = next(e for e in result.events if e.kind == "compaction")
    assert event.data == {"replaced_history": False, "error": "ReadTimeout"}


# ------------------------------- approvals -------------------------------
WRITE_RESULT = [
    Ev("tool_call", "add_reminder", {"args": {"date": "2024-05-16"}}),
    Ev(
        "tool_result",
        "add_reminder",
        {"result": "Reminder set for 2024-05-16: x", "ms": 5},
    ),
    Ev("delta", "Done."),
    Ev("timing", "", {"total_ms": 10}),
    Ev("done", "Done.", {"label": "action"}),
]


def test_an_approved_write_is_resumed_and_the_turn_is_kept_once():
    pause = approval()
    backend = FakeBackend([[Ev("delta", "Setting it."), pause]], [WRITE_RESULT])
    driver = driver_for(backend)
    result = driver.send("t", "remind me tomorrow", "approve")

    (resumed,) = backend.resume_calls
    assert resumed == {
        "state": pause.data["state"],
        "name": "add_reminder",
        "args": pause.data["args"],
        "approved": True,
        "tainted": True,
        "resume": {"steps": 1},
    }
    assert result.answer == "Setting it.Done."  # one turn across the pause
    assert [m["content"] for m in driver.held("t")] == [
        "remind me tomorrow",
        "Setting it.Done.",
    ]
    kinds = [e.kind for e in result.events]
    assert kinds[:3] == ["delta", "approval_request", "approval_decision"]
    asked, decided = result.events[1], result.events[2]
    assert asked.text == "add_reminder"
    # the agent's working state stays out of the record
    assert asked.data == {"args": pause.data["args"], "tainted": True, "warnings": 1}
    assert decided.data == {"approved": True}


def test_a_denied_write_is_resumed_as_declined():
    declined = [
        Ev("tool_call", "send_email", {"args": {"to": "a@b.c"}}),
        Ev(
            "tool_result",
            "send_email",
            {"result": "The user declined to run 'send_email'."},
        ),
        Ev("delta", "Okay, not sent."),
        Ev("done", "Okay, not sent."),
    ]
    backend = FakeBackend(
        [[approval("send_email", tainted=False, resume=None)]], [declined]
    )
    result = driver_for(backend).send("t", "email mark", "deny")
    assert backend.resume_calls[0]["approved"] is False
    assert backend.resume_calls[0]["tainted"] is False
    assert result.answer == "Okay, not sent."
    outcome = next(e for e in result.events if e.kind == "tool_result")
    assert outcome.data["ok"] is False  # declined: the write did not happen


def test_every_write_asked_for_in_a_turn_gets_the_same_answer():
    backend = FakeBackend(
        [[approval("add_reminder")]],
        [[approval("send_email")], WRITE_RESULT],
    )
    result = driver_for(backend).send("t", "do both", "approve")
    assert [c["name"] for c in backend.resume_calls] == ["add_reminder", "send_email"]
    assert all(c["approved"] for c in backend.resume_calls)
    assert [e.text for e in result.events if e.kind == "approval_decision"] == [
        "add_reminder",
        "send_email",
    ]


# ------------------------------- endings -------------------------------
def test_an_exception_becomes_the_guis_apology_and_the_turn_is_still_kept():
    def explode():
        yield Ev("delta", "Half an ans")
        raise RuntimeError("something unexpected")

    backend = FakeBackend([explode()])
    driver = driver_for(backend)
    result = driver.send("t", "hello", "deny")
    assert result.answer == "Half an ans" + SURFACE_ERROR_TAIL
    assert result.stop_state == "surface_error"
    assert (
        result.events[-1].kind == "error" and result.events[-1].text == "RuntimeError"
    )
    assert driver.held("t")[-1]["content"] == result.answer


def test_the_stop_reason_is_read_from_the_timing_event():
    stopped = [
        Ev("delta", "Looking."),
        Ev("timing", "", {"total_ms": 9, "stopped": "max_steps"}),
        Ev("done", "I reached my step limit before finishing.", {"label": "action"}),
    ]
    router_failed = [
        Ev("delta", "\n\n⚠️ The model didn't respond."),
        Ev("timing", "", {"route_ms": 30000}),
        Ev("done", "The model didn't respond.", {"label": "error", "model": None}),
    ]
    driver = driver_for(FakeBackend([stopped, router_failed]))
    assert driver.send("t", "a", "deny").stop_state == "max_steps"
    assert driver.send("t", "b", "deny").stop_state == "model_error"


def test_the_thinking_switch_is_set_the_way_the_gui_sets_it():
    set_thinking("low")
    assert deliberation.FORCED == "low"
    set_thinking("auto")  # auto hands the choice back to the difficulty classifier
    assert deliberation.FORCED is None
    with pytest.raises(ValueError, match="auto, off, low, high"):
        set_thinking("medium")


def test_what_the_gui_does_to_the_typed_text():
    assert surface_text("  hello  ") == "hello"
    assert surface_text("/local what time is it") == "what time is it"
    with pytest.raises(ValueError, match="paid"):
        surface_text("/claude explain this")
    with pytest.raises(ValueError):
        surface_text("   ")


def test_the_turn_is_persisted_the_way_the_gui_persists_it():
    order = []
    backend = FakeBackend([TOOL_TURN])
    driver = driver_for(
        backend,
        on_turn_start=lambda: order.append("start"),
        on_turn_finish=lambda text, final, raw: order.append((text, final, len(raw))),
    )
    driver.send("t", "what's on friday?", "deny")
    assert order == [
        "start",
        ("what's on friday?", "Let me check.You have one event.", 9),
    ]


def test_a_stored_history_can_seed_a_thread():
    backend = FakeBackend([[Ev("delta", "ok"), Ev("done", "ok")]])
    driver = TodayDriver(backend.respond, backend.respond_resume)
    history = [
        {"role": "user", "content": "earlier", "id": 7},
        {"role": "assistant", "content": "reply", "id": 8},
    ]
    driver.open("point", history)
    driver.send("point", "next request", "deny")
    assert backend.respond_calls[0]["history"] == [
        {"role": "user", "content": "earlier"},
        {"role": "assistant", "content": "reply"},
    ]
    assert len(history) == 2  # the stored history itself is not touched


@pytest.mark.parametrize(
    ("result", "ok"),
    [
        ("Reminder set for 2024-05-16: x", True),
        ("No events on 2024-05-16.", True),
        ("Error: could not fetch the page", False),
        ("Blocked: 'x@y.z' is not on the user's contacts", False),
        ("The user declined to run 'add_event'.", False),
        ("Tool 'send_email' is not available in this run.", False),
        ("Could not read the date/time. Use date 'YYYY-MM-DD'", False),
        ("No reminder with id 9.", False),
    ],
)
def test_whether_a_tool_did_what_was_asked_is_read_from_its_result(result, ok):
    _, _, data = normalise(Ev("tool_result", "x", {"result": result}))
    assert data["ok"] is ok and data["chars"] == len(result)


# ------------------- parity with the GUI's own glue -------------------
def gui_turn(gui, stream, clean, text):
    """Run one event stream through gui/app.py's _stream_frames + _finish, as chat_fn
    does, and return (final visible answer, the history the GUI then holds)."""
    ctx = {
        "display": [
            {"role": "user", "content": text},
            {"role": "assistant", "content": ""},
        ],
        "flow": ["**Flow**"],
        "answer": "",
        "final": "",
        "route_txt": "",
        "timings": {},
        "cids": [],
        "ctexts": [],
        "events": [],
        "last_cite": {"ids": [], "texts": []},
        "text": text,
        "thread_id": "t",
    }
    frames = gui._stream_frames(stream, ctx, clean, {})
    try:
        while True:
            next(frames)
    except StopIteration as stop:
        assert stop.value is None  # these streams do not pause
    (final_frame,) = list(gui._finish(ctx, clean, {}))
    return ctx["final"], final_frame[2]


def failing_stream():
    yield Ev("delta", "Half an ans")
    raise RuntimeError("boom")


PARITY_STREAMS = {
    "tool turn": lambda: iter(TOOL_TURN),
    "nothing streamed": lambda: iter(
        [
            Ev("tool_call", "list_reminders", {"args": {}}),
            Ev("tool_result", "list_reminders", {"result": "No reminders set."}),
            Ev("timing", "", {"total_ms": 1}),
            Ev("done", "No reminders set.", {"label": "direct_op"}),
        ]
    ),
    "step limit after a lead-in": lambda: iter(
        [Ev("delta", "Let me look."), Ev("done", "I reached my step limit.")]
    ),
    "compaction": lambda: iter(
        [
            Ev(
                "compaction",
                "Compacted.",
                {"history": [{"role": "assistant", "content": "recap"}]},
            ),
            Ev("delta", "two"),
            Ev("done", "two"),
        ]
    ),
    "unexpected error": failing_stream,
}


@pytest.mark.parametrize("name", PARITY_STREAMS)
def test_the_driver_keeps_exactly_what_the_gui_keeps(name, monkeypatch):
    from assistant.gui import legacy_chat as gui

    monkeypatch.setattr(gui.record, "append_user", lambda *a, **k: None)
    monkeypatch.setattr(gui.record, "append_assistant", lambda *a, **k: None)
    monkeypatch.setattr(gui, "capture", lambda *a, **k: None)
    clean = [
        {"role": "user", "content": "earlier"},
        {"role": "assistant", "content": "reply"},
    ]
    gui_final, gui_history = gui_turn(gui, PARITY_STREAMS[name](), clean, "the message")

    backend = FakeBackend([PARITY_STREAMS[name]()])
    driver = TodayDriver(backend.respond, backend.respond_resume)
    driver.open("t", clean)
    result = driver.send("t", "the message", "deny")

    assert result.answer == gui_final
    assert driver.held("t") == gui_history
