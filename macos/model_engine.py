"""Put the model engine Splash runs into `engine/`: llama.cpp's own build for Apple
silicon, one pinned release, checked before it is unpacked. Only the server, the
libraries it is linked to and the license are kept.

    python macos/model_engine.py

Nothing happens when the pinned release is already there. `build.py` calls it, and a
checkout needs it once before Splash can answer."""

import hashlib
import io
import shutil
import tarfile
import tempfile
from pathlib import Path
from urllib.request import urlopen

FOLDER = Path(__file__).resolve().parents[1] / "engine"
RELEASE = "b13597"
SHA256 = "3bbd1c19990ab24a46a4b1642ccaf8cb4aacd15b8ec00cf941d77dc30fb7d2d9"
URL = (
    f"https://github.com/ggml-org/llama.cpp/releases/download/{RELEASE}/"
    f"llama-{RELEASE}-bin-macos-arm64.tar.gz"
)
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
    """The folder with the pinned release's files, downloaded when they are not there."""
    pin = folder / "RELEASE"
    if pin.is_file() and pin.read_text() == RELEASE:
        return folder
    with urlopen(URL, timeout=60) as response:
        archive = response.read()
    found = hashlib.sha256(archive).hexdigest()
    if found != SHA256:
        raise SystemExit(f"The engine's download is not the pinned one: {found}")
    with tempfile.TemporaryDirectory(prefix=".engine-", dir=folder.parent) as temp:
        new = Path(temp) / "engine"
        new.mkdir()
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            for name in FILES:
                # a library's short name is a link in the archive: its bytes are kept
                with tar.extractfile(f"llama-{RELEASE}/{name}") as source:
                    (new / name).write_bytes(source.read())
        (new / "llama-server").chmod(0o755)
        (new / "RELEASE").write_text(RELEASE)
        shutil.rmtree(folder, ignore_errors=True)
        new.rename(folder)
    return folder


if __name__ == "__main__":
    print("The model engine is in", fetch())
