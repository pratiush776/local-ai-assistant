"""Live probe (W2, check c): what does this Ollama version do when a chat prompt is larger
than the window, with and without `truncate: false` / `shift: false`?

RAW on purpose: it sends request shapes the gateway refuses to send (the default truncating
request, a caller-chosen `num_ctx`), so it talks to the model server directly. Filler text
only -- no project or user content. Short: every call is capped at a few output tokens.

    .venv/bin/python experiments/project-9c-gateway/overflow_probe.py [num_ctx]

For each variant it prints the HTTP status, the server's own counters or error body, the
client wall time, and the server-log lines the call produced.
"""

import json
import sys
import time

import httpx

URL = "http://localhost:11434/api/chat"
MODEL = "maternion/spark-x2.6:4b"
LOG = "/opt/homebrew/var/log/ollama.log"
LOG_KEYS = (
    "starting llama-server",
    "truncat",
    "new prompt",
    "exceed",
    "context",
    "prompt eval time",
    "stop processing",
    "[GIN]",
    "level=WARN",
    "level=ERROR",
)
# ~18 tokens per sentence on this tokenizer; the probe reports the measured count anyway.
SENTENCE = "The quarterly report covers revenue, costs, staffing and the product roadmap. "


def log_size() -> int:
    with open(LOG, "rb") as f:
        f.seek(0, 2)
        return f.tell()


def log_since(offset: int) -> list[str]:
    with open(LOG, "rb") as f:
        f.seek(offset)
        text = f.read().decode("utf-8", "replace")
    keep = []
    for line in text.splitlines():
        if any(k in line for k in LOG_KEYS) and "checkpoint" not in line:
            keep.append(line[:260])
    return keep


def conversation(pairs: int) -> list[dict]:
    """A system line, a marked FIRST user message, `pairs` filler exchanges, a question."""
    msgs = [
        {"role": "system", "content": "You are a terse assistant. Code word: ZEBRA-1."},
        {"role": "user", "content": "Remember: my first-message code word is ALPHA-2."},
        {"role": "assistant", "content": "Noted."},
    ]
    for i in range(pairs):
        msgs.append({"role": "user", "content": f"Note {i}: {SENTENCE * 6}"})
        msgs.append({"role": "assistant", "content": f"Got note {i}."})
    msgs.append({"role": "user", "content": "What is my first-message code word?"})
    return msgs


def call(label: str, messages: list[dict], num_ctx: int, *, num_predict=8, **extra):
    payload = {
        "model": MODEL,
        "messages": messages,
        "think": False,
        "stream": False,
        "options": {"num_ctx": num_ctx, "temperature": 0, "num_predict": num_predict},
        **extra,
    }
    before = log_size()
    t0 = time.perf_counter()
    try:
        r = httpx.post(URL, json=payload, timeout=180)
        status, body = r.status_code, r.text
    except httpx.HTTPError as exc:
        status, body = None, f"{type(exc).__name__}: {exc}"
    wall = time.perf_counter() - t0
    print(f"\n== {label}  (extra={extra or '{}'}, num_predict={num_predict})")
    print(f"   http={status} wall={wall:.2f}s")
    try:
        data = json.loads(body)
    except ValueError:
        data = None
    if isinstance(data, dict) and "error" in data:
        print(f"   ERROR BODY: {data['error']!r}")
    elif isinstance(data, dict):
        keys = (
            "done_reason",
            "prompt_eval_count",
            "prompt_eval_cached_count",
            "eval_count",
            "load_duration",
            "prompt_eval_duration",
            "eval_duration",
        )
        print("   " + " ".join(f"{k}={data.get(k)}" for k in keys))
        print(f"   reply: {(data.get('message') or {}).get('content', '')[:120]!r}")
    else:
        print(f"   RAW BODY: {body[:300]!r}")
    time.sleep(0.3)  # let the server flush its log lines
    for line in log_since(before):
        print(f"   log| {line}")
    return status, data


def main() -> None:
    num_ctx = int(sys.argv[1]) if len(sys.argv) > 1 else 2048
    per_pair = 115  # measured below; only used to size the prompts
    over = conversation(int(num_ctx * 1.4 / per_pair))  # ~40% larger than the window
    fits = conversation(int(num_ctx * 0.5 / per_pair))  # about half the window
    near = conversation(int((num_ctx - 150) / per_pair))  # leaves ~100 tokens of room

    call("0. fits (reference: real token count of a half-window prompt)", fits, num_ctx)
    call("1. OVERFLOW, server defaults (no truncate/shift field)", over, num_ctx)
    call("2. OVERFLOW, truncate=false", over, num_ctx, truncate=False)
    call("3. OVERFLOW, truncate=false + shift=false", over, num_ctx, truncate=False, shift=False)
    call("4. OVERFLOW, shift=false only", over, num_ctx, shift=False)
    call(
        "5. near-full prompt, long answer, truncate=false + shift=false",
        near,
        num_ctx,
        num_predict=400,
        truncate=False,
        shift=False,
    )
    call(
        "6. near-full prompt, long answer, truncate=false only (shift default)",
        near,
        num_ctx,
        num_predict=400,
        truncate=False,
    )


if __name__ == "__main__":
    main()
