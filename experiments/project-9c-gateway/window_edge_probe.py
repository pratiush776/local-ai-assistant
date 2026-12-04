"""Live probe (W2, check c, part 2): what happens at the window's edge?

  A. an oversized prompt on a STREAMING request with truncate=false + shift=false
     (the shape the agent loop uses): is it an HTTP error before any chunk?
  B. a prompt that fits but leaves little room, asked for a long answer, with
     truncate=false + shift=false: does generation stop with done_reason=length?
  C. the same with the server's default shift (true), for the report.

RAW on purpose (it sends shapes the gateway refuses). Filler text only.

    .venv/bin/python experiments/project-9c-gateway/window_edge_probe.py [num_ctx]
"""

import json
import sys
import time

import httpx
from overflow_probe import MODEL, SENTENCE, URL, log_since, log_size

STORY = "Now ignore brevity: write a 400-word story about a lighthouse keeper."


def conversation(pairs: int, question: str) -> list[dict]:
    msgs = [{"role": "system", "content": "You are a helpful assistant."}]
    for i in range(pairs):
        msgs.append({"role": "user", "content": f"Note {i}: {SENTENCE * 6}"})
        msgs.append({"role": "assistant", "content": f"Got note {i}."})
    msgs.append({"role": "user", "content": question})
    return msgs


def stream_call(label, messages, num_ctx, *, num_predict, **extra):
    payload = {
        "model": MODEL,
        "messages": messages,
        "think": False,
        "stream": True,
        "options": {"num_ctx": num_ctx, "temperature": 0, "num_predict": num_predict},
        **extra,
    }
    before = log_size()
    t0 = time.perf_counter()
    chunks, text, last, status, err = 0, [], {}, None, None
    try:
        with httpx.stream("POST", URL, json=payload, timeout=180) as r:
            status = r.status_code
            if status != 200:
                err = r.read().decode("utf-8", "replace")
            else:
                for line in r.iter_lines():
                    if not line:
                        continue
                    chunks += 1
                    ch = json.loads(line)
                    if "error" in ch:
                        err = f"IN-STREAM ERROR CHUNK: {ch['error']!r}"
                    text.append((ch.get("message") or {}).get("content") or "")
                    if ch.get("done"):
                        last = ch
    except httpx.HTTPError as exc:
        err = f"{type(exc).__name__}: {exc}"
    wall = time.perf_counter() - t0
    print(f"\n== {label}  (extra={extra or '{}'}, num_predict={num_predict})")
    print(f"   http={status} chunks={chunks} wall={wall:.2f}s")
    if err:
        print(f"   ERROR: {err[:400]}")
    if last:
        keys = (
            "done_reason",
            "prompt_eval_count",
            "prompt_eval_cached_count",
            "eval_count",
        )
        print("   " + " ".join(f"{k}={last.get(k)}" for k in keys))
        total = (last.get("prompt_eval_count") or 0) + (last.get("eval_count") or 0)
        print(f"   prompt+output tokens = {total} of window {num_ctx}")
    print(f"   reply tail: {''.join(text)[-90:]!r}")
    time.sleep(0.3)
    for line in log_since(before):
        if "llama_" in line or "common_" in line:
            continue  # model-load chatter
        print(f"   log| {line}")


def main() -> None:
    num_ctx = int(sys.argv[1]) if len(sys.argv) > 1 else 2048
    per_pair = 115
    over = conversation(int(num_ctx * 1.4 / per_pair), "Summarise the notes.")
    near = conversation(int((num_ctx - 200) / per_pair), STORY)
    strict = {"truncate": False, "shift": False}
    stream_call("A. OVERFLOW, streaming, strict", over, num_ctx, num_predict=8, **strict)
    stream_call("B. little room, long answer, strict", near, num_ctx, num_predict=600, **strict)
    stream_call(
        "C. little room, long answer, truncate=false, shift default",
        near,
        num_ctx,
        num_predict=600,
        truncate=False,
    )


if __name__ == "__main__":
    main()
