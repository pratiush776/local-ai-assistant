"""Live checks for the model gateway (W2), acceptance a-e. Every model call here goes
through `assistant.models.gateway` — the thing under test — and the model server's own log
is read back as the evidence. Filler text only: no project or user content is sent.

Run from the repository (or worktree) root, on a quiet model server:

    .venv/bin/python experiments/project-9c-gateway/live_checks.py            # e a d b c
    .venv/bin/python experiments/project-9c-gateway/live_checks.py a b       # chosen checks
    .venv/bin/python experiments/project-9c-gateway/live_checks.py judge     # the eval judge

  e  first-token time of the first request after a cold start, without and with warm()
  a  warm, agent-style stream with tools, a distiller-style structured call, a plain stream,
     an embedding, the two classifiers, a thinking stream: no model start and one window,
     from the server log
  d  the model's memory at the 16k allocation, from /api/ps
  b  cancel during the silent prompt-reading phase and mid-generation: how long until the
     server is free again, with the batch size the server chose
  c  what the gateway does with a prompt larger than the window
  judge  one short call to the eval judge (a different engine), then unload it

`e` unloads and reloads the model twice; nothing else changes how it is loaded. The script
never restarts the model server and never unloads the model at the end.
"""

import importlib
import json
import re
import sys
import threading
import time
import uuid

import httpx

from assistant.models import gateway

LOG = "/opt/homebrew/var/log/ollama.log"
MODEL = gateway.default_model()
SENTENCE = "The quarterly report covers revenue, costs, staffing and the product roadmap. "

records: list[dict] = []
gateway.add_listener(records.append)


# ------------------------------ the server's log ------------------------------


def log_mark() -> int:
    with open(LOG, "rb") as f:
        f.seek(0, 2)
        return f.tell()


def log_since(mark: int) -> list[str]:
    time.sleep(0.4)  # let the server flush
    with open(LOG, "rb") as f:
        f.seek(mark)
        return f.read().decode("utf-8", "replace").splitlines()


START = re.compile(r"time=(\S+) .*starting llama-server.* -c (\d+) .*? -b (\d+)")


def model_starts(lines: list[str]) -> list[str]:
    """Each start of the CHAT model in `lines`, as 'time window batch shift'."""
    found = []
    for line in lines:
        m = START.search(line)
        if m and "--embedding" not in line:
            shift = "shift-on" if "--context-shift" in line else "shift-off"
            found.append(f"{m.group(1)} -c {m.group(2)} -b {m.group(3)} {shift}")
    return found


def batch_in_force() -> str:
    """The batch size the server chose the last time it started the chat model."""
    with open(LOG, "rb") as f:
        f.seek(max(0, log_mark() - 3_000_000))
        starts = model_starts(f.read().decode("utf-8", "replace").splitlines())
    return starts[-1] if starts else "unknown"


def evidence(lines: list[str], *needles: str) -> None:
    for line in lines:
        if any(n in line for n in needles):
            print(f"      log| {line.strip()[:230]}")


def show(record: dict) -> None:
    keys = (
        "purpose lane model window prompt_tokens cached_tokens output_tokens stop_reason "
        "queue_ms load_ms read_ms write_ms first_token_ms first_content_ms total_ms "
        "window_fill cut_off error"
    ).split()
    print("      rec| " + " ".join(f"{k}={record[k]}" for k in keys))


def loaded() -> list[dict]:
    """/api/ps — the one request here that is not the gateway's (the app never needs it)."""
    return httpx.get(f"{gateway.server_url()}/api/ps", timeout=5).json()["models"]


def wait_unloaded(seconds: float = 20) -> None:
    give_up = time.monotonic() + seconds
    while any(m["name"] == MODEL for m in loaded()):
        if time.monotonic() > give_up:
            raise SystemExit("the model did not unload")
        time.sleep(0.25)


# ------------------------------ prompts (filler only) ------------------------------


def agent_messages(question: str) -> tuple[list[dict], list[dict]]:
    """What the agent loop sends on a first turn: its real instructions and tool menu."""
    loop = importlib.import_module("assistant.agent.loop")
    mcp_client = importlib.import_module("assistant.mcp.client")
    messages = [
        {"role": "system", "content": loop.agent_system("2024-05-15")},
        {"role": "user", "content": question},
    ]
    return messages, mcp_client.SCHEMAS


def long_conversation(tokens: int) -> list[dict]:
    """About `tokens` tokens of filler turns, opened with a nonce so nothing is reused."""
    messages = [{"role": "system", "content": f"Session {uuid.uuid4().hex}. Be brief."}]
    for i in range(int(tokens / 115)):
        messages.append({"role": "user", "content": f"Note {i}: {SENTENCE * 6}"})
        messages.append({"role": "assistant", "content": f"Got note {i}."})
    messages.append({"role": "user", "content": "How many notes did I give you?"})
    return messages


def tiny() -> dict:
    """A request that costs almost nothing: used to see when the server is free."""
    prompt = f"Reply with the single word OK. ({uuid.uuid4().hex[:6]})"
    return gateway.chat(
        [{"role": "user", "content": prompt}],
        purpose="eval",
        options={"temperature": 0, "num_predict": 2},
        timeout=60,
    ).record


# ---------------------------------- the checks ----------------------------------


def check_e() -> None:
    print("\n== e. first-token time of the first request after a cold start")
    messages, tools = agent_messages("What reminders do I have for tomorrow?")

    def first_request(label: str) -> None:
        mark = log_mark()
        stream = gateway.stream_chat(
            messages, purpose="agent_step", tools=tools, options={"num_predict": 48}
        )
        for _ in stream:
            pass
        r = stream.record
        print(
            f"   {label}: first_token_ms={r['first_token_ms']} (load_ms={r['load_ms']} "
            f"read_ms={r['read_ms']} prompt_tokens={r['prompt_tokens']} "
            f"cached={r['cached_tokens']})"
        )
        for start in model_starts(log_since(mark)):
            print(f"      log| model started during this request: {start}")

    gateway.warm()  # so this process owns the model and release() will unload it
    gateway.release()
    wait_unloaded()
    print("   model unloaded (cold).")
    first_request("WITHOUT warm-up")

    gateway.release()
    wait_unloaded()
    print("   model unloaded (cold) again.")
    mark, t0 = log_mark(), time.perf_counter()
    gateway.warm()
    print(
        f"   warm() took {round((time.perf_counter() - t0) * 1000)} ms "
        f"(its record: load_ms={records[-1]['load_ms']} stop={records[-1]['stop_reason']})"
    )
    for start in model_starts(log_since(mark)):
        print(f"      log| model started by warm(): {start}")
    first_request("WITH warm-up   ")


def check_a() -> None:
    print("\n== a. mixed run: no model start, one window")
    distiller = importlib.import_module("assistant.conversations.distiller")
    local = importlib.import_module("assistant.models.local")
    rag = importlib.import_module("assistant.knowledge.rag")
    decide = importlib.import_module("assistant.router.decide")
    deliberation = importlib.import_module("assistant.deliberation")

    before_warm = log_mark()
    gateway.warm()
    for start in model_starts(log_since(before_warm)):
        print(f"   (warm() itself started the model: {start})")
    mark, first = log_mark(), len(records)

    messages, tools = agent_messages("What reminders do I have for tomorrow?")
    stream = gateway.stream_chat(
        messages, purpose="agent_step", tools=tools, options={"num_predict": 96}
    )
    for _ in stream:
        pass
    called = [c["function"]["name"] for c in stream.result.message.get("tool_calls", [])]
    print(f"   1 agent-style stream with tools -> tool calls: {called}")

    transcript = (
        "user: I moved my standing desk next to the window last weekend.\n"
        "assistant: Nice, more daylight should help.\n"
        "user: Also, I now drink green tea instead of coffee in the mornings."
    )
    report = local.structured_output(
        distiller.DISTILL_MODEL,
        [
            {"role": "system", "content": distiller.DISTILL_SYSTEM},
            {"role": "user", "content": f"<transcript>\n{transcript}\n</transcript>"},
        ],
        distiller.DISTILL_SCHEMA,
        distiller.Distillation.model_validate,
        tool_name="report_distillation",
        description="Report the durable takeaways and an optional reference write-up.",
        purpose="distill",
        lane="background",
        num_predict=400,
        attempts=1,
    )
    print(f"   2 distiller-style structured call -> {len(report.takeaways)} takeaway(s)")

    stream = gateway.stream_chat(
        [{"role": "user", "content": "Name three primary colours."}],
        purpose="agent_step",
        options={"num_predict": 40},
    )
    text = "".join(chunk.content for chunk in stream)
    print(f"   3 plain stream -> {len(text)} characters")

    vectors = rag.embed(["a standing desk by the window"], "search_query")
    print(f"   4 embedding -> shape {vectors.shape}")

    scores = decide.label_scores("Set a reminder for the dentist tomorrow at 9am.")
    print(f"   5 router (one token, logprobs) -> {dict(scores)}")
    effort = deliberation._difficulty("How many meetings do I have today?")
    print(f"   6 effort classifier (one token, logprobs) -> {effort}")

    stream = gateway.stream_chat(
        [{"role": "user", "content": "What is 17 + 26? Answer with the number."}],
        purpose="agent_step",
        think="low",
        options={"num_predict": 160},
    )
    thought = sum(len(chunk.thinking) for chunk in stream)
    print(
        f"   7 stream with think=low -> {thought} characters of thinking, then "
        f"{stream.result.content.strip()!r}"
    )

    for record in records[first:]:
        show(record)
    lines = log_since(mark)
    starts = model_starts(lines)
    # The server's task lines do not name the model, only its slot size. Each loaded
    # model has its own (different) window, so the slot size tells them apart.
    owner = {str(m.get("context_length")): m["name"] for m in loaded()}
    windows = sorted(set(re.findall(r"new prompt, n_ctx_slot = (\d+)", "\n".join(lines))))
    seen = [f"{w} ({owner.get(w, 'unknown model')})" for w in windows]
    killed = sum("llama-server terminated" in line for line in lines)
    print(f"   server log for the sequence: chat-model starts={starts or 'NONE'}")
    print(f"   server log for the sequence: slot sizes seen={seen}")
    print(f"   server log for the sequence: 'llama-server terminated' lines={killed}")


def check_d() -> None:
    print("\n== d. memory at the gateway's allocation (/api/ps)")
    for m in loaded():
        print(
            f"   {m['name']}: size={m['size'] / 1048576:.0f} MiB "
            f"context_length={m.get('context_length')} expires_at={m.get('expires_at')}"
        )
    print(f"   chat model was last started as: {batch_in_force()}")


def check_b() -> None:
    print("\n== b. cancel latency (cancel -> the server is free again)")
    print(f"   batch size in force: {batch_in_force()}")
    base = []
    for _ in range(3):
        gateway.chat(  # an unrelated prompt first, so `tiny` starts from a cache miss
            long_conversation(300), purpose="eval", options={"num_predict": 1}
        )
        base.append(tiny()["first_token_ms"])
    baseline = sorted(base)[1]
    print(f"   baseline: a tiny request's first token on a free server: {base} ms")

    def measure(label: str, stream: gateway.ChatStream, cancel_when) -> None:
        mark = log_mark()
        got: list[float] = []
        reader = threading.Thread(
            target=lambda: [got.append(time.perf_counter()) for _ in stream], daemon=True
        )
        t_start = time.perf_counter()
        reader.start()
        cancel_when(got)
        t_cancel = time.perf_counter()
        stream.cancel()
        reader.join(30)
        returned_ms = round((time.perf_counter() - t_cancel) * 1000)
        t_tiny = time.perf_counter()
        after = tiny()
        first_token_after_cancel = round(
            (t_tiny - t_cancel) * 1000 + after["queue_ms"] + after["first_token_ms"]
        )
        busy_ms = first_token_after_cancel - baseline
        r = stream.record
        print(
            f"   {label}: cancelled {round((t_cancel - t_start) * 1000)} ms in, after "
            f"{len(got)} chunk(s); caller got control back in {returned_ms} ms "
            f"(stop_reason={r['stop_reason']}, error={r['error']})"
        )
        print(
            f"      next tiny request's first token {first_token_after_cancel} ms after "
            f"the cancel; baseline {baseline} ms -> server busy ~{max(busy_ms, 0)} ms "
            f"after cancel   [{batch_in_force().split(' ', 1)[1]}]"
        )
        evidence(
            log_since(mark),
            "new prompt",
            "prompt processing, n_tokens",
            "prompt eval time",
            "       eval time",
            "stop processing",
            "cancel",
            "[GIN]",
        )

    for delay in (0.9, 1.5, 2.2):  # different points within a batch
        stream = gateway.stream_chat(
            long_conversation(5600), purpose="eval", options={"num_predict": 64}
        )
        measure(f"reading (cancel after {delay}s)", stream, lambda _g, d=delay: time.sleep(d))

    def after_chunks(n: int):
        def wait(got: list[float]) -> None:
            give_up = time.monotonic() + 60
            while len(got) < n and time.monotonic() < give_up:
                time.sleep(0.002)

        return wait

    for n in (15, 30, 45):
        stream = gateway.stream_chat(
            [{"role": "user", "content": "Write a 300-word story about a lighthouse."}],
            purpose="eval",
            options={"num_predict": 400},
        )
        measure(f"writing (cancel after {n} chunks)", stream, after_chunks(n))


def check_c() -> None:
    print("\n== c. a prompt larger than the window, through the gateway")
    agent = importlib.import_module("assistant.agent")
    mark, t0 = log_mark(), time.perf_counter()
    try:
        gateway.chat(long_conversation(18500), purpose="eval", options={"num_predict": 8})
        print("   !! the call returned: the prompt was NOT refused")
    except gateway.ContextOverflow as exc:
        ms = round((time.perf_counter() - t0) * 1000)
        print(f"   gateway.chat raised ContextOverflow in {ms} ms: {exc}")
        print(f"   prompt_tokens={exc.prompt_tokens} window={exc.window}")
    show(records[-1])

    huge = "Please summarise these notes. " + SENTENCE * 1300
    events = list(agent.run_agent(huge, [], []))
    done = events[-1]
    print(f"   agent loop: done.data={done.data}")
    print(f"   agent loop: user sees: {done.text!r}")
    lines = log_since(mark)
    evidence(lines, "send_error", "exceeds", "[GIN]")
    print(f"   chat-model starts caused: {model_starts(lines) or 'NONE'}")


def check_judge() -> None:
    print("\n== judge. the eval judge (a different engine) through the gateway")
    judge = importlib.import_module("assistant.evals.judge")
    mark, t0 = log_mark(), time.perf_counter()
    try:
        verdict = judge.judge_one("What is two plus two?", "4", "It is four.")
        print(f"   judge_one -> {verdict} in {time.perf_counter() - t0:.1f}s")
        show(records[-1])
    except Exception as exc:  # noqa: BLE001 — report whatever the engine says
        print(f"   !! judge call failed: {type(exc).__name__}: {exc}")
    for m in loaded():
        print(f"   loaded: {m['name']} size={m['size'] / 1048576:.0f} MiB")
    evidence(log_since(mark), "level=WARN", "level=ERROR", "[GIN]")
    gateway.release()  # this process loaded only the judge: unload it again
    print("   judge released.")


CHECKS = {
    "e": check_e,
    "a": check_a,
    "d": check_d,
    "b": check_b,
    "c": check_c,
    "judge": check_judge,
}

if __name__ == "__main__":
    chosen = sys.argv[1:] or ["e", "a", "d", "b", "c"]
    print(f"gateway window={gateway.DEFAULT_WINDOW} server={gateway.server_url()}")
    print(f"loaded before: {json.dumps([m['name'] for m in loaded()])}")
    for name in chosen:
        CHECKS[name]()
