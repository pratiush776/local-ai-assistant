"""What this Mac runs: the chat models the person knows, the picture engine and the
speech engines. It is written in one file per Mac (`PATH`, or the file
`ASSISTANT_MACHINE` names), which the app reads once, at its start (`load`), and never
writes; `docs/machine.example.toml` shows every key. What the product does with them
(the sizes and qualities a person can ask for, limits, wording) stays in the code.

The file's sections are the features: a section left out is a feature not installed
(`Machine.pictures`, `Machine.voice` are None), and a chat value left out keeps its
default (`Chat`). With no file at `PATH` the app runs on those defaults, with no
pictures and no voice. A file that can not be read, or is not shaped as the example
shows (a key it does not know included), stops the start with one sentence that names
the file, the key and what was expected (`MachineError`).
"""

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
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
class Model:
    """What is known of one chat model: the name a person reads for it (`label`), and
    the window the model server allocates for it (`window`, in tokens). Either may be
    None: the gateway then makes the label from the model's name, and gives the
    default window."""

    label: str | None = None
    window: int | None = None


def _known_models() -> Mapping[str, Model]:
    """The models the code knows, used when no machine file names any."""
    return MappingProxyType(
        {
            "maternion/spark-x2.6:4b": Model(label="Spark"),
            "gemma4-e4b-hauhau:q4_k_m": Model(label="Gemma 4"),
            # The eval judge, a 9.7B model on the server's other (MLX) engine, used only
            # by the evals for short grading prompts. It keeps the 8k it was validated
            # with: doubling it buys nothing there and its memory cost at 16k was never
            # measured.
            "qwen3.5:9b": Model(window=8192),
        }
    )


@dataclass(frozen=True)
class Chat:
    """The chat models: the one that answers unless Settings picks another
    (`default`), and what is known of the models the person knows, by the model
    server's name (`models`)."""

    default: str = "maternion/spark-x2.6:4b"
    models: Mapping[str, Model] = field(default_factory=_known_models)


@dataclass(frozen=True)
class Quality:
    """One quality of picture: the number of steps it is drawn in, and the file of the
    few-step add-on made for that number, in the model folder."""

    steps: int
    addon: str


@dataclass(frozen=True)
class Pictures:
    """The picture engine: its `command`, a file this process may run, and `model`,
    the folder of the model it draws with; the engine's `base_model` and `schedule`;
    the fixed flags of its command line, those that follow the add-on (`addon_flags`)
    and those that follow the schedule (`flags`); each quality's steps and add-on
    (`qualities`, in `QUALITIES` order) and each size's side in pixels (`sizes`, in
    `SIZES` order)."""

    command: Path
    model: Path
    base_model: str
    schedule: str
    addon_flags: tuple[str, ...]
    flags: tuple[str, ...]
    qualities: Mapping[str, Quality]
    sizes: Mapping[str, int]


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

    chat: Chat = field(default_factory=Chat)
    pictures: Pictures | None = None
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


class _Reader:
    """Reads the file's data, each value checked; the first that is wrong is the
    `MachineError`."""

    def __init__(self, file: Path) -> None:
        self.file = file

    def machine(self, data: dict) -> Machine:
        self.only(data, "", ("chat", "pictures", "voice"))
        chat = self.table(data, "", "chat", required=False)
        pictures = self.table(data, "", "pictures", required=False)
        voice = self.table(data, "", "voice", required=False)
        return Machine(
            chat=Chat() if chat is None else self.chat(chat),
            pictures=None if pictures is None else self.pictures(pictures),
            voice=None if voice is None else self.voice(voice),
        )

    def chat(self, data: dict) -> Chat:
        self.only(data, "chat", ("default", "models"))
        default = Chat()
        named = self.text(data, "chat", "default", required=False)
        models = self.table(data, "chat", "models", required=False)
        if models is None:
            known = default.models
        else:
            known = MappingProxyType(
                {
                    name: self.model(models, f"chat.models.{_quoted(name)}", name)
                    for name in models
                }
            )
        return Chat(default=default.default if named is None else named, models=known)

    def model(self, models: dict, key: str, name: str) -> Model:
        data = models[name]
        if not isinstance(data, dict):
            self.wrong(key, "a table", data)
        self.only(data, key, ("label", "window"))
        return Model(
            label=self.text(data, key, "label", required=False),
            window=self.count(data, key, "window", required=False),
        )

    def pictures(self, data: dict) -> Pictures:
        keys = ("command", "model", "base_model", "schedule", "addon_flags", "flags")
        self.only(data, "pictures", (*keys, "qualities", "sizes"))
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
