"""The video engine (ltx-2-mlx) with the description read in two steps: run with the
engine environment's Python, never imported by the app (`media.jobs`):

    <the engine's python> video_lowpeak.py <the ltx-2-mlx arguments>

The engine loads the text reader (about 7.5 GB) and the connector (about 6.3 GB)
together, then runs one after the other: both in memory at once is the whole peak of a
run. Here the reader runs alone, its output (about 0.4 GB) is kept, the reader is freed,
and only then is the connector loaded and run: the same computation and the same frames,
at about 9 GB in place of 15.6 GB. The installed engine is not edited.
"""

import os
import sys
from pathlib import Path

import mlx.core as mx
from ltx_core_mlx.utils.memory import aggressive_cleanup
from ltx_pipelines_mlx.utils import blocks

_original_load = blocks.PromptEncoder.load
_SKIP = object()  # stands in for a part that must not be loaded by this call


def _load_reader_only(self) -> None:
    """The original load with the connector marked as present: only the reader is
    loaded."""
    if self._text_encoder is not None:
        return
    keep, self._feature_extractor = self._feature_extractor, _SKIP
    try:
        _original_load(self)
    finally:
        self._feature_extractor = keep


def _load_connector_only(self) -> None:
    """The original load with the reader marked as present: only the connector is
    loaded."""
    if self._feature_extractor is not None:
        return
    keep, self._text_encoder = self._text_encoder, _SKIP
    try:
        _original_load(self)
    finally:
        self._text_encoder = keep


def _encode_in_turn(self, prompt: str):
    max_length = int(os.environ.get("LTX2_GEMMA_MAX_LENGTH", "1024"))
    _load_reader_only(self)
    hidden, mask = self._text_encoder.encode_all_layers(prompt, max_length=max_length)
    mx.eval(hidden, mask)
    self._text_encoder = None  # the reader goes before the connector comes
    aggressive_cleanup()
    _load_connector_only(self)
    video, audio = self._feature_extractor(hidden, attention_mask=mask)
    mx.eval(video, audio)
    del hidden
    return video, audio


blocks.PromptEncoder.load = _load_reader_only
blocks.PromptEncoder.encode = _encode_in_turn

from ltx_pipelines_mlx.cli import main

# LTX expects an inline --prompt. Expand a private file only in the Python
# argument list, so the parent never hands prompt text to the OS at exec.
if "-p" not in sys.argv and "--prompt-file" in sys.argv:
    index = sys.argv.index("--prompt-file")
    text = Path(sys.argv[index + 1]).read_text(encoding="utf-8")
    sys.argv[index : index + 2] = ["--prompt=" + text]
sys.argv = ["ltx-2-mlx", *sys.argv[1:]]
main()
