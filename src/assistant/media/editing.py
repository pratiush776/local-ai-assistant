"""Local picture edits. Bind each source to its chat, id and original bytes.
MFLUX reads private, oriented PNG copies and an instruction file for each run.
"""

import hashlib
import io
import json
import math
import os
from collections.abc import Sequence
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageOps

from assistant import machine, picture_ops
from assistant.conversations import attachments
from assistant.conversations.attachments import Region

MAX_IMAGES = 4
UNAVAILABLE = (
    "This change needs a complete local image editing model. "
    "You can still crop, rotate or adjust a picture."
)
MISSING = "One of the pictures is missing or has changed. Please attach it again."
INVALID = "Choose a still JPEG, PNG or WebP picture up to 24 megapixels and 8192 pixels per side."
TURBO_CODE = Path(__file__).parent / "engine" / "turbo_edit.py"
TURBO_UNAVAILABLE = 78  # engine/turbo_edit.py, before denoising only

# The published Omni 8-step adapter and the two Q4 edit shards containing
# all its transformer blocks. Other Qwen exports can have identical layer
# names and still be incompatible. Unknown exports keep the native schedule.
_OMNI = (
    (671148320, "77e8863bed85e7baebd31e242810a708e11071674e42b7c21b0ff9c88cd94b43"),
    (2076394384, "c37f608db1fe04677fc97fca35a2d8afc41ade62b5dd9245de4c0e90b6a63708"),
    (1868761536, "66ce513f9b73a56c7f08e12a385daff1182788f84a2d233d196d8dc964d8ef3f"),
)


class TurboUnavailable(Exception):
    """The adapter failed to initialize before drawing began."""


@lru_cache(maxsize=12)
def _sha256(path: Path, size: int, modified: int, inode: int) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _compatible(edit: machine.Edit, *, verify: bool) -> bool:
    """Check sizes for discovery. Stream the hashes once on the worker, never
    on the request thread. A replacement invalidates the cached digest."""
    python = edit.command.with_name("python")
    if not (edit.turbo_lora and python.is_file() and os.access(python, os.X_OK)):
        return False
    folder = edit.model / "transformer"
    files = edit.turbo_lora, folder / "0.safetensors", folder / "1.safetensors"
    try:
        for path, (size, digest) in zip(files, _OMNI, strict=True):
            stat = path.stat()
            if not path.is_file() or stat.st_size != size:
                return False
            if verify and _sha256(path, size, stat.st_mtime_ns, stat.st_ino) != digest:
                return False
    except OSError:
        return False
    return TURBO_CODE.is_file()


def native(edit: machine.Edit) -> machine.Edit:
    """Drop only the auto-selected adapter. Preserve source, model and seed."""
    return replace(edit, steps=40, turbo_lora=None)


def settings(
    engine: machine.Pictures | None, *, verify: bool = False
) -> machine.Edit | None:
    """An explicit configuration wins over a standard installation next to MFLUX."""
    if engine is None:
        return None
    if engine.edit is not None:
        return engine.edit
    if engine.command.name != "mflux-generate-qwen-2.1":
        return None
    command = engine.command.with_name("mflux-generate-qwen-2.1-edit")
    model = engine.model.parent / "qwen-image-2.1-edit-q4"
    base = machine.Edit(command, model, "qwen-image-2.1", 40, ("--low-ram",))
    normal = engine.qualities["normal"]
    if (
        engine.base_model == base.base_model
        and engine.schedule == "plain_shift.PlainShift"
        and normal.steps == 8
        and model.is_dir()
    ):
        accelerated = replace(base, steps=8, turbo_lora=engine.model / normal.addon)
        if _compatible(accelerated, verify=verify):
            return accelerated
    # A separate, standalone Turbo checkpoint has its own scheduler.
    turbo = engine.model.parent / "qwen-image-2.1-turbo-edit-q4"
    if turbo.is_dir():
        standalone = machine.Edit(command, turbo, "qwen-image-2.1-turbo", 8, base.flags)
        if ready(standalone):
            return standalone
    if model.is_dir():
        return base
    return None


@lru_cache(maxsize=32)
def _visual(path: Path, size: int, modified: int) -> bool:
    """Read only a safetensors header, never the tensor data or a model in memory.
    Size and modification time make a replaced shard invalidate the cache."""
    with path.open("rb") as stream:
        length = int.from_bytes(stream.read(8), "little")
        if not 0 < length < min(size - 8, 16_000_000):
            return False
        header = json.loads(stream.read(length))
    return isinstance(header, dict) and any(
        key.removeprefix("model.").startswith("visual.") for key in header
    )


@lru_cache(maxsize=16)
def _shards(path: Path, size: int, modified: int) -> frozenset[str]:
    """Cache the file list, never the result of looking for a missing file."""
    if size > 16_000_000:
        return frozenset()
    index = json.loads(path.read_bytes())
    weights = index.get("weight_map") if isinstance(index, dict) else None
    if not isinstance(weights, dict) or not all(
        isinstance(v, str) for v in weights.values()
    ):
        return frozenset()
    return frozenset(weights.values())


def ready(edit: machine.Edit | None) -> bool:
    """A text-to-image export alone lacks visual weights and cannot edit."""
    if not edit or not edit.command.is_file() or not os.access(edit.command, os.X_OK):
        return False
    root = edit.model
    processor = root / "processor"
    if not (processor / "tokenizer.json").is_file() or not any(
        (processor / name).is_file()
        for name in ("preprocessor_config.json", "processor_config.json")
    ):
        return False
    try:
        for name in ("transformer", "vae", "text_encoder"):
            folder = root / name
            if not (folder / "config.json").is_file():
                return False
            files = {
                file.name
                for file in folder.glob("*.safetensors")
                if file.is_file() and file.stat().st_size > 8
            }
            if not files:
                return False
            for index in folder.glob("*.safetensors.index.json"):
                stat = index.stat()
                shards = _shards(index, stat.st_size, stat.st_mtime_ns)
                if not shards or not shards.issubset(files):
                    return False
        for file in (root / "text_encoder").glob("*.safetensors"):
            stat = file.stat()
            if _visual(file, stat.st_size, stat.st_mtime_ns):
                return True
    except (OSError, ValueError):
        return False
    return False


def _open(data: bytes) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP"))
        try:
            picture_ops.check_size(*image.size)
            if getattr(image, "is_animated", False):
                raise ValueError(INVALID)
        except ValueError:
            image.close()
            raise
        return image
    except (OSError, SyntaxError, Image.DecompressionBombError):
        raise ValueError(INVALID) from None


def source(thread_id: str, source_id: str, db_path: Path) -> bytes:
    try:
        data, media_type = attachments.read(thread_id, source_id, db_path=db_path)
    except LookupError:
        raise ValueError(MISSING) from None
    if media_type not in attachments.ACCEPTED:
        raise ValueError(INVALID)
    return data


def source_hashes(
    thread_id: str, source_ids: Sequence[str], *, db_path: Path
) -> tuple[str, ...]:
    if (
        not 1 <= len(source_ids) <= MAX_IMAGES
        or not all(attachments.is_id(key) for key in source_ids)
        or len(set(source_ids)) != len(source_ids)
    ):
        raise ValueError("Choose one to four different pictures in this chat.")
    hashes = []
    for key in source_ids:
        data = source(thread_id, key, db_path)
        with _open(data):
            hashes.append(hashlib.sha256(data).hexdigest())
    return tuple(hashes)


def checked(thread_id: str, source_id: str, digest: str, db_path: Path) -> bytes:
    data = source(thread_id, source_id, db_path)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(MISSING)
    return data


def video_frame(data: bytes, path: Path, width: int, height: int) -> tuple[int, int]:
    """LTX crops inputs that differ from its frame. Fit the complete upright picture
    onto an RGB canvas with the same orientation and no source metadata."""
    with _open(data) as image:
        ImageOps.exif_transpose(image, in_place=True)
        if image.width == image.height:
            width = height = min(width, height)
        elif (image.width < image.height) != (width < height):
            width, height = height, width
        scale = min(width / image.width, height / image.height)
        size = max(1, round(image.width * scale)), max(1, round(image.height * scale))
        still = image.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
        frame = Image.new("RGB", (width, height), (24, 24, 24))
        origin = ((width - still.width) // 2, (height - still.height) // 2)
        frame.paste(still, origin, still.getchannel("A"))
        frame.save(path, format="PNG")
        return frame.size


def _mask(size: tuple[int, int], region: Region) -> Image.Image:
    width, height = size
    x0, y0, x1, y1 = region
    box = (
        int(x0 * width),
        int(y0 * height),
        math.ceil(x1 * width),
        math.ceil(y1 * height),
    )
    mask = Image.new("L", size, 0)
    mask.paste(255, box)
    return mask


def prepare(
    edit: machine.Edit,
    folder: Path,
    inputs: Sequence[bytes],
    region: Region | None,
    description: str,
    seed: int,
    resolution: int,
) -> list[str]:
    """The output must follow the first image. MFLUX defaults to the last."""
    paths = []
    for n, data in enumerate(inputs):
        path = folder / f"input-{n}.png"
        with _open(data) as image:
            ImageOps.exif_transpose(image, in_place=True)
            ratio = image.width / image.height
            if not 1 / 10 <= ratio <= 10:
                raise ValueError("Crop this panorama before editing it.")
            if n == 0:
                width = max(1, round(math.sqrt(ratio) * resolution / 32)) * 32
                height = max(1, round(resolution / math.sqrt(ratio) / 32)) * 32
            # MFLUX loads every reference before resizing. Bound its peak memory
            # for full-size camera photos. Compositing still uses the source bytes.
            image.thumbnail((resolution * 3, resolution * 3), Image.Resampling.LANCZOS)
            clean = image.convert("RGBA")
            clean.info.clear()
            clean.save(path)
        paths.append(str(path))
    prompt = folder / "instruction.txt"
    prompt.write_text(description, encoding="utf-8")
    command = [
        str(edit.command),
        "--model",
        str(edit.model),
        "--base-model",
        edit.base_model,
        *edit.flags,
        "--prompt-file",
        str(prompt),
        "--image-paths",
        *paths,
        "--steps",
        str(edit.steps),
        "--seed",
        str(seed),
        "--output-resolution",
        str(resolution),
        "--width",
        str(width),
        "--height",
        str(height),
        "--output",
        str(folder / "final.png"),
    ]
    if region is not None:
        mask_path = folder / "mask.png"
        _mask((width, height), region).save(mask_path)
        command += ["--mask-image", str(mask_path)]
    if edit.turbo_lora is not None:
        command[:1] = [str(edit.command.with_name("python")), "-IBu", str(TURBO_CODE)]
        command += ["--lora", str(edit.turbo_lora), "1.0", "--no-bake-lora"]
    return command


def finish(original: bytes, rendered: bytes, region: Region | None) -> bytes:
    """Return an oriented copy. Composite the original a second time at its exact
    size so that resizing and diffusion cannot disturb pixels outside the mask."""
    with _open(original) as source_image, _open(rendered) as result:
        ImageOps.exif_transpose(source_image, in_place=True)
        edited = result.convert("RGBA").resize(
            source_image.size, Image.Resampling.LANCZOS
        )
        if region is not None:
            edited = Image.composite(
                edited, source_image.convert("RGBA"), _mask(source_image.size, region)
            )
        edited.info.clear()
        data = io.BytesIO()
        profile = (
            source_image.info.get("icc_profile")
            if source_image.mode in ("RGB", "RGBA")
            else None
        )
        edited.save(data, format="PNG", icc_profile=profile)
        return data.getvalue()
