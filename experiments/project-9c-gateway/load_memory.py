"""What the model server itself logged about memory each time it started the chat model.

Read-only: it parses /opt/homebrew/var/log/ollama.log. For every start of the chat model
it prints the flags the server chose (window, batch size, load mode, context shift) next
to the memory breakdown the server printed for that load, so the footprint at one window
can be compared across the batch sizes the server picks by itself.

    .venv/bin/python experiments/project-9c-gateway/load_memory.py [how_many]
"""

import re
import sys

LOG = "/opt/homebrew/var/log/ollama.log"
START = re.compile(r"time=(\S+) .*starting llama-server.*--offline (.*?)--log-verbosity")
TAIL = re.compile(r"--flash-attn on (.*?)\"")
GPU = re.compile(r"MTL0 \(.*?\) \|\s*\d+ = \d+ \+ \(\s*(\d+) =\s*(\d+) \+\s*(\d+) \+\s*(\d+)\)")
HOST = re.compile(r"- Host\s*\|\s*(\d+) =")


def main() -> None:
    how_many = int(sys.argv[1]) if len(sys.argv) > 1 else 14
    rows, current = [], None
    with open(LOG, "rb") as f:
        for raw in f:
            line = raw.decode("utf-8", "replace")
            start = START.search(line)
            if start:
                tail = TAIL.search(line)
                flags = f"{start.group(2).strip()} {tail.group(1).strip() if tail else ''}"
                current = None
                if "--embedding" not in line and "91cb2811" in line:
                    current = {"at": start.group(1)[:19], "flags": flags}
                    rows.append(current)
                continue
            if current is None or "memory breakdown" in line and "total" in line:
                continue
            gpu = GPU.search(line)
            if gpu and "gpu" not in current:
                current["gpu"] = tuple(int(x) for x in gpu.groups())
            host = HOST.search(line)
            if host and "host" not in current:
                current["host"] = int(host.group(1))
    print("start time           flags -> GPU self = model + context + compute | host (MiB)")
    for row in rows[-how_many:]:
        gpu = row.get("gpu")
        shown = f"{gpu[0]} = {gpu[1]} + {gpu[2]} + {gpu[3]}" if gpu else "?"
        print(f"{row['at']}  {row['flags']:62} -> {shown} | {row.get('host', '?')}")


if __name__ == "__main__":
    main()
