"""Put what Splash runs its models with into `engine/`: llama.cpp's own build for Apple
silicon and the small model that turns a text into numbers. Both are pinned and checked.
Of the engine only the server, the libraries it is linked to and its license are kept.

    python macos/model_engine.py

Nothing happens when both are already there. `build.py` calls it, and a checkout needs
it once before Splash can answer."""

import hashlib
import io
import shutil
import tarfile
import tempfile
from pathlib import Path
from urllib.request import urlopen

FOLDER = Path(__file__).resolve().parents[1] / "engine"
RELEASE = "b13597"
ENGINE_URL = (
    f"https://github.com/ggml-org/llama.cpp/releases/download/{RELEASE}/"
    f"llama-{RELEASE}-bin-macos-arm64.tar.gz"
)
ENGINE_SHA256 = "3bbd1c19990ab24a46a4b1642ccaf8cb4aacd15b8ec00cf941d77dc30fb7d2d9"
# Apache-2.0; the same numbers Splash's saved vectors were made with
EMBEDDING = "nomic-embed-text-v1.5.f16.gguf"
EMBEDDING_URL = f"https://huggingface.co/nomic-ai/nomic-embed-text-v1.5-GGUF/resolve/main/{EMBEDDING}"
EMBEDDING_SHA256 = "f7af6f66802f4df86eda10fe9bbcfc75c39562bed48ef6ace719a251cf1c2fdb"
LIBRARIES = (
    "llama-server-impl",
    "llama-common.1",
    "mtmd.1",
    "llama.1",
    "ggml.1",
    "ggml-cpu.1",
    "ggml-blas.1",
    "ggml-metal.1",
    "ggml-rpc.1",
    "ggml-base.1",
)
FILES = ("LICENSE", "llama-server", *(f"lib{name}.dylib" for name in LIBRARIES))


def fetch(folder: Path = FOLDER) -> Path:
    """The folder with the pinned engine and embedding model, downloaded when they are
    not there."""
    pin = folder / "PINNED"
    pinned = f"{ENGINE_SHA256}\n{EMBEDDING_SHA256}\n"
    if pin.is_file() and pin.read_text() == pinned:
        return folder
    archive = _download(ENGINE_URL, ENGINE_SHA256)
    embedding = _download(EMBEDDING_URL, EMBEDDING_SHA256)
    with tempfile.TemporaryDirectory(prefix=".engine-", dir=folder.parent) as temp:
        new = Path(temp) / "engine"
        new.mkdir()
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            for name in FILES:
                # a library's short name is a link in the archive: its bytes are kept
                with tar.extractfile(f"llama-{RELEASE}/{name}") as source:
                    (new / name).write_bytes(source.read())
        (new / "llama-server").chmod(0o755)
        (new / EMBEDDING).write_bytes(embedding)
        (new / "PINNED").write_text(pinned)
        shutil.rmtree(folder, ignore_errors=True)
        new.rename(folder)
    return folder


def _download(url: str, sha256: str) -> bytes:
    with urlopen(url, timeout=60) as response:
        content = response.read()
    found = hashlib.sha256(content).hexdigest()
    if found != sha256:
        raise SystemExit(f"{url} is not the pinned file: {found}")
    return content


if __name__ == "__main__":
    print("The model engine is in", fetch())
