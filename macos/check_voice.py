"""Offline speech-input regression check for Apple silicon.

Run .venv/bin/python macos/check_voice.py in the checkout, or add
--resources "$HOME/Applications/Splash.app/Contents/Resources" to exercise the
app's embedded interpreter, dependencies and source. Uses only synthetic audio
and cached Parakeet weights. No microphone, chat thread or web server.

The short checks use accelerated replay. Only the long turn is timed in real
time. Output is aggregate JSON, one object per check. Exit 1 means a regression.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from contextlib import chdir
from itertools import cycle
from pathlib import Path

VOICES = ("Rishi", "Samantha", "Daniel", "Karen")
COMMANDS = (
    "No.",
    "Yes.",
    "Stop.",
    "Cancel.",
    "Go back.",
    "Actually, five.",
    "Do not send that email.",
    "Show me my unread emails.",
    "What is on my calendar tomorrow?",
    "Move it to Saturday.",
    "Archive the first two.",
    "Remind me at four, no, five in the afternoon.",
)
LONG_CYCLE = (
    COMMANDS[6],
    COMMANDS[8],
    COMMANDS[9],
    COMMANDS[10],
    COMMANDS[11],
    "I would like to move my Friday reminder to Saturday at nine.",
)
DIGITS = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
)
RATE = 16_000
PACKET_BYTES = 2048  # 64 ms, the same as the composer's two-frame batch


def words(text):
    return [
        DIGITS[int(w)] if w.isdigit() and len(w) == 1 else w
        for w in re.findall("[a-z0-9]+", text.lower().replace("'", ""))
    ]


def synthesize(voice, text, path):
    """Make the same trimmed 48 kHz source for both levels."""
    import numpy as np
    import soundfile
    from scipy.signal import resample_poly

    result = subprocess.run(
        ["/usr/bin/say", "-v", voice, "-o", path, text],
        check=False,
        capture_output=True,
        timeout=30,
    )
    if result.returncode:
        raise SystemExit(f"Could not synthesize the {voice} test voice.")
    samples, rate = soundfile.read(path, dtype="float32")
    samples = resample_poly(samples, 48_000, rate)
    active = np.flatnonzero(np.abs(samples) > 0.03 * np.max(np.abs(samples)))
    if not len(active):
        raise SystemExit(f"Silent sample from {voice}.")
    return samples[active[0] : active[-1] + 1]


def at_level(samples, db):
    import numpy as np
    from scipy.signal import resample_poly

    scaled = samples * 10 ** (db / 20) / np.sqrt(np.mean(samples**2))
    return resample_poly(np.clip(scaled, -1, 1), 1, 3)


def replay(mic, samples, *, timed=False):
    """Keep collecting through the real detector's endpoint, without forced flush."""
    import numpy as np

    padded = np.pad(samples, (RATE, 19_200))
    audio = (padded * 32767).astype("<i2").tobytes()
    began = time.monotonic()
    first = None
    finals = []
    for i in range(0, len(audio), PACKET_BYTES):
        block = audio[i : i + PACKET_BYTES]
        if timed:
            deadline = began + (i + len(block)) / (RATE * 2)
            time.sleep(max(0, deadline - time.monotonic()))
        event = mic.feed(block)
        if timed and event["partial"] and first is None:
            first = round((time.monotonic() - began - 1) * 1000)  # exclude lead-in
        if event["final"]:
            finals.append(event["final"])
    # An unfinished phrase can extend the silence deadline past 1.2 s.
    deadline = time.monotonic() + 30
    while event["pending"] or event["hearing"]:
        if time.monotonic() > deadline:
            raise SystemExit("Timed out waiting for a final voice result.")
        time.sleep(0.002)
        event = mic.feed(bytes(PACKET_BYTES) if event["hearing"] else b"")
        if event["final"]:
            finals.append(event["final"])
    return finals, first


def commands(listener, sources, level):
    mic = listener.Listener("handsfree")
    counts = Counter(
        captured=0,
        exact=0,
        single_exact=0,
        unflagged_misses=0,
        split=0,
        negation_lost=0,
        errors=0,
    )
    reviews = Counter()
    try:
        for voice in VOICES:
            for text in COMMANDS:
                signal = at_level(sources[voice, text], level)
                results, _ = replay(mic, signal)
                if len(results) != 1:
                    counts["split"] += int(len(results) > 1)
                    continue
                result = results[0]
                if result["error"]:
                    counts["errors"] += 1
                    continue
                counts["captured"] += 1
                expected = words(text)
                actual = words(result["text"])
                if result["review"]:
                    reviews[result["review"]] += 1
                if actual == expected:
                    counts["exact"] += 1
                    counts["single_exact"] += int(len(expected) == 1)
                elif not result["review"]:
                    counts["unflagged_misses"] += 1
                if "not" in expected and not {"not", "dont", "never"}.intersection(
                    actual
                ):
                    counts["negation_lost"] += 1
    finally:
        mic.cancel()
    passed = (
        counts["captured"] == 48
        and counts["exact"] >= 45
        and counts["single_exact"] == 16
        and not counts["negation_lost"]
    )
    report(
        "commands",
        dbfs=level,
        total=48,
        single_total=16,
        **counts,
        review_flags=reviews,
        passed=passed,
    )
    return passed


def long_turn(listener, sources):
    import numpy as np

    pieces, expected = [], []
    length = 0
    for text in cycle(LONG_CYCLE):
        signal = at_level(sources["Samantha", text], -24)
        piece = np.pad(signal, (0, 1800))
        pieces.append(piece)
        expected.extend(words(text))
        length += len(piece)
        if length > 1_460_000:  # first whole phrase after 91.25 s, about 94 s
            break
    mic = listener.Listener("handsfree")
    try:
        finals, first = replay(mic, np.concatenate(pieces), timed=True)
    finally:
        mic.cancel()
    final = finals[0] if len(finals) == 1 else {}
    actual = words(final.get("text", ""))
    passed = actual == expected and first is not None and not final.get("error")
    report(
        "continuous",
        duration_s=round(length / RATE, 2),
        turns=len(finals),
        expected_words=len(expected),
        recognized_words=len(actual),
        exact=actual == expected,
        review=final.get("review"),
        first_partial_ms=first,
        endpoint_ms=final.get("endpoint_ms"),
        final_ms=final.get("ms"),
        passed=passed,
    )
    return passed


def report(check, **values):
    print(json.dumps({"check": check, **values}), flush=True)


def run(args, scratch, model):
    from assistant.voice import listener, runtime, stt

    if args.resources and not Path(stt.__file__).resolve().is_relative_to(
        args.resources
    ):
        raise SystemExit("Recognition code was not loaded from the requested app.")
    stt.use(str(model))
    runtime.run(stt._warm_blocking)
    if not stt.streaming_available():
        raise SystemExit("Silero is unavailable. Install the voice dependencies.")
    report(
        "engines", embedded=bool(args.resources), bits=stt.quantization(), silero=True
    )
    sources = {}
    if args.only != "long":
        for voice in VOICES:
            for text in COMMANDS:
                sources[voice, text] = synthesize(
                    voice, text, scratch / f"{len(sources)}.aiff"
                )
    if args.only != "commands":
        for text in LONG_CYCLE:
            if ("Samantha", text) not in sources:
                sources["Samantha", text] = synthesize(
                    "Samantha", text, scratch / f"{len(sources)}.aiff"
                )
    checks = []
    if args.only != "long":
        checks.extend(commands(listener, sources, db) for db in (-20, -32))
    if args.only != "commands":
        checks.append(long_turn(listener, sources))
    return 0 if all(checks) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--resources", type=Path, help="App Contents/Resources directory"
    )
    parser.add_argument(
        "--model-dir", type=Path, help="Offline Parakeet v3 snapshot directory"
    )
    parser.add_argument(
        "--only", choices=["commands", "long"], help="Run one suite only"
    )
    args = parser.parse_args()
    if args.resources:
        args.resources = args.resources.expanduser().resolve()
        python = args.resources / "runtime/bin/python3.13"
        if not python.is_file():
            parser.error("Missing embedded Python in the supplied resources.")
        if not python.samefile(sys.executable):
            os.execv(
                python,
                [str(python), "-IBu", str(Path(__file__).resolve()), *sys.argv[1:]],
            )
    if args.model_dir:
        model = args.model_dir.expanduser().resolve()
    else:
        hub = Path(
            os.environ.get("HF_HUB_CACHE", Path.home() / ".cache/huggingface/hub")
        )
        repo = hub / "models--mlx-community--parakeet-tdt-0.6b-v3"
        ref = repo / "refs/main"
        if not ref.is_file():
            parser.error(
                "Missing cached Parakeet v3. Supply --model-dir for an offline snapshot."
            )
        model = (repo / "snapshots" / ref.read_text().strip()).resolve()
    if not (model / "model.safetensors").is_file():
        parser.error("Missing local Parakeet weights.")
    root = args.resources or Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "src"))
    sys.dont_write_bytecode = True
    with tempfile.TemporaryDirectory(prefix="splash-voice-") as folder:
        scratch = Path(folder)
        tempfile.tempdir = folder
        os.environ.update(
            HF_HUB_OFFLINE="1",
            HF_HUB_DISABLE_TELEMETRY="1",
            ASSISTANT_LOCAL_MODELS_ONLY="1",
            HOME=folder,
            TMPDIR=folder,
            XDG_CACHE_HOME=folder,
            HF_HOME=folder,
            HF_HUB_CACHE=folder,
            TORCH_HOME=folder,
        )
        with chdir(scratch):
            return run(args, scratch, model)


if __name__ == "__main__":
    sys.exit(main())
