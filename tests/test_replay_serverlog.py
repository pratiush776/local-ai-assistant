"""The model server log reader on a synthetic stretch of log in the server's own format:
starts, per-request token counts, truncation, and matching requests to wire calls when
another client's requests are mixed in. No model, no real log."""

from assistant.evals.replay import serverlog

START = (
    'time=2026-11-29T21:11:27.100-05:00 level=INFO source=llama_server.go:436 msg="starting '
    'llama-server" cmd="/opt/ollama/llama-server --model /models/blobs/sha256-{blob}aebb47ac '
    '--port 56275 --host 127.0.0.1 -c {window} -np 1 --flash-attn on"'
)


def request(
    task: int, window: int, prompt: int, read: int, out: int, **flags
) -> list[str]:
    """The lines the model server writes for one request."""
    slot = f"id  0 | task {task} |"
    truncated = 1 if flags.get("truncated") else 0
    forced = f"slot   operator(): {slot} forcing full prompt re-processing due to lack of cache data"
    return [
        f"slot launch_slot_: {slot} processing task, is_child = 0",
        f"slot   operator(): {slot} new prompt, n_ctx_slot = {window}, n_keep = 4, task.n_tokens = {prompt}",
        *([forced] if flags.get("forced") else []),
        f"slot   operator(): {slot} cached n_tokens = {prompt - read}, memory_seq_rm [9, end)",
        f"slot print_timing: {slot} prompt eval time =    {read * 2.2:.2f} ms / {read:5d} tokens (    2.20 ms per token)",
        f"slot print_timing: {slot}        eval time =     {out * 28.0:.2f} ms / {out:5d} tokens (   28.00 ms per token)",
        f"slot      release: {slot} stop processing: n_tokens = {prompt + out}, truncated = {truncated}",
        '[GIN] 2026/11/29 - 21:11:41 | 200 |  8.980630541s |       127.0.0.1 | POST     "/api/chat"',
    ]


TOO_BIG = "srv    send_error: task id = 19, error: request (9001 tokens) exceeds the available context size (8192 tokens), try increasing it"
TRIMMED = 'time=2026-11-23T20:57:54.245-05:00 level=WARN source=llama_server.go:1 msg="truncating input prompt" limit=2050 prompt=8258 keep=4 new=2050'
LOG = "\n".join(
    [
        START.format(blob="91cb2811", window=8192),
        *request(0, 8192, prompt=526, read=526, out=1),  # ours: the router
        *request(7, 8192, prompt=1444, read=1435, out=20),  # ours: first answer call
        *request(3, 16384, prompt=91, read=82, out=11),  # another client
        START.format(blob="970aa74c", window=2048),  # the embedding model
        *request(11, 8192, prompt=6500, read=6490, out=40, forced=True),  # ours
        *request(15, 8192, prompt=8172, read=6604, out=20, truncated=True),  # ours
        TOO_BIG,
        TRIMMED,
        "bytes that are not text: \udcff\udcfe",
    ]
)


def test_starts_and_requests_are_read_from_the_log_text():
    parsed = serverlog.parse(LOG)
    assert parsed["server_starts"] == [
        {
            "at": "2026-11-29T21:11:27.100-05:00",
            "model_blob": "91cb2811",
            "window": 8192,
        },
        {
            "at": "2026-11-29T21:11:27.100-05:00",
            "model_blob": "970aa74c",
            "window": 2048,
        },
    ]
    assert [r["prompt_tokens"] for r in parsed["requests"]] == [
        526,
        1444,
        91,
        6500,
        8172,
    ]
    first_answer = parsed["requests"][1]
    assert first_answer == {
        "window": 8192,
        "prompt_tokens": 1444,
        "evaluated": 1435,  # read again; the other 9 were reused
        "prompt_ms": 3157.0,
        "output_tokens": 20,
        "forced_full_reread": False,
        "truncated": False,
    }
    assert [r["forced_full_reread"] for r in parsed["requests"]] == [False] * 3 + [
        True,
        False,
    ]
    assert [r["truncated"] for r in parsed["requests"]] == [False] * 4 + [True]
    assert parsed["input_trimmed_lines"] == 1 and parsed["refused_too_big_lines"] == 1


def wire(seq: int, prompt, out) -> dict:
    return {"seq": seq, "prompt_eval_count": prompt, "eval_count": out}


def test_requests_are_matched_to_wire_calls_past_another_clients():
    requests = serverlog.parse(LOG)["requests"]
    calls = [
        wire(4, 8172, 20),
        wire(1, 526, 1),
        wire(2, 1444, 20),
        wire(3, 6500, 40),
        wire(5, None, None),  # an embedding call: nothing to match on
        wire(6, 4000, 7),  # not in the log (still running, or lost)
    ]
    assert serverlog.attribute(calls, requests) == 4
    by_seq = {c["seq"]: c.get("log") for c in calls}
    assert by_seq[1]["evaluated"] == 526 and by_seq[2]["evaluated"] == 1435
    assert by_seq[3] == {
        "evaluated": 6490,
        "prompt_ms": 14278.0,
        "forced_full_reread": True,
        "truncated": False,
        "after_others": 1,  # the other client's request ran just before this one
    }
    assert by_seq[4]["truncated"] is True
    assert [by_seq[seq]["after_others"] for seq in (1, 2, 4)] == [0, 0, 0]
    assert by_seq[5] is None and by_seq[6] is None


def embedding(task: int, tokens: int) -> list[str]:
    """The lines for one embedding request: it reads its text and writes nothing."""
    slot = f"id  0 | task {task} |"
    return [
        f"slot launch_slot_: {slot} processing task, is_child = 0",
        f"slot   operator(): {slot} new prompt, n_ctx_slot = 2048, n_keep = 0, task.n_tokens = {tokens}",
        f"slot   operator(): {slot} cached n_tokens = 0, memory_seq_rm [0, end)",
        f"slot      release: {slot} stop processing: n_tokens = {tokens}, truncated = 0",
        '[GIN] 2026/11/29 - 21:11:41 | 200 |     8.57675ms |       127.0.0.1 | POST     "/api/embed"',
    ]


def test_a_call_that_ran_behind_another_programs_requests_is_marked():
    """The server works on one request at a time and logs them in that order, so what
    sits unclaimed between two of ours ran in between: our next call waited for it."""
    log = "\n".join(
        [
            *request(0, 8192, prompt=526, read=526, out=1),  # ours
            *embedding(1, 12),  # an embedding: another process, nobody queues for it
            *request(2, 8192, prompt=1444, read=1435, out=20),  # ours
            *request(4, 8192, prompt=300, read=300, out=90),  # another program
            *request(6, 8192, prompt=310, read=10, out=45),  # another program
            *request(8, 8192, prompt=2100, read=2100, out=30),  # ours, behind both
            *request(10, 8192, prompt=2400, read=300, out=12),  # ours
            *request(12, 8192, prompt=77, read=77, out=5),  # theirs, after our last
        ]
    )
    window = {"available": True, "path": "x", "bytes": 1, **serverlog.parse(log)}
    calls = [wire(1, 526, 1), wire(2, 1444, 20), wire(3, 2100, 30), wire(4, 2400, 12)]
    assert serverlog.attribute(calls, window["requests"]) == 4
    assert [c["log"]["after_others"] for c in calls] == [0, 0, 2, 0]
    summary = serverlog.summarise(window, calls)
    assert summary["others_between_ours"] == 2 and summary["ours_after_others"] == 1


def test_a_call_of_ours_left_out_is_read_as_another_programs():
    """Why the suite hands over every call the tap saw, not only the turns' calls."""
    log = "\n".join(
        [
            *request(0, 8192, prompt=526, read=526, out=1),
            *request(2, 8192, prompt=40, read=40, out=1),  # ours too: a warm-up
            *request(4, 8192, prompt=1444, read=1435, out=20),
        ]
    )
    requests = serverlog.parse(log)["requests"]
    turn_calls = [wire(1, 526, 1), wire(3, 1444, 20)]
    serverlog.attribute(turn_calls, requests)
    assert [c["log"]["after_others"] for c in turn_calls] == [0, 1]
    every_call = [wire(1, 526, 1), wire(2, 40, 1), wire(3, 1444, 20)]
    serverlog.attribute(every_call, requests)
    assert [c["log"]["after_others"] for c in every_call] == [0, 0, 0]


def test_a_log_request_is_claimed_once_and_in_order():
    twice = "\n".join([*request(0, 8192, 400, 391, 1), *request(2, 8192, 400, 9, 1)])
    requests = serverlog.parse(twice)["requests"]
    calls = [wire(1, 400, 1), wire(2, 400, 1), wire(3, 400, 1)]
    assert serverlog.attribute(calls, requests) == 2
    assert [c.get("log", {}).get("evaluated") for c in calls] == [391, 9, None]


def test_only_the_part_written_during_the_run_is_read(tmp_path):
    path = tmp_path / "server.log"
    before = "\n".join(request(1, 8192, 999, 999, 9)) + "\n"
    path.write_bytes(before.encode() + b"\xff\xfe not utf-8 \n")
    start = serverlog.mark(path)
    with path.open("ab") as f:
        f.write(("\n".join(request(2, 8192, 1444, 1435, 20)) + "\n").encode())
    end = serverlog.mark(path)
    with path.open("ab") as f:
        f.write(("\n".join(request(3, 8192, 777, 777, 7)) + "\n").encode())

    window = serverlog.read_window(path, start, end)
    assert window["available"] is True and window["bytes"] == end - start
    assert [r["prompt_tokens"] for r in window["requests"]] == [1444]
    # the whole file, undecodable bytes included, still parses
    assert len(serverlog.read_window(path, 0, serverlog.mark(path))["requests"]) == 3


def test_a_missing_or_rotated_log_is_reported_not_raised(tmp_path):
    assert serverlog.mark(tmp_path / "none.log") is None
    missing = serverlog.read_window(tmp_path / "none.log", None, None)
    assert missing["available"] is False and "no readable log" in missing["reason"]
    rotated = serverlog.read_window(tmp_path / "none.log", 500, 20)
    assert rotated == {
        "available": False,
        "reason": "the log was rotated during the run",
    }
    assert serverlog.summarise(missing, []) == missing


def test_the_summary_separates_this_run_from_everything_in_the_window(tmp_path):
    path = tmp_path / "server.log"
    path.write_text(LOG, encoding="utf-8", errors="surrogateescape")
    window = serverlog.read_window(path, 0, serverlog.mark(path))
    calls = [wire(1, 526, 1), wire(2, 1444, 20), wire(3, 6500, 40), wire(4, 8172, 20)]
    serverlog.attribute(calls, window["requests"])
    summary = serverlog.summarise(window, calls)
    assert summary["server_starts_all_clients"] == 2
    assert summary["server_starts_by_model_and_window"] == {
        "91cb2811@8192": 1,
        "970aa74c@2048": 1,
    }
    assert summary["requests_all_clients"] == 5
    assert summary["requests_matched_to_this_run"] == 4
    assert summary["ours_forced_full_reread"] == 1 and summary["ours_truncated"] == 1
    assert summary["truncated_all_clients"] == 1
    assert summary["refused_too_big_lines_all_clients"] == 1
