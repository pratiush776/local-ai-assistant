"""A stand-in for the video engine as Splash runs it: ``<python> <launcher> generate|
extend <the ltx-2-mlx arguments>``. It takes the real engine's arguments, logs its run
(one JSON line to the file ``FAKE_VIDEO_LOG`` names), prints the real engine's phase
lines and its two passes of progress lines (8 steps, then 3), rewritten in place with
``\\r``, and writes the piece: a real MP4 of test pictures and a tone made with ffmpeg
(the frames the real engine writes: the first piece's ``-f``, a next piece the frames it
continued from and 8 for each of its ``--extend-frames``), or, with ``FAKE_VIDEO_PLAIN``
set, a few bytes that start with an ``ftyp`` box.

``FAKE_VIDEO_MODE``: ``fail`` (exits 1 with a traceback), ``oom`` (exits 1 with the
Mac's out-of-memory line), ``hang`` (stops at step 2 of every piece), ``hang-extend``
(stops at step 2 of a next piece). ``FAKE_VIDEO_PAUSE``: seconds between lines.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

launcher, mode, *rest = sys.argv[1:]
parser = argparse.ArgumentParser()
for flag in ("--distilled", "--low-ram"):
    parser.add_argument(flag, action="store_true", required=True)
for flag in ("--model", "--seed", "-o"):
    parser.add_argument(flag, required=True)
prompt = parser.add_mutually_exclusive_group(required=True)
prompt.add_argument("-p")
prompt.add_argument("--prompt-file", type=Path)
if mode == "generate":
    parser.add_argument("--image", nargs=5)
    for flag in ("-H", "-W", "-f", "--frame-rate"):
        parser.add_argument(flag, required=True)
else:
    for flag in ("-v", "--extend-frames"):
        parser.add_argument(flag, required=True)
args = parser.parse_args(rest)
if args.prompt_file:
    assert args.prompt_file.read_text(encoding="utf-8")
if mode == "generate" and args.image:
    from PIL import Image

    path, index, strength, binding, crf = args.image
    assert (index, strength, binding, crf) == ("0", "1.0", "replace", "0")
    with Image.open(path) as frame:
        assert frame.size == (int(args.W), int(args.H))
        assert frame.mode == "RGB" and not frame.getexif()
behaviour = os.environ.get("FAKE_VIDEO_MODE", "")
pause = float(os.environ.get("FAKE_VIDEO_PAUSE", "0.01"))
ffmpeg = shutil.which("ffmpeg")
plain = bool(os.environ.get("FAKE_VIDEO_PLAIN")) or ffmpeg is None


def frames(clip: str) -> int | None:
    """The frames of `clip`, when ffprobe can count them."""
    if plain or shutil.which("ffprobe") is None:
        return None
    counted = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=nb_read_frames,width,height",
            "-of",
            "json",
            clip,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return int(json.loads(counted.stdout)["streams"][0]["nb_read_frames"])


with open(os.environ["FAKE_VIDEO_LOG"], "a") as log:
    log.write(
        json.dumps(
            {
                "argv": sys.argv[1:],
                "pid": os.getpid(),
                "launcher": launcher,
                "offline": os.environ.get("HF_HUB_OFFLINE"),
                "carried": frames(args.v) if mode == "extend" else None,
            }
        )
        + "\n"
    )


def say(line: str, end: str = "\n") -> None:
    sys.stderr.write(line + end)
    sys.stderr.flush()
    time.sleep(pause)


for phase in (
    "Loading text encoder (Gemma)",
    "Encoding prompt",
    "Loading transformer (transformer-distilled-1.1.safetensors)",
):
    say(f"[{phase}] ...")
    say(f"[{phase}] done in 0.1s")
for total in (8, 3):
    say(f"[estimate] denoising: {total} steps x 1 passes = {total} forwards")
    for k in range(total + 1):
        if behaviour in ("hang", "hang-extend" if mode == "extend" else "-") and k == 2:
            while True:
                time.sleep(1)
        say(
            f"\rDenoising: {100 * k // total:3d}%|###  | {k}/{total} [00:01<00:07, "
            " 1.00s/it]",
            end="",
        )
        if k == 1:
            say("\n[estimate] denoising: ~41 s remaining (6.8 s/forward) (refined)")
    say("")
if behaviour == "fail":
    print("Traceback (most recent call last):\nRuntimeError: it broke")
    sys.exit(1)
if behaviour == "oom":
    print(
        "[METAL] Command buffer execution failed: Insufficient Memory "
        "(00000008:kIOGPUCommandBufferCallbackErrorOutOfMemory)"
    )
    sys.exit(1)
say("[Loading decoders (VAE + audio + vocoder)] ...")
say("[Decoding video + audio + muxing] ...")
if plain:
    with open(args.o, "wb") as out:
        out.write(b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * 64)
else:
    if mode == "generate":
        count, rate = int(args.f), int(args.frame_rate)
        size = f"{args.W}x{args.H}"
    else:
        probed = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,r_frame_rate",
                "-of",
                "json",
                args.v,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        stream = json.loads(probed.stdout)["streams"][0]
        rate = int(stream["r_frame_rate"].split("/")[0])
        size = f"{stream['width']}x{stream['height']}"
        count = frames(args.v) + 8 * int(args.extend_frames)
    seconds = count / rate
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size={size}:rate={rate}",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-frames:v",
            str(count),
            "-t",
            f"{seconds:.6f}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            args.o,
        ],
        check=True,
    )
say(f"Saved to: {args.o}")
