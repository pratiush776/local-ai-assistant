"""The command-line chat.

A thin dev REPL: it prints the trace (route, status, tools, timings) dimmed and streams
the answer; this file only does I/O. Which loop answers is `surface.LOOP` (the
ASSISTANT_LOOP setting): by default the turn loop (`agent/engine.py`), which keeps each
run's conversation in a thread of its own in the record (`_chat_on_the_loop`); with
ASSISTANT_LOOP=legacy, `respond()`, the conversation held here (`chat`, below).
"""

import anthropic
import httpx

from . import surface
from .agent import engine
from .conversations import store
from .models import gateway
from .respond import respond, respond_resume
from .trace import capture

DIM, RESET = "\033[2m", "\033[0m"


def _trace(text: str) -> None:
    print(f"{DIM}· {text}{RESET}")


def _consume(stream, events: list, state: dict):
    """Print an event stream. Returns the approval_request Event if the run paused
    for a write, else None. Accumulates the final answer into state['answer']."""
    for ev in stream:
        events.append(ev)
        if ev.kind in ("status", "route", "memory_recall"):
            _trace(ev.text)
        elif ev.kind == "compaction":
            _trace(ev.text)
            if "history" in ev.data:
                state["history"] = ev.data["history"]
        elif ev.kind == "tool_call":
            _trace(f"→ {ev.text}({ev.data.get('args', {})})")
        elif ev.kind == "tool_result":
            _trace(f"  ↳ {str(ev.data.get('result', '')).splitlines()[0][:70]}")
        elif ev.kind == "delta":
            if not state["started"]:
                print("assistant › ", end="", flush=True)
                state["started"] = True
            print(ev.text, end="", flush=True)
            state["answer"] += ev.text
        elif ev.kind == "citations":
            print(f"\n{DIM}{ev.text}{RESET}", end="")
        elif ev.kind == "timing":
            _trace(" ".join(f"{k}={v}" for k, v in ev.data.items()))
        elif ev.kind == "approval_request":
            return ev
        elif ev.kind == "done":
            state["answer"] = ev.text or state["answer"]
    return None


def _ask(pause) -> bool:
    return input(
        f"\n{DIM}approve {pause.text}({pause.data['args']})? [y/N] › {RESET}"
    ).strip().lower() in ("y", "yes")


def _chat_on_the_loop() -> None:
    """The command-line chat on the turn loop: one new thread per run, made at the
    first message (it does not become the window's current thread). The events are
    read through `surface.follow`, so Ctrl-C while an answer arrives stops the turn
    (the loop records it as stopped) and returns to the prompt."""
    surface.start()
    thread_id = None
    escalate_next = False
    print("Type /escalate to send the next message to Claude, /quit to exit.")
    while True:
        user_msg = input("\nyou › ").strip()
        if user_msg in ("/quit", "quit", "exit"):
            break
        if user_msg == "/escalate":
            escalate_next = True
            _trace("next message will go to Claude")
            continue
        if not user_msg:
            continue
        thread_id = thread_id or store.create_thread()

        state, events = {"answer": "", "started": False}, []
        if escalate_next:
            stream = surface.ask_paid_model(thread_id, user_msg, surface="cli")
        else:
            stream = engine.run_turn(
                thread_id, user_msg, surface="cli", settings=surface.settings()
            )
        escalate_next = False
        followed = surface.follow(stream, thread_id)
        try:
            pause = _consume(followed, events, state)
            while pause is not None:  # a write is waiting — ask, then carry on
                approved = _ask(pause)
                followed = surface.follow(
                    engine.resolve_approval(
                        thread_id,
                        pause.data["request_id"],
                        approved,
                        settings=surface.settings(),
                    ),
                    thread_id,
                )
                pause = _consume(followed, events, state)
        except KeyboardInterrupt:
            followed.close()  # the turn is cancelled; the loop records it as stopped
            _trace("stopped")
        except engine.ApprovalError:
            _trace("that request is no longer waiting for a decision")
        capture(user_msg, events)
        answer = state["answer"]
        if answer and not state["started"]:  # nothing streamed — print once
            print(f"assistant › {answer}")
        done = next((e for e in reversed(events) if e.kind == "done"), None)
        if done is not None and "steps" in done.data:  # the loop's totals
            print()
            _trace(" ".join(f"{k}={v}" for k, v in done.data.items()))
        print()


def chat() -> None:
    # Keep the local model in memory for as long as this chat runs, start loading it now
    # on a background thread (the prompt below appears at once; a message typed before the
    # load finishes simply waits for it), and unload it on a clean exit.
    gateway.keep_loaded()
    _trace("loading the local model in the background")
    if surface.LOOP == "engine":
        _chat_on_the_loop()
        return
    messages: list[dict] = []
    escalate_next = False
    print("Type /escalate to send the next message to Claude, /quit to exit.")
    while True:
        user_msg = input("\nyou › ").strip()
        if user_msg in ("/quit", "quit", "exit"):
            break
        if user_msg == "/escalate":
            escalate_next = True
            _trace("next message will go to Claude")
            continue
        if not user_msg:
            continue

        state, events = {"answer": "", "started": False}, []
        try:
            pause = _consume(
                respond(
                    user_msg, messages, force_escalate=escalate_next, use_memory=True
                ),
                events,
                state,
            )
            while pause is not None:  # a write is waiting — ask, then resume
                ok = input(
                    f"\n{DIM}approve {pause.text}({pause.data['args']})? [y/N] › "
                    f"{RESET}"
                ).strip().lower() in ("y", "yes")
                pause = _consume(
                    respond_resume(
                        pause.data["state"],
                        pause.text,
                        pause.data["args"],
                        ok,
                        tainted=pause.data.get("tainted", False),
                        resume=pause.data.get("resume"),
                    ),
                    events,
                    state,
                )
            capture(user_msg, events)
        except (httpx.HTTPError, anthropic.APIError):
            print("\n[network error — nothing stored]")
            escalate_next = False
            continue
        answer = state["answer"]
        if answer and not state["started"]:  # action turns aren't streamed — print once
            print(f"assistant › {answer}")
        print()

        escalate_next = False
        messages = state.get("history", messages) + [
            {"role": "user", "content": user_msg},
            {"role": "assistant", "content": answer},
        ]


def main() -> None:
    chat()
