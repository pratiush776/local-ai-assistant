"""Optional English voice. Only the fixed Alba preset can be selected at runtime.

Voice by Alba MacKenna, CC BY 4.0, via https://huggingface.co/kyutai/tts-voices
The three pins match Pocket TTS 4.0.1 English. No voice cloning weights or
user-provided reference audio. The desktop app never fetches a model.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice-cpu")

VOICE = "pocket-alba"
_REPO = "kyutai/pocket-tts-without-voice-cloning"
_ENGLISH = "a7056f505a4a8ca72d8b5fb1440071d6f1a35739"
_FILES = {
    "model.safetensors": _ENGLISH,
    "tokenizer.json": "00eac05ed3d16bdc3f6b5d598874019c34a89214",
    "embeddings/alba.safetensors": _ENGLISH,
}


def assets(*, prepare=False) -> list[Path]:
    from huggingface_hub import hf_hub_download

    return [
        Path(
            hf_hub_download(
                _REPO,
                "languages/english/" + name,
                revision=revision,
                local_files_only=not prepare,
                token=False,
            )
        )
        for name, revision in _FILES.items()
    ]


def installed() -> bool:
    import os
    from importlib.util import find_spec

    if os.getenv("SPLASH_POCKET") == "off" or not find_spec("pocket_tts"):
        return False
    try:
        return all(path.is_file() for path in assets())
    except (OSError, ValueError):
        return False


def _load():
    import tempfile

    import pocket_tts
    import torch
    import yaml

    weights, tokenizer, preset = assets()
    cfg = yaml.safe_load(
        (Path(pocket_tts.__file__).parent / "config/english.yaml").read_text()
    )
    # Use local paths exclusively, including when the host can access the network.
    cfg["weights_path"] = cfg["weights_path_without_voice_cloning"] = str(weights)
    cfg["flow_lm"]["lookup_table"]["tokenizer_path"] = str(tokenizer)
    torch.set_num_threads(1)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "english.yaml"
        path.write_text(yaml.safe_dump(cfg))
        model = pocket_tts.TTSModel.load_model(config=path)
    model.has_voice_cloning = False
    return model, model.get_state_for_audio_prompt(preset)


def _phrases(text: str, tokenizer):
    """Stay inside Pocket's 50-token window, including terminal punctuation."""
    import re

    if len(text) < 2 or len(tokenizer(text)[0]) <= 46:
        yield text
        return
    # Prefer a natural pause near the middle, then a word boundary.
    middle = len(text) // 2
    spaces = [m.start() for m in re.finditer(r"\s+", text)]
    pauses = [
        i for i in spaces if text[i - 1] in ",;:" and abs(middle - i) <= len(text) // 4
    ]
    cut = min(pauses or spaces, key=lambda i: abs(i - middle), default=middle)
    yield from _phrases(text[:cut].rstrip(), tokenizer)
    yield from _phrases(text[cut:].lstrip(), tokenizer)


def stream(text: str):
    import re
    from threading import Event

    import numpy as np

    global _loaded
    text = re.sub(r"<[^>]*>", "", text).strip()
    if not text:
        return
    if _loaded is None:
        _loaded = _load()
    model, state = _loaded
    stopped = Event()
    try:
        # Pocket splits on punctuation. Keep even an unpunctuated passage
        # within a comfortable phrase length without discarding the rest.
        for part in _phrases(text, model.flow_lm.conditioner.tokenizer):
            for frame in model.generate_audio_stream(state, part, stop=stopped):
                yield (
                    model.sample_rate,
                    (np.clip(frame.detach().numpy(), -1, 1) * 32767).astype("<i2"),
                )
    finally:
        stopped.set()


def release():
    global _loaded
    _loaded = None


_loaded = None
