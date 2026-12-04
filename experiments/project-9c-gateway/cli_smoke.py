"""Drive the real CLI chat for one turn, end to end, on the live model (W2 smoke check).

It feeds the CLI one message and `/quit`, exactly as a person would type them, and then
reports what the gateway did around that turn:

  * start-up selected "keep loaded" and warmed the model on a background thread;
  * every request of the turn carried `keep_alive: -1` (the server's `expires_at` says so);
  * the turn's model calls share one turn id, and the trace record has `model_calls`;
  * leaving the chat released the model (nothing loaded afterwards).

    .venv/bin/python experiments/project-9c-gateway/cli_smoke.py

Run from the worktree root. Writes only under ./data (traces), like the CLI itself.
"""

import atexit
import builtins
import json
from pathlib import Path

import httpx

import assistant
from assistant.models import gateway

records: list[dict] = []
gateway.add_listener(records.append)


def loaded() -> list[dict]:
    return httpx.get(f"{gateway.server_url()}/api/ps", timeout=5).json()["models"]


def report_after_exit() -> None:
    # Registered BEFORE the CLI registers the gateway's release, so it runs AFTER it.
    names = [m["name"] for m in loaded()]
    released = [r for r in records if r["purpose"] == "release"]
    print(f"\n[smoke] after exit: release calls={len(released)} loaded now={names}")


atexit.register(report_after_exit)

script = iter(["Say hello in five words.", "/quit"])
during: dict = {}


def typed(prompt: str = "") -> str:
    line = next(script)
    if line == "/quit":  # the turn is over: look at the server before leaving
        during["ps"] = loaded()
    print(f"{prompt}{line}")
    return line


builtins.input = typed
assistant.chat()

print("\n[smoke] per-call records of the session:")
for r in records:
    print(
        f"   {r['purpose']:12} lane={r['lane']:10} turn={r['turn_id']} "
        f"stop={r['stop_reason']} first_token_ms={r['first_token_ms']} "
        f"load_ms={r['load_ms']} read_ms={r['read_ms']} total_ms={r['total_ms']}"
    )
for m in during.get("ps", []):
    print(f"[smoke] during the session: {m['name']} expires_at={m['expires_at']}")

trace_files = sorted(Path("data/traces").glob("????-??-??.jsonl"))
turn = json.loads(trace_files[-1].read_text().splitlines()[-1])
calls = turn["model_calls"]
print(
    f"[smoke] trace record: turn_id={turn['turn_id']} label={turn['label']} "
    f"model={turn['model']} model_calls={len(calls)} "
    f"stop_reason={turn['tokens'].get('stop_reason')} cut_off={turn['tokens'].get('cut_off')}"
)
turn_ids = {r["turn_id"] for r in records if r["turn_id"]}
print(f"[smoke] turn ids on the session's calls: {turn_ids}")
