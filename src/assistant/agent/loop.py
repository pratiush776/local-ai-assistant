"""The agent loop: let a text model DO things by calling tools, step by step.

run_agent drives one request to completion: call the model, run any tools it
asks for, feed results back, repeat — until it answers or a stop condition trips.
"""

import json
import textwrap
import time
import uuid
from collections.abc import Iterator

import httpx

from assistant import clock
from assistant.agent import security, tools
from assistant.mcp import client as mcp_client
from assistant.models import gateway
from assistant.models.local import sampling_for
from assistant.respond import (
    CONTEXT_OVERFLOW_MESSAGE,
    CONTEXT_OVERFLOW_TAIL,
    MODEL_BUSY_MESSAGE,
    MODEL_BUSY_TAIL,
    Event,
)

MAX_STEPS = 8  # hard ceiling on model calls (cost/time)
# Whole-turn wall-clock budget: how long the entire multi-step run (search -> fetch ->
# reason -> answer) may take before _loop stops with a graceful "took too long". A real
# web-research turn can need a few model calls and fetches, and it STREAMS so the user sees
# progress meanwhile — so this is generous. Checked between steps (a soft budget).
MAX_SECONDS = 300
# Per model call: how long to wait for the model to (keep) producing output. Because the
# call streams, this applies PER SILENCE — the wait for the NEXT token — so it only trips on
# a full stall (a cold model load paging weights in, a very long prompt read), never on a
# slow-but-steady answer. It also bounds the wait for the gateway's lane gate when another
# call holds the model. Headroom for a busy/cold box; a breach now ends cleanly (see _loop's
# httpx.HTTPError handler) instead of crashing the turn. Kept below MAX_SECONDS so one call
# can't blow the whole-turn budget on its own.
MODEL_CALL_TIMEOUT = 180


# Without this, the model defaults to "I'm an LLM, I can't see your files" and
# refuses to call tools. It must know it HAS tools and should use them.
def agent_system() -> str:
    """The agent's system prompt. It says nothing about the date: `run_agent` states the
    date, the weekday and the week ahead under EVERY system prompt, this one included."""
    return (
        "You are Emma's personal assistant. "
        "You have tools to read her files and manage her calendar and reminders. "
        "When a request needs her files, calendar or reminders, CALL the right tool — "
        "do not say you lack access. Use the tool results to answer. "
        "For ANY arithmetic or date calculation — a total, a percentage, a duration, or a "
        "date offset like the day before a date — CALL calculate, shift_date, or days_between "
        "rather than working it out yourself; they are exact and you are not. "
        "For public or current information from the outside world — news, prices, public "
        "facts, how things work — that is NOT in her files or calendar, use web_search (and "
        "web_fetch to read a page in full), and cite the URL."
    )


def _chat(
    messages: list[dict],
    tool_schemas: list[dict],
    think: bool | str = False,
    *,
    lane: gateway.Lane = "foreground",
    turn_id: str | None = None,
) -> Iterator[Event]:
    """One STREAMED model call through the gateway, as a generator. Yields a `delta` Event
    per answer piece — so the answer appears live — then ONE `model_call` Event carrying
    the gateway's record of the call (also when the call fails, just before the error goes
    on to the loop), and RETURNS the assembled assistant `message` (content + any
    tool_calls, with usage on the side). A turn that answers streams its whole reply; a turn
    that calls a tool streams whatever short preamble the model emits (usually nothing)
    before the call. `think` is the run's deliberation level, decided once by the caller
    (run_agent) and applied to every step; `lane` and `turn_id` label the call.

    The contract is uniform: callers do `msg = yield from _chat(...)`. Test doubles are the
    same shape — a generator that streams no deltas and returns the scripted message.
    """
    # Which model answers is read NOW, at every call: Settings can change it between two
    # turns, and a copy taken at import is how that selector once changed nothing.
    model = gateway.primary_model()
    stream = gateway.stream_chat(
        messages,
        model=model,
        purpose="agent_step",
        lane=lane,
        turn_id=turn_id,
        tools=tool_schemas,
        think=think,
        options=sampling_for(model),
        timeout=MODEL_CALL_TIMEOUT,
    )
    try:
        for chunk in stream:
            if chunk.content:
                yield Event("delta", text=chunk.content)  # the answer, as it arrives
    except Exception:
        # A failed call is still one model call: its record joins the turn first.
        yield Event("model_call", data=stream.record)
        raise
    finally:
        stream.close()  # if this generator is dropped mid-answer, the model stops too
    result = stream.result
    yield Event("model_call", data=result.record)
    # The assistant turn in the server's own shape (tool_calls only when present). What the
    # call cost and how it stopped ride on `usage`; the loop pops it before the message
    # re-enters the conversation, so it never reaches the model server.
    msg = dict(result.message)
    msg["usage"] = {
        "input_tokens": result.record["prompt_tokens"] or 0,
        "output_tokens": result.record["output_tokens"] or 0,
        "stop_reason": result.stop_reason,
        "cut_off": result.cut_off,
    }
    return msg


def _execute(name: str, args: dict) -> str:
    """Run one tool, turning any failure into a result string (errors-as-results).
    MCP-backed tools go through the MCP client; the rest call tools.py directly."""
    try:
        if name in mcp_client.MCP_TOOL_NAMES:
            return mcp_client.run(name, args)
        return tools.run_tool(name, args)
    except Exception as e:  # noqa: BLE001 — ANY failure goes back to the model
        return f"Error: {e}"


def _record_call(
    messages: list[dict], name: str, args: dict, result: str, *, ms: int | None = None
) -> Iterator[Event]:
    """Emit the trace events for one tool call and append its result message.
    Shared by the normal loop and the post-approval resume. `ms` is the tool's own
    execution time for the trace (None for a call that was blocked/not run)."""
    yield Event("tool_call", text=name, data={"args": args})
    yield Event("tool_result", text=name, data={"result": result, "ms": ms})
    # The trace keeps the RAW result; the model sees it wrapped as untrusted (layer b).
    messages.append(
        {
            "role": "tool",
            "tool_name": name,
            "content": security.wrap_untrusted(name, result),
        }
    )


def _emit_citations(collected: list) -> Iterator[Event]:
    """One citations event for all retrieval evidence gathered this run (deduped by
    id, first text wins). This makes the agent path record the SAME structured sources
    the chat fact path does — `{ids, texts}`, resolvable to documents the same way.
    Nothing gathered -> nothing emitted. Yielded BEFORE the terminal `done` so the
    chat wrapper, which stops forwarding at `done`, still passes it through."""
    seen: dict[str, str] = {}
    for ev in collected:
        seen.setdefault(ev.id, ev.text)
    if not seen:
        return
    ids, texts = list(seen), list(seen.values())
    data: dict = {"ids": ids, "texts": texts}
    # Step 4 citation contract: resolve each id to a user-facing source record (human
    # name · kind · open-handle · text). Best-effort and additive — `ids`/`texts` stay the
    # contract the GUI already reads; a resolution failure (e.g. no registry in a unit
    # test) just omits the richer records rather than breaking the turn.
    try:
        from assistant.knowledge import citations

        data["citations"] = [vars(c) for c in citations.resolve(ids, texts)]
    except Exception:  # noqa: BLE001, S110 — citation enrichment never fails a turn
        pass  # best-effort: the ids/texts contract still stands without the rich records
    yield Event("citations", text=f"{len(seen)} source(s)", data=data)


def run_agent(
    user_msg: str,
    history: list[dict],
    tool_schemas: list[dict],
    *,
    system: str | None = None,  # None -> agent_system(); the date is added to either
    seed_text: str | None = None,
    seed_evidence: list | None = None,
    think: bool | str = False,
    max_steps: int = MAX_STEPS,
    max_seconds: int = MAX_SECONDS,
    lane: gateway.Lane = "foreground",
    turn_id: str | None = None,
) -> Iterator[Event]:
    # Don't mutate the caller's history; build our own working copy.
    # Lead with the system prompt so the model knows it HAS tools (fixes refusals).
    # `seed_text` pre-loads a knowledge search the router already ran (Step 4): the
    # agent's FIRST model call sees the passages, so the common case answers in one call
    # with no wasted round-trip, and only reaches for a tool when the seed is insufficient.
    # `seed_evidence` pre-fills the run's citations so sources from the seed are cited even
    # if the model never re-searches. Folded into the one user turn (not a second message)
    # so the chat template stays simple — the proven shape of the inline fact path.
    # `lane` says whether someone is waiting on this run (a headless job passes
    # "background"); `turn_id` labels every model call of the run — the turn handler passes
    # the turn's own id, a caller without one gets a fresh id.
    # Whatever the instructions (action, fact or chat), the model is told what day it
    # is, built at call time so it tracks reality or the pinned persona date. Only the
    # action prompt used to say, and without the weekday.
    content = f"{seed_text}\n\nQuestion: {user_msg}" if seed_text else user_msg
    messages = [
        {
            "role": "system",
            "content": f"{system or agent_system()} {clock.date_line()}",
        },
        *history,
        {"role": "user", "content": content},
    ]
    yield from _loop(
        messages,
        tool_schemas,
        think=think,
        seed_evidence=seed_evidence,
        max_steps=max_steps,
        max_seconds=max_seconds,
        lane=lane,
        turn_id=turn_id or uuid.uuid4().hex[:12],
    )


def _loop(
    messages: list[dict],
    tool_schemas: list[dict],
    *,
    tainted: bool = False,
    seed_evidence: list | None = None,
    resume: dict | None = None,
    think: bool | str = False,
    max_steps: int = MAX_STEPS,
    max_seconds: int = MAX_SECONDS,
    lane: gateway.Lane = "foreground",
    turn_id: str | None = None,
) -> Iterator[Event]:
    """The shared loop. Both run_agent and resume_agent drive this. `tainted` is
    seeded by the caller so a run RESUMED after approval stays tainted (it is carried
    in the approval state); a fresh run starts untainted. `max_steps`/`max_seconds`
    are the run's budget — they default to the module ceilings but a caller (e.g. a
    background Job) may pass tighter ones. `lane` and `turn_id` label the run's model
    calls (see run_agent).

    `resume` carries the run state that must survive an approval pause: the repeat-guard
    signatures, the model-call steps already spent, and the cost/token tally so far
    (packed into the approval_request event at the pause, fed back here on resume).
    Without it a resumed run would restart its step budget, forget what it already ran,
    and report only its post-approval cost — under-counting the model calls that led to
    the approval and breaking the honest-cost work (C7/C4). The WALL-CLOCK budget is
    deliberately NOT carried: the human's approval wait is not the agent's running time,
    so `max_seconds` resets per segment."""
    carry = resume or {}
    think = carry.get(
        "think", think
    )  # a resumed run keeps the effort it was decided with
    turn_id = carry.get("turn_id", turn_id)  # ...and stays the same turn
    seen: set[tuple[str, str]] = {tuple(sig) for sig in carry.get("seen", [])}
    allowed = {s["function"]["name"] for s in tool_schemas}  # this run's tool scope
    # Retrieval evidence this run (-> one citations event). Seeded with what the router
    # pre-fetched (Step 4), so a one-call answer from the seed is still cited.
    collected: list = list(seed_evidence or [])
    # has this run read untrusted (stranger-written) content yet?  (may arrive True)
    deadline = time.monotonic() + max_seconds  # resets on resume (see docstring)

    # Observability (Gap 2): the agent reports the same latency/cost shape the chat path
    # does, so A/B/C are equally measurable. model_ms = time in LLM calls, tools_ms =
    # time executing tools, tokens summed across steps. respond folds these into the one
    # turn `timing` event; every terminal exit (incl. an approval pause) carries them, so
    # no segment's cost is ever invisible. Seeded from the pre-pause carry so a resumed
    # run reports CUMULATIVE cost, not just its post-approval segment.
    model_ms = carry.get("model_ms", 0)
    tools_ms = carry.get("tools_ms", 0)
    in_tok = carry.get("in_tok", 0)
    out_tok = carry.get("out_tok", 0)
    steps_before = carry.get("steps", 0)  # model-call steps already spent pre-pause

    def _timing(local_steps: int) -> dict:
        return {
            "model_ms": model_ms,
            "tools_ms": tools_ms,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "steps": steps_before + local_steps,  # cumulative across an approval pause
        }

    # How the most recent model call stopped: the server's stop reason ("stop", "length",
    # ...) and whether the reply was cut off. Every `done` carries them. Nothing in this
    # loop ACTS on them yet — a cut-off answer is still accepted as the answer here.
    stop_reason: str | None = None
    cut_off = False

    def _done(local_steps: int, **more) -> dict:
        """What every terminal `done` carries: the cost so far, and how the last model
        call stopped."""
        return {
            **_timing(local_steps),
            "stop_reason": stop_reason,
            "cut_off": cut_off,
            **more,
        }

    for step in range(max_steps - steps_before):  # continue the ORIGINAL budget
        t_chat = time.perf_counter()
        # `_chat` streams: it yields delta Events (forwarded to the caller so the answer
        # appears live) and returns the assembled message. One uniform contract.
        try:
            msg = yield from _chat(
                messages, tool_schemas, think, lane=lane, turn_id=turn_id
            )
        except gateway.ContextOverflow:
            # What the model would have to read no longer fits its window. The model server
            # used to drop the oldest turns without a word and answer from the rest; the
            # gateway refuses instead, and the turn ends by saying so. Making it fit
            # (clearing old results, summarising) is the context builder's job, not ours.
            model_ms += round((time.perf_counter() - t_chat) * 1000)
            stop_reason, cut_off = "error", False
            yield from _emit_citations(collected)
            yield Event("delta", text=CONTEXT_OVERFLOW_TAIL)
            yield Event(
                "done",
                text=CONTEXT_OVERFLOW_MESSAGE,
                data=_done(
                    step + 1, stopped="context_overflow", error="ContextOverflow"
                ),
            )
            return
        except httpx.HTTPError as exc:
            # The model call timed out or the network dropped (possibly mid-stream). Like the
            # wall-clock / repeat / step-limit stops below, end the run with a graceful `done`
            # instead of letting the exception propagate and crash the turn. The note also
            # rides out as a delta so it shows live and marks any partial answer as cut off.
            model_ms += round((time.perf_counter() - t_chat) * 1000)
            stop_reason, cut_off = "error", False
            yield from _emit_citations(collected)
            yield Event("delta", text=MODEL_BUSY_TAIL)
            yield Event(
                "done",
                text=MODEL_BUSY_MESSAGE,
                data=_done(step + 1, stopped="model_error", error=type(exc).__name__),
            )
            return
        model_ms += round((time.perf_counter() - t_chat) * 1000)
        usage = msg.pop("usage", None)  # strip before it re-enters the conversation
        if usage:
            in_tok += usage["input_tokens"]
            out_tok += usage["output_tokens"]
            stop_reason = usage.get("stop_reason")
            cut_off = bool(usage.get("cut_off"))
        messages.append(msg)  # keep the assistant turn WHOLE (incl. tool_calls)

        calls = msg.get("tool_calls")
        if not calls:  # no tools asked for -> this is the answer
            yield from _emit_citations(collected)
            yield Event("done", text=msg.get("content", ""), data=_done(step + 1))
            return

        for call in calls:
            name = call["function"]["name"]
            args = call["function"]["arguments"]
            signature = (name, json.dumps(args, sort_keys=True))

            # Stop condition: the exact same call already ran -> it's stuck, not progressing.
            if signature in seen:
                yield from _emit_citations(collected)
                yield Event(
                    "done",
                    text="I kept repeating the same step without progress, "
                    "so I stopped. I couldn't complete that.",
                    data=_done(step + 1, stopped="repeat"),
                )
                return
            seen.add(signature)

            # Per-run tool scope (Decision A, least privilege): the model may only call
            # tools this run was granted. The grant IS the schema menu the caller passed
            # — chat gets the full menu, a read-only job its short list. Enforcing
            # membership here, not merely hiding tools from the menu, is what makes the
            # control real: a restricted run cannot execute a tool it was never given,
            # even if the model names one. (B — risk tiers / standing approvals —
            # extends the approval decision below, not this membership gate.)
            if name not in allowed:
                yield from _record_call(
                    messages,
                    name,
                    args,
                    f"Tool '{name}' is not available in this run.",
                )
                continue

            # Host-side policy layer: the single interception point. Checked BEFORE
            # approval so a doomed call is never shown for authorization, and content-
            # blind so it covers ANY outbound tool, including foreign MCP ones.
            blocked = security.check_call(name, args, tainted=tainted)
            if blocked is not None:
                yield from _record_call(messages, name, args, blocked)
                continue

            # Taint guard: a SENSITIVE action on a tainted run (an outbound send to anyone,
            # or a destructive delete) is forced to human approval carrying a loud banner,
            # even if the hard floors would wave it through — the floors reason about
            # recipients, and these are the cases they leave to the human (C9).
            warning = security.taint_warning(name, tainted=tainted)
            if needs_approval(name) or warning is not None:
                yield Event(
                    "approval_request",
                    text=name,
                    data={
                        "args": args,
                        "state": messages,
                        "tainted": tainted,  # carried so a resumed run stays tainted
                        "warnings": [warning] if warning else [],
                        # read-only resolve so an opaque id is legible to the approver;
                        # rides alongside the real args, never replacing them (WYSIWYS)
                        "preview": tools.approval_preview(name, args),
                        # cost so far, so a run that pauses here isn't invisible
                        "timing": _timing(step + 1),
                        # Everything the resumed run needs to continue the SAME run: the
                        # repeat-guard, the cumulative step count, and the cost tally so
                        # far. All JSON-safe (ints + string pairs) so it survives any
                        # surface's hand-off, even a durable one. (Collected citations are
                        # not carried — an action turn rarely cites across a pause, and
                        # leaving them out keeps this bundle trivially serialisable.)
                        "resume": {
                            "seen": [list(sig) for sig in seen],
                            "model_ms": model_ms,
                            "tools_ms": tools_ms,
                            "in_tok": in_tok,
                            "out_tok": out_tok,
                            "steps": steps_before + step + 1,
                            "think": think,  # keep the run's effort across the pause
                            "turn_id": turn_id,  # the resumed half is the same turn
                        },
                    },
                )
                return

            t_tool = time.perf_counter()
            result = _execute(name, args)
            tool_ms = round((time.perf_counter() - t_tool) * 1000)
            tools_ms += tool_ms
            if name in security.UNTRUSTED_READERS:
                tainted = True  # a stranger's words are now in context
            data = getattr(result, "data", None)
            if data and data.get("evidence"):  # lift evidence -> one citations event
                collected.extend(data["evidence"])
            yield from _record_call(messages, name, args, result, ms=tool_ms)

        if time.monotonic() > deadline:  # wall-clock stop
            yield from _emit_citations(collected)
            yield Event(
                "done",
                text="This took too long, so I stopped.",
                data=_done(step + 1, stopped="time"),
            )
            return

    # Fell out of the loop -> hit the step budget without a final answer. The loop ran
    # `max_steps - steps_before` iterations, so this reports a cumulative `max_steps`.
    yield from _emit_citations(collected)
    yield Event(
        "done",
        text="I reached my step limit before finishing.",
        data=_done(max_steps - steps_before, stopped="max_steps"),
    )


def needs_approval(name: str) -> bool:
    # Risk rides on each tool (its read_only_hint annotation); the client reads it.
    return mcp_client.needs_approval(name)


def format_approval(
    name: str,
    args: dict,
    description: str | None = None,
    warnings: list[str] | None = None,
    preview: str | None = None,
) -> str:
    """Render a pending write as the exact payload the user approves (WYSIWYS):
    the REAL argument values, never a paraphrase — this view is the authorization.

    Generic on purpose: it walks whatever args the tool carries, so a tool we never
    wrote (a foreign MCP server's) renders just as faithfully as our own. Long or
    multi-line values (an email body, a file's content) are shown in full on their
    own indented lines so nothing important is hidden; short values sit inline.

    `description` is the tool's own menu description — helpful context, shown as a
    subordinate line. It is tool/server-provided text (untrusted for a foreign
    server), so it never replaces the args: the args remain what is authorized.

    `warnings` are host advisories (e.g. the contact-exfil taint banner). They ride
    at the TOP, above the action, so the human sees the risk before the payload.

    `preview` is a read-only resolve of what the action affects (e.g. the 'date: text'
    behind a reminder id) — it makes an opaque id legible but never replaces the args,
    which remain exactly what is authorized."""
    lines: list[str] = list(warnings or [])
    if lines:
        lines.append("")  # blank line separating the banner from the payload
    lines.append(f"Action: {name}")
    if description:
        lines.append(f"  ({description.strip()})")
    if preview:  # read-only resolve of what the action affects (e.g. which reminder)
        lines.append(f"  target: {preview}")
    for key, value in args.items():
        value = str(value)
        if "\n" in value or len(value) > 60:
            lines.append(f"  {key}:\n{textwrap.indent(value, '    ')}")
        else:
            lines.append(f"  {key}: {value}")
    return "\n".join(lines)


def resume_agent(
    state: list[dict],
    name: str,
    args: dict,
    approved: bool,
    tool_schemas: list[dict],
    *,
    tainted: bool = False,
    resume: dict | None = None,
    lane: gateway.Lane = "foreground",
) -> Iterator[Event]:
    """Continue a run that paused for approval. `state` is the saved messages list;
    `name`/`args` are the write that was waiting (read off the approval_request event).
    `tainted` comes from that same approval event's data, so a run that read untrusted
    content before pausing stays tainted after it resumes (a reset would forget it).

    `resume` is the run-state bundle from that same approval event (repeat-guard,
    cumulative steps, cost tally, the turn id). Threaded into the continued loop so the
    resumed run honours the ORIGINAL step budget, won't repeat a call it already made, and
    reports cumulative — not post-approval-only — cost. None (e.g. a background Inbox
    approval, whose durable row doesn't persist the bundle) just continues with a fresh
    tally. A resume is foreground by default: someone just clicked Approve and is waiting."""
    carry = dict(resume or {})
    # Approve and deny differ only in the result string; both flow through the same
    # record-then-continue path. The approved write is real work this turn did, so time
    # it into the cumulative tools tally (and the trace) rather than leaving it invisible.
    t_write = time.perf_counter()
    result = _execute(name, args) if approved else f"The user declined to run '{name}'."
    write_ms = round((time.perf_counter() - t_write) * 1000)
    carry["tools_ms"] = carry.get("tools_ms", 0) + write_ms
    yield from _record_call(state, name, args, result, ms=write_ms)
    yield from _loop(
        state,
        tool_schemas,
        tainted=tainted,
        resume=carry,
        lane=lane,
        turn_id=uuid.uuid4().hex[:12],  # only used when the bundle carries none
    )
