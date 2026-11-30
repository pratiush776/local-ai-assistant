"""The model server's own log: what the wire cannot show.

The log is the ground truth for three things: restarts of the model process, how many
prompt tokens were actually read again on each call (the response reports the prompt's
full size; newer servers also report the reused count, older ones only log it), and
truncation. A run reads only the part of the log written while it ran: the file's size
is noted at the start and at the end, and the bytes in between are parsed.

The model server is shared, so that window also holds other clients' requests. The
per-request lines carry no client id; a request is recognised as ours when its prompt
size and its output size both equal what a wire call reported, in order. A request left
over between two of ours is another program's, and marks the call that came after it:
that call waited its turn behind a stranger. Counts that cannot be attributed (restarts,
refused requests) are reported for the whole window and labelled as such.

The log contains bytes that are not UTF-8; it is read as bytes and decoded leniently.
"""

import re
from collections import Counter
from pathlib import Path

DEFAULT_LOG = Path("/opt/homebrew/var/log/ollama.log")

_START = re.compile(
    r"time=(\S+) .*starting llama-server.*sha256-([0-9a-f]{8}).* -c (\d+) "
)
_NEW = re.compile(
    r"task (\d+) \| new prompt, n_ctx_slot = (\d+), n_keep = \d+, task\.n_tokens = (\d+)"
)
_FORCED = re.compile(r"task (\d+) \| forcing full prompt re-processing")
_PROMPT = re.compile(r"task (\d+) \| prompt eval time =\s+([\d.]+) ms /\s+(\d+) tokens")
_OUTPUT = re.compile(r"task (\d+) \|\s+eval time =\s+([\d.]+) ms /\s+(\d+) tokens")
_STOP = re.compile(r"task (\d+) \| stop processing: n_tokens = \d+, truncated = (\d+)")
_TRIMMED = "truncating input prompt"
_TOO_BIG = "exceeds the available context size"


def _forced(record: dict, found: re.Match) -> None:
    record["forced_full_reread"] = True


def _prompt(record: dict, found: re.Match) -> None:
    record["prompt_ms"] = float(found.group(2))
    record["evaluated"] = int(found.group(3))


def _output(record: dict, found: re.Match) -> None:
    record["output_tokens"] = int(found.group(3))


def _stop(record: dict, found: re.Match) -> None:
    record["truncated"] = found.group(2) != "0"


# per-request detail lines: pattern -> what it adds to the request's record
_DETAILS = ((_FORCED, _forced), (_PROMPT, _prompt), (_OUTPUT, _output), (_STOP, _stop))


def mark(path: Path = DEFAULT_LOG) -> int | None:
    """The log's size now, to bracket a run; None when there is no readable log."""
    try:
        return path.stat().st_size
    except OSError:
        return None


def read_window(path: Path, start: int | None, end: int | None) -> dict:
    """Parse what was written to the log between two marks."""
    if start is None or end is None:
        return {"available": False, "reason": f"no readable log at {path}"}
    if end < start:
        return {"available": False, "reason": "the log was rotated during the run"}
    try:
        with path.open("rb") as f:
            f.seek(start)
            text = f.read(end - start).decode("utf-8", "replace")
    except OSError as exc:
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    return {"available": True, "path": str(path), "bytes": end - start, **parse(text)}


def parse(text: str) -> dict:
    """Server starts and per-request records from a stretch of log text."""
    starts: list[dict] = []
    requests: list[dict] = []
    open_tasks: dict[str, dict] = {}
    trimmed = too_big = 0
    for line in text.splitlines():
        if _TRIMMED in line:
            trimmed += 1
        if _TOO_BIG in line:
            too_big += 1
        found = _START.search(line)
        if found:
            starts.append(
                {
                    "at": found.group(1),
                    "model_blob": found.group(2),
                    "window": int(found.group(3)),
                }
            )
            continue
        found = _NEW.search(line)
        if found:
            record = {
                "window": int(found.group(2)),
                "prompt_tokens": int(found.group(3)),
                "evaluated": None,
                "prompt_ms": None,
                "output_tokens": None,
                "forced_full_reread": False,
                "truncated": False,
            }
            open_tasks[found.group(1)] = record
            requests.append(record)
            continue
        # the remaining lines add to a request already opened by its "new prompt" line
        for pattern, apply in _DETAILS:
            found = pattern.search(line)
            if found:
                record = open_tasks.get(found.group(1))
                if record is not None:
                    apply(record, found)
                break
    return {
        "server_starts": starts,
        "requests": requests,
        "input_trimmed_lines": trimmed,
        "refused_too_big_lines": too_big,
    }


def attribute(calls: list[dict], requests: list[dict]) -> int:
    """Attach the log's record to each wire call it belongs to, as `call["log"]`, and
    return how many were matched. A match is the next unclaimed log request whose prompt
    size and output size both equal the call's.

    The log lists requests in the order the server worked on them, and the server works
    on one at a time. So a request that wrote output and sits unclaimed between one match
    and the next came from another program and ran in between: the call matched after it
    waited for it, or found the prompt it could have reused replaced. That call's record
    counts them as `after_others`. Pass every call the run made, or a call of ours that is
    missing here (one cut off before it reported its sizes, say) is read as theirs."""
    position = 0
    matched = 0
    for call in sorted(calls, key=lambda c: c["seq"]):
        prompt, output = call.get("prompt_eval_count"), call.get("eval_count")
        if prompt is None or output is None:
            continue
        for index in range(position, len(requests)):
            request = requests[index]
            if (
                request["prompt_tokens"] == prompt
                and request["output_tokens"] == output
            ):
                call["log"] = {
                    "evaluated": request["evaluated"],
                    "prompt_ms": request["prompt_ms"],
                    "forced_full_reread": request["forced_full_reread"],
                    "truncated": request["truncated"],
                    # an embedding request writes no output and uses another process
                    "after_others": sum(
                        r["output_tokens"] is not None for r in requests[position:index]
                    ),
                }
                position = index + 1
                matched += 1
                break
    return matched


def summarise(window: dict, calls: list[dict]) -> dict:
    """The run-health figures the log provides. `ours` are requests matched to a wire
    call; everything else is counted over the whole window (all clients)."""
    if not window.get("available"):
        return window
    ours = [c["log"] for c in calls if c.get("log")]
    starts = window["server_starts"]
    return {
        "available": True,
        "path": window["path"],
        "bytes_read": window["bytes"],
        "server_starts_all_clients": len(starts),
        # keyed "<first 8 characters of the model file's hash>@<window size>": the log
        # names a model by its file, and the embedding model starts are in here too
        "server_starts_by_model_and_window": dict(
            sorted(Counter(f"{s['model_blob']}@{s['window']}" for s in starts).items())
        ),
        "requests_all_clients": len(window["requests"]),
        "requests_matched_to_this_run": len(ours),
        "ours_forced_full_reread": sum(r["forced_full_reread"] for r in ours),
        "ours_truncated": sum(r["truncated"] for r in ours),
        # other programs' requests that ran between two of ours, and how many of our
        # calls came right after one
        "others_between_ours": sum(r.get("after_others", 0) for r in ours),
        "ours_after_others": sum(r.get("after_others", 0) > 0 for r in ours),
        "truncated_all_clients": sum(r["truncated"] for r in window["requests"]),
        "input_trimmed_lines_all_clients": window["input_trimmed_lines"],
        "refused_too_big_lines_all_clients": window["refused_too_big_lines"],
    }
