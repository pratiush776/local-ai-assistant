"""One MLX worker thread shared by speech-in (STT) and speech-out (TTS), plus the fp32
flag both engines need set before their first MLX matmul.

MLX is not safe to drive from several threads, so every MLX call — loading a model,
transcribing a clip, synthesizing a sentence — runs on this single thread. Sharing ONE
thread (rather than one per model) also means a transcription can cut in right after the
sentence currently being synthesized, which is what makes a spoken interruption feel
immediate.
"""

import os

# Libra's codec head needs exact fp32. MLX reads this once, before its first matmul, so it
# must be set before either engine touches MLX. It lives here — which both engines import —
# so a host that loads speech-in first is as safe as one that loads speech-out first. (It
# used to sit in the TTS module alone, which only worked because the GUI imported TTS first.)
os.environ.setdefault("MLX_ENABLE_TF32", "0")

from concurrent.futures import ThreadPoolExecutor

pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mlx")


class NotLoaded(RuntimeError):
    """An engine was used while it is not loaded: only `lifecycle.load` loads them."""


def run(fn, *args, **kwargs):
    """Run `fn` on the shared MLX worker and block for its result — the only safe way to
    touch MLX from another thread."""
    return pool.submit(fn, *args, **kwargs).result()
