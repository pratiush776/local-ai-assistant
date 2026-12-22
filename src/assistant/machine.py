"""What this Mac runs besides the built-in model (`models/server.py`): the picture
engine, the video engine and the speech engines. It is written in one file per Mac
(`PATH`, or the file `ASSISTANT_MACHINE` names), which the app reads once, at its start
(`load`), and never writes; `docs/machine.example.toml` shows every key. What the
product does with them (the sizes and qualities a person can ask for, limits, wording)
stays in the code.

The file's sections are the features: a section left out is a feature not installed
(`Machine.pictures`, `Machine.video`, `Machine.voice` are None). With no file at `PATH`
the app has no pictures, no video and no voice. A file that can not be read, or is not
shaped as the example shows (a key it does not know included), stops the start with one
sentence that names the file, the key and what was expected (`MachineError`). A `[chat]`
section, from when the chat model was this file's to choose, is not read.
"""

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import NoReturn

PATH = Path.home() / "Library/Application Support/Splash/machine.toml"
PATH_ENV = "ASSISTANT_MACHINE"

# The sizes and the qualities a person can ask a picture in, in the order they are
# offered: the file gives each its side in pixels and its steps.
SIZES = ("small", "medium", "large")
QUALITIES = ("quick", "normal")


@dataclass(frozen=True)
class Quality:
    """One quality of picture: the number of steps it is drawn in, and the file of the
    few-step add-on made for that number, in the model folder."""

    steps: int
    addon: str


@dataclass(frozen=True)
class Edit:
    """A complete local Qwen Image editing export. Only auto-discovery can
    select the verified 8-step Omni adapter over the native edit command."""

    command: Path
    model: Path
    base_model: str
    steps: int
    flags: tuple[str, ...]
    turbo_lora: Path | None = None


@dataclass(frozen=True)
class Pictures:
    """The picture engine: its `command`, a file this process may run, and `model`,
    the folder of the model it draws with; the engine's `base_model` and `schedule`;
    the fixed flags of its command line, those that follow the add-on (`addon_flags`)
    and those that follow the schedule (`flags`); each quality's steps and add-on
    (`qualities`, in `QUALITIES` order) and each size's side in pixels (`sizes`, in
    `SIZES` order); and whether the chat models and the voice are put away while a
    picture is drawn, as for a video (`put_away`: off unless the file says so)."""

    command: Path
    model: Path
    base_model: str
    schedule: str
    addon_flags: tuple[str, ...]
    flags: tuple[str, ...]
    qualities: Mapping[str, Quality]
    sizes: Mapping[str, int]
    put_away: bool = False
    edit: Edit | None = None


@dataclass(frozen=True)
class Video:
    """The video engine: `python`, the engine environment's Python, a file this process
    may run, and `model`, the folder of the model pack it makes videos with; the size
    of a video in pixels (`width`, `height`) and its frames a second (`fps`); the
    seconds of each piece a video is made of (`piece_seconds`), the frames of the end of
    one piece the next continues from (`carry_frames`), and the lengths in seconds a
    person may ask a video in (`lengths`, in the order they are offered)."""

    python: Path
    model: Path
    width: int
    height: int
    fps: int
    piece_seconds: int
    carry_frames: int
    lengths: tuple[int, ...]


@dataclass(frozen=True)
class Voice:
    """The speech engines: the model that speaks (`speaking_model`) with its default
    `voice` and `style`, and the model that listens (`listening_model`), each a
    Hugging Face repository or a local folder."""

    speaking_model: str
    voice: str
    style: str
    listening_model: str


@dataclass(frozen=True)
class Machine:
    """What this Mac runs. A feature is installed when its value is not None."""

    pictures: Pictures | None = None
    video: Video | None = None
    voice: Voice | None = None


class MachineError(Exception):
    """The machine file can not be read, or is not shaped as the example shows."""


def load() -> Machine:
    """What this Mac runs, read from its machine file: the one `ASSISTANT_MACHINE`
    names, else `PATH`. No file at `PATH` is `Machine()`; a file `ASSISTANT_MACHINE`
    names must be there. Raises `MachineError`."""
    named = os.environ.get(PATH_ENV)
    file = Path(named) if named else PATH
    try:
        with file.open("rb") as text:
            data = tomllib.load(text)
    except FileNotFoundError:
        if named:
            raise MachineError(
                f"The machine file {file}, named by {PATH_ENV}, is not there."
            ) from None
        return Machine()
    except OSError as error:
        raise MachineError(
            f"The machine file {file} can not be read: {error.strerror}."
        ) from None
    except tomllib.TOMLDecodeError as error:
        raise MachineError(
            f"The machine file {file} is not TOML that can be read: {error}."
        ) from None
    except UnicodeDecodeError:
        raise MachineError(
            f"The machine file {file} is not TOML that can be read: it is not UTF-8 "
            "text."
        ) from None
    return _Reader(file).machine(data)


def load_or_exit() -> Machine:
    """`load`, at the start of a command: a file that can not be read ends the command
    with the one sentence of its `MachineError`."""
    try:
        return load()
    except MachineError as error:
        raise SystemExit(str(error)) from None


class _Reader:
    """Reads the file's data, each value checked; the first that is wrong is the
    `MachineError`."""

    def __init__(self, file: Path) -> None:
        self.file = file

    def machine(self, data: dict) -> Machine:
        self.only(data, "", ("chat", "pictures", "video", "voice"))
        pictures = self.table(data, "", "pictures", required=False)
        video = self.table(data, "", "video", required=False)
        voice = self.table(data, "", "voice", required=False)
        return Machine(
            pictures=None if pictures is None else self.pictures(pictures),
            video=None if video is None else self.video(video),
            voice=None if voice is None else self.voice(voice),
        )

    def pictures(self, data: dict) -> Pictures:
        keys = ("command", "model", "base_model", "schedule", "addon_flags", "flags")
        self.only(data, "pictures", (*keys, "qualities", "sizes", "put_away", "edit"))
        command = self.text(data, "pictures", "command")
        model = self.text(data, "pictures", "model")
        base_model = self.text(data, "pictures", "base_model")
        schedule = self.text(data, "pictures", "schedule")
        addon_flags = self.words(data, "pictures", "addon_flags")
        flags = self.words(data, "pictures", "flags")
        qualities = self.table(data, "pictures", "qualities")
        self.only(qualities, "pictures.qualities", QUALITIES)
        steps: dict[int, str] = {}
        each: dict[str, Quality] = {}
        for name in QUALITIES:
            key = f"pictures.qualities.{name}"
            table = self.table(qualities, "pictures.qualities", name)
            self.only(table, key, ("steps", "addon"))
            quality = Quality(
                steps=self.count(table, key, "steps"),
                addon=self.text(table, key, "addon"),
            )
            if quality.steps in steps:
                raise MachineError(
                    f"In the machine file {self.file}, {key}.steps must differ from "
                    f"pictures.qualities.{steps[quality.steps]}.steps, not "
                    f"{quality.steps!r}."
                )
            steps[quality.steps] = name
            each[name] = quality
        sizes = self.table(data, "pictures", "sizes")
        self.only(sizes, "pictures.sizes", SIZES)
        edit = self.table(data, "pictures", "edit", required=False)
        return Pictures(
            command=Path(command),
            model=Path(model),
            base_model=base_model,
            schedule=schedule,
            addon_flags=addon_flags,
            flags=flags,
            qualities=MappingProxyType(each),
            sizes=MappingProxyType(
                {name: self.count(sizes, "pictures.sizes", name) for name in SIZES}
            ),
            put_away=self.flag(data, "pictures", "put_away") or False,
            edit=None if edit is None else self.edit(edit),
        )

    def edit(self, data: dict) -> Edit:
        key = "pictures.edit"
        self.only(data, key, ("command", "model", "base_model", "steps", "flags"))
        steps = self.count(data, key, "steps")
        if steps < 2:
            self.wrong("pictures.edit.steps", "at least 2", steps)
        return Edit(
            command=Path(self.text(data, key, "command")),
            model=Path(self.text(data, key, "model")),
            base_model=self.text(data, key, "base_model"),
            steps=steps,
            flags=self.words(data, key, "flags"),
        )

    def video(self, data: dict) -> Video:
        counts = ("width", "height", "fps", "piece_seconds", "carry_frames")
        self.only(data, "video", ("python", "model", *counts, "lengths"))
        python = self.text(data, "video", "python")
        model = self.text(data, "video", "model")
        each = {key: self.count(data, "video", key) for key in counts}
        lengths = self.value(
            data, "video", "lengths", list, "a list of whole numbers above 0", True
        )
        if not lengths or not all(
            isinstance(length, int) and not isinstance(length, bool) and length > 0
            for length in lengths
        ):
            self.wrong("video.lengths", "a list of whole numbers above 0", lengths)
        return Video(
            python=Path(python), model=Path(model), lengths=tuple(lengths), **each
        )

    def voice(self, data: dict) -> Voice:
        keys = ("speaking_model", "voice", "style", "listening_model")
        self.only(data, "voice", keys)
        return Voice(*(self.text(data, "voice", key) for key in keys))

    # the checks

    def only(self, data: dict, at: str, known: tuple[str, ...]) -> None:
        for key in data:
            if key not in known:
                raise MachineError(
                    f"The machine file {self.file} has a key it can not have: "
                    f"{_joined(at, _quoted(key))}."
                )

    def table(self, data: dict, at: str, key: str, *, required: bool = True):
        return self.value(data, at, key, dict, "a table", required)

    def text(self, data: dict, at: str, key: str, *, required: bool = True):
        value = self.value(data, at, key, str, "text", required)
        if value is not None and not value.strip():
            self.wrong(_joined(at, key), "text", value)
        return value

    def count(self, data: dict, at: str, key: str, *, required: bool = True):
        value = self.value(data, at, key, int, "a whole number above 0", required)
        if value is not None and value < 1:
            self.wrong(_joined(at, key), "a whole number above 0", value)
        return value

    def choice(self, data: dict, at: str, key: str, choices: tuple[str, ...]):
        expected = " or ".join(f'"{choice}"' for choice in choices)
        value = self.value(data, at, key, str, expected, False)
        if value is not None and value not in choices:
            self.wrong(_joined(at, key), expected, value)
        return value

    def flag(self, data: dict, at: str, key: str) -> bool | None:
        if key not in data:
            return None
        value = data[key]
        if not isinstance(value, bool):
            self.wrong(_joined(at, key), "true or false", value)
        return value

    def words(self, data: dict, at: str, key: str) -> tuple[str, ...]:
        value = self.value(data, at, key, list, "a list of text", True)
        if not all(isinstance(word, str) and word for word in value):
            self.wrong(_joined(at, key), "a list of text", value)
        return tuple(value)

    def value(self, data, at, key, kind, expected, required):
        if key not in data:
            if required:
                raise MachineError(
                    f"In the machine file {self.file}, {_joined(at, key)} is missing: "
                    f"it must be {expected}."
                )
            return None
        value = data[key]
        # a TOML true or false is a bool, which Python also counts as an int
        if not isinstance(value, kind) or isinstance(value, bool):
            self.wrong(_joined(at, key), expected, value)
        return value

    def wrong(self, key: str, expected: str, value: object) -> NoReturn:
        raise MachineError(
            f"In the machine file {self.file}, {key} must be {expected}, not {value!r}."
        )


def _joined(at: str, key: str) -> str:
    return f"{at}.{key}" if at else key


def _quoted(key: str) -> str:
    """`key` as the file writes it in a dotted key: bare when it can be."""
    bare = key and all(c.isascii() and (c.isalnum() or c in "-_") for c in key)
    return key if bare else f'"{key}"'
