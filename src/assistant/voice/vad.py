"""Local voice activity detection. Shared CPU weights, separate state per microphone."""

import os
from functools import cache
from importlib import metadata

import numpy as np

RATE = 16_000
FRAME = 512  # Silero's 32 ms input at 16 kHz


@cache
def _weights():
    import onnxruntime as ort

    # Load the bundled weights directly. Importing silero_vad also imports Torch
    # and torchaudio, neither of which is involved in this CPU inference path.
    path = metadata.distribution("silero-vad").locate_file(
        "silero_vad/data/silero_vad.onnx"
    )
    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.inter_op_num_threads = options.intra_op_num_threads = 1
    return ort.InferenceSession(path, options, providers=["CPUExecutionProvider"])


def enabled() -> bool:
    return os.environ.get("SPLASH_VAD", "silero") != "legacy"


class Silero:
    """The recurrent state and lookbehind never outlive their input stream."""

    def __init__(self):
        if not enabled():
            raise RuntimeError("Legacy detector selected")
        self.model = _weights()
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.window = np.zeros((1, 64 + FRAME), dtype=np.float32)
        self.rate = np.array(RATE, dtype=np.int64)

    def __call__(self, frame: bytes) -> float:
        self.window[0, 64:] = np.frombuffer(frame, dtype="<i2") / 32768.0
        result, self.state = self.model.run(
            None,
            {"input": self.window, "state": self.state, "sr": self.rate},
        )
        self.window[0, :64] = self.window[0, -64:]
        return result.item()
