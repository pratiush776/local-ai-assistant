"""The blob store seam (K0.2): the original bytes of every ingested file, kept
content-addressed so wipe + re-ingest never needs the user to re-upload, and the
whole-doc fallback has something to feed back.

Content-addressed = the key IS the sha256 of the bytes. Identical content -> same key
(dedupe for free, and the same key in every environment -> portable). `put` is
idempotent; `path` materialises a real local file (Docling needs a path), which the
local impl satisfies directly and an object-store impl would satisfy by downloading
to a temp file.

Local disk now (`data/blobs/<sha>.<ext>`); an S3/GCS impl satisfies the same Protocol
later — swapping is a config change, never a refactor (the retrieval-backend pattern).
Files only — a pasted text blob is small and stored inline elsewhere, not here.
"""

import hashlib
from pathlib import Path
from typing import Protocol, runtime_checkable

BLOB_DIR = Path("data/blobs")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@runtime_checkable
class BlobStore(Protocol):
    def put(self, data: bytes, *, ext: str = "") -> str:
        """Store bytes; return their content key (sha256). Idempotent."""
        ...

    def get(self, key: str) -> bytes:
        """The stored bytes for a key."""
        ...

    def path(self, key: str) -> Path:
        """A real local file path for the bytes (Docling needs one)."""
        ...

    def exists(self, key: str) -> bool: ...

    def delete(self, key: str) -> bool:
        """Remove the bytes stored under a key. False when there were none."""
        ...


class LocalBlobStore:
    """Disk-backed, content-addressed: `<root>/<sha>.<ext>`."""

    def __init__(self, root: Path = BLOB_DIR) -> None:
        self.root = root

    def _file(self, key: str, ext: str = "") -> Path:
        # the extension is carried in the filename so Docling sees the right type;
        # the key (sha) is what makes it unique and addressable.
        existing = (
            next(self.root.glob(f"{key}.*"), None) if self.root.exists() else None
        )
        if existing is not None:
            return existing
        return self.root / (f"{key}{ext}" if ext else key)

    def put(self, data: bytes, *, ext: str = "") -> str:
        key = sha256_bytes(data)
        self.root.mkdir(parents=True, exist_ok=True)
        dest = self._file(key, ext)
        if not dest.exists():  # idempotent: identical bytes are written once
            dest.write_bytes(data)
        return key

    def get(self, key: str) -> bytes:
        return self.path(key).read_bytes()

    def path(self, key: str) -> Path:
        f = self._file(key)
        if not f.exists():
            raise FileNotFoundError(f"no blob for key {key}")
        return f

    def exists(self, key: str) -> bool:
        return self.root.exists() and next(self.root.glob(f"{key}.*"), None) is not None

    def delete(self, key: str) -> bool:
        """Unlink the key's file (whatever its extension)."""
        files = (
            [f for f in self.root.glob(f"{key}*") if f.name.partition(".")[0] == key]
            if self.root.exists()
            else []
        )
        for f in files:
            f.unlink()
        return bool(files)


# The process-wide default store (local disk). Swap the binding for an object store.
store: BlobStore = LocalBlobStore()
