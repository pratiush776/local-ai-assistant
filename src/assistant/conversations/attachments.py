"""The files of a chat: the pictures its messages carry, and the pictures and videos
Splash made for it.

A file is uploaded to a chat before the message that carries it is sent, and kept beside
the database, under ``attachments/<thread_id>/<id>`` (`FOLDER`): `id` is random hex the
server makes (`save`), so nothing a request says becomes part of a path but the chat's
id, and that only once the database knows the chat. A message names its files by id; its
record holds each as ``{"id", "kind", "media_type"}`` (`described`), `kind` one of
`KINDS`. The kind and the media type are read from the file's own first bytes
(`media_type`), when it is kept and again whenever it is read back, so no second store
of what a file is is kept. A person uploads pictures only, and a message carries only
those (`ACCEPTED`); the app keeps those and the videos it made (`KEPT`).

The model gets a copy of a picture, never the picture itself (`for_the_model`): upright,
no larger than it reads quickly, and with nothing else in it, such as where a photo was
taken. The copy is made at the upload and kept beside the picture as ``<id>.seen``. It
goes with the picture, and no id names it. The page and the editing use the picture as
it was sent.

The files of a chat go with the chat (`remove`, from `store.delete_chat`). A picture or
a video Splash made for the chat is one of its files too (`media.jobs`).

A path that reads only text (the memory writer, the naming call, a summary) gets the
message's text with a short marker per picture (`plain`), never the bytes.
"""

import base64
import io
import logging
import math
import os
import re
import secrets
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path

from PIL import Image, ImageOps

log = logging.getLogger(__name__)

FOLDER = "attachments"  # beside the database
KINDS = ("image", "audio", "video")
# What an upload may be, and what a message may carry, by the media type its first
# bytes show (`media_type`), with its kind.
ACCEPTED = {"image/jpeg": "image", "image/png": "image", "image/webp": "image"}
# What the app may keep as a file of a chat: what is uploaded, and the videos Splash
# makes.
KEPT = {**ACCEPTED, "video/mp4": "video"}
MARKER = "[picture]"  # a picture, where only text is read
SEEN = ".seen"  # after a picture's id: the name of its copy for the model
# The model reads a picture in squares of `SQUARE` pixels a side, a token each: 1,024
# take 8.5 seconds on the M3 Pro.
SQUARE, SQUARES = 32, 1024
MAX_PIXELS = 100_000_000  # of a picture that is opened at all
Region = tuple[float, float, float, float]
_ID = re.compile(r"[0-9a-f]{32}")
_THREAD = re.compile(r"[0-9A-Za-z_-]{1,64}")


def media_type(data: bytes) -> str | None:
    """The media type of `data` by its first bytes, among `KEPT`; None for anything
    else. An MP4 file starts with its ``ftyp`` box."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return "video/mp4"
    return None


class NotAPicture(ValueError):
    """The bytes can not be opened as a picture, or it has too many pixels."""


def _fitted(width: int, height: int) -> tuple[int, int]:
    """The size of the copy of a picture this large: at most `SQUARES` squares, never
    larger than the picture, its sides in steps of a square (a side shorter than one
    stays as it is)."""
    scale = min(1, math.sqrt(SQUARES * SQUARE**2 / (width * height)))
    short, long = (
        max(int(side * scale) // SQUARE * SQUARE, min(side, SQUARE))
        for side in sorted((width, height))
    )
    long = min(long, SQUARES // max(short // SQUARE, 1) * SQUARE)  # a long strip
    return (short, long) if width <= height else (long, short)


def for_the_model(data: bytes) -> bytes:
    """The copy of the picture `data` the model gets, a JPEG: turned the way its own
    mark says, on white where it is transparent, no larger than `_fitted`, and with no
    other data of the picture. `NotAPicture` when it can not be opened, or is larger
    than `MAX_PIXELS`."""
    try:
        with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as source:
            if source.width * source.height > MAX_PIXELS:
                raise NotAPicture("too many pixels")
            # a JPEG is opened at half the size or less when that is enough
            source.draft("RGB", _fitted(*source.size))
            image = ImageOps.exif_transpose(source)
            if image.mode.startswith("I;16"):  # 16 bits of grey: `convert` clips them
                image = image.point(lambda grey: grey / 256).convert("L")
            clear = image.has_transparency_data
            image = image.convert("RGBA" if clear else "RGB")
            image = image.resize(_fitted(*image.size), Image.Resampling.LANCZOS)
            if clear:
                white = Image.new("RGBA", image.size, "white")
                image = Image.alpha_composite(white, image).convert("RGB")
    except NotAPicture:
        raise
    except Exception as error:  # a broken file fails in many ways
        raise NotAPicture(f"not a picture: {type(error).__name__}") from error
    image.info.clear()
    copy = io.BytesIO()
    image.save(copy, "JPEG", quality=92)
    return copy.getvalue()


def valid_region(value: object) -> bool:
    """An upright image rectangle, expressed as fractions of its width and height."""
    if not isinstance(value, (tuple, list)) or len(value) != 4:
        return False
    if not all(type(n) in (int, float) and 0 <= n <= 1 for n in value):
        return False
    return value[0] < value[2] and value[1] < value[3]


def is_id(value: object) -> bool:
    """True for an id `save` could have made: 32 lower-case hex digits."""
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _folder(thread_id: str, db_path: Path) -> Path | None:
    """The chat's folder; None for a thread id that is not a plain token (letters,
    digits, '-' or '_'), which is never made part of a path: such a chat has no
    files."""
    if not _THREAD.fullmatch(thread_id):
        return None
    return db_path.parent / FOLDER / thread_id


def folder_for_review(thread_id: str, *, db_path: Path) -> Path | None:
    """Only a chat's own directory is eligible for inventory or Keep."""
    path = _folder(thread_id, db_path)
    if path is None or path.is_symlink() or path.parent.is_symlink():
        return None
    return path


def save(thread_id: str, data: bytes, *, db_path: Path) -> dict:
    """Keep `data` as a file of the chat `thread_id`: ``{"id", "kind", "media_type",
    "bytes"}``. ValueError, with nothing kept, when its first bytes are none of
    `KEPT`, or the chat's id is not a plain token (`_folder`). The file appears
    whole or not at all."""
    found = media_type(data)
    if found is None:
        raise ValueError("not a file a message can carry")
    folder = _folder(thread_id, db_path)
    if folder is None:
        raise ValueError("this chat can not keep files")
    folder.mkdir(parents=True, exist_ok=True)
    attachment_id = secrets.token_hex(16)
    _write(folder / attachment_id, data)
    return {
        "id": attachment_id,
        "kind": KEPT[found],
        "media_type": found,
        "bytes": len(data),
    }


def _write(path: Path, data: bytes) -> None:
    """Write the file `path`: it appears whole or not at all."""
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".upload.")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def upload(thread_id: str, data: bytes, *, db_path: Path) -> dict:
    """`save` a picture a person sends, with its copy for the model. `NotAPicture`, with
    nothing kept, when it can not be opened as one (`for_the_model`)."""
    copy = for_the_model(data)
    saved = save(thread_id, data, db_path=db_path)
    _keep_copy(_folder(thread_id, db_path) / saved["id"], copy)
    return saved


def _keep_copy(picture: Path, copy: bytes) -> None:
    """Keep the `copy` for the model beside the `picture`, unless that is gone by then.
    One that can not be kept is logged: it is made again when it is asked for."""
    beside = picture.with_name(picture.name + SEEN)
    try:
        _write(beside, copy)
        if not picture.is_file():
            beside.unlink(missing_ok=True)
    except OSError as error:
        log.warning("the model's copy of a picture was not kept: %s", error)


def read(thread_id: str, attachment_id: str, *, db_path: Path) -> tuple[bytes, str]:
    """The bytes of the chat's file `attachment_id`, and their media type. LookupError
    when the chat has no such file, or it can not be read (an id `save` could not
    have made is not looked for)."""
    folder = _folder(thread_id, db_path)
    if folder is None or not is_id(attachment_id):
        raise LookupError("no such file")
    try:
        data = (folder / attachment_id).read_bytes()
    except OSError:  # not there, a folder, or not readable
        raise LookupError("no such file") from None
    found = media_type(data)
    if found is None:
        raise LookupError("no such file")
    return data, found


def described(
    thread_id: str, ids: Sequence[str], *, db_path: Path
) -> list[dict] | None:
    """The chat's files `ids`, in order, as a message's record holds them: ``{"id",
    "kind", "media_type"}`` each. None when any id is not a file of this chat that a
    message may carry (`ACCEPTED`)."""
    found = []
    for attachment_id in ids:
        try:
            _, stored = read(thread_id, attachment_id, db_path=db_path)
        except LookupError:
            return None
        if stored not in ACCEPTED:
            return None
        found.append(
            {"id": attachment_id, "kind": ACCEPTED[stored], "media_type": stored}
        )
    return found


def encoded(thread_id: str, attachment_id: str, *, db_path: Path) -> str:
    """The copy of the chat's picture `attachment_id` the model gets (`for_the_model`),
    as base64. It is made when it is not there. LookupError when there is no such
    picture, or it can not be read."""
    folder = _folder(thread_id, db_path)
    if folder is None or not is_id(attachment_id):
        raise LookupError("no such file")
    picture = folder / attachment_id
    if not picture.is_file():
        raise LookupError("no such file")
    try:
        copy = picture.with_name(picture.name + SEEN).read_bytes()
    except OSError:
        data, _ = read(thread_id, attachment_id, db_path=db_path)
        try:
            copy = for_the_model(data)
        except NotAPicture:
            raise LookupError("no such picture") from None
        _keep_copy(picture, copy)
    return base64.b64encode(copy).decode("ascii")


def remove(thread_id: str, *, db_path: Path) -> None:
    """Remove every file of the chat; nothing when it has none."""
    folder = _folder(thread_id, db_path)
    if folder is not None and folder.exists():
        shutil.rmtree(folder)


def discard(thread_id: str, attachment_id: str, *, db_path: Path) -> None:
    """Remove the chat's file `attachment_id`, with the model's copy of a picture;
    nothing when it is not there."""
    folder = _folder(thread_id, db_path)
    if folder is not None and is_id(attachment_id):
        (folder / attachment_id).unlink(missing_ok=True)
        (folder / (attachment_id + SEEN)).unlink(missing_ok=True)


def pictures(attachments: Sequence[dict]) -> list[dict]:
    """The pictures among a message's `attachments`, in order."""
    return [a for a in attachments if a["kind"] == "image"]


def plain(text: str, attachments: Sequence[dict]) -> str:
    """A message as a path that reads only text gets it: its text, then `MARKER` for
    each picture it carries, after a space."""
    return " ".join([*([text] if text else []), *[MARKER] * len(pictures(attachments))])
