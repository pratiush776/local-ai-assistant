"""What this Mac runs: the chat models the person knows, the picture engine, the video
engine and the speech engines. It is written in one file per Mac (`PATH`, or the file
`ASSISTANT_MACHINE` names), which the app reads once, at its start (`load`), and never
writes; `docs/machine.example.toml` shows every key. What the product does with them
(the sizes and qualities a person can ask for, limits, wording) stays in the code.

The file's sections are the features: a section left out is a feature not installed
(`Machine.pictures`, `Machine.video`, `Machine.voice` are None), and a chat value left
out keeps its default (`Chat`). The file's models are merged into the code's, model by
model and key by key: a key the file gives replaces the code's, a key it leaves out
keeps the code's, and a model the code does not know starts from the values every model
shares (`Model`). With no file at `PATH` the app runs on the code's values, with no
pictures, no video and no voice. A file that can not be read, or is not shaped as the
example shows (a key it does not know included), stops the start with one sentence that
names the file, the key and what was expected (`MachineError`).
"""

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import NoReturn

PATH = Path.home() / "Library/Application Support/Splash/machine.toml"
PATH_ENV = "ASSISTANT_MACHINE"

# The sizes and the qualities a person can ask a picture in, in the order they are
# offered: the file gives each its side in pixels and its steps.
SIZES = ("small", "medium", "large")
QUALITIES = ("quick", "normal")

# How a model returns a fixed shape: as JSON the server constrains to the shape, or as
# the arguments of a call to a tool shaped like it.
STRUCTURED = ("json", "tool_call")
# The server's sampling options a model's `sampling` may set, each a number.
SAMPLING = (
    "temperature",
    "top_p",
    "top_k",
    "min_p",
    "typical_p",
    "repeat_penalty",
    "repeat_last_n",
    "presence_penalty",
    "frequency_penalty",
)


@dataclass(frozen=True)
class Model:
    """What is known of one chat model, by the model server's exact name for it: the
    name a person reads for it (`label`); the window the model server allocates for it
    (`window`, in tokens); the sampling options sent with its free generation
    (`sampling`); how it returns a fixed shape (`structured`, one of `STRUCTURED`), and
    whether it thinks while it does (`structured_think`); and text appended to the
    shared instructions, after them and before the date line, for this model only
    (`instructions_end`).

    The values here are the ones a model gets for a key no table sets, the same for
    every model: no label (the gateway makes one from the model's name), the gateway's
    default window, no sampling (the server's own), JSON the server constrains (its main
    engine does so for any model), no thinking, and nothing appended to the
    instructions."""

    label: str | None = None
    window: int | None = None
    sampling: Mapping[str, float] = field(default_factory=lambda: MappingProxyType({}))
    structured: str = "json"
    structured_think: bool = False
    instructions_end: str | None = None


def _known_models() -> Mapping[str, Model]:
    """The models the code knows, by exact name, before a machine file adds to them."""
    return MappingProxyType(
        {
            # Greedy decoding makes Spark loop, so its free generation uses its card's
            # sampling. Its thinking never converges on a long single-shot input, so a
            # fixed shape comes back as constrained JSON with thinking off.
            "maternion/spark-x2.6:4b": Model(
                label="Spark",
                window=16384,
                sampling=MappingProxyType(
                    {"temperature": 1.0, "top_p": 0.95, "top_k": 0}
                ),
                structured="json",
                structured_think=False,
            ),
            # Measured 9 December: with this end block Gemma 4 scores 126 of 128 on the
            # screening set (91 without it); worked examples backfired on Gemma (it
            # copied them). Windows of 8k, 16k and 32k answered at the same speed: 16k.
            "gemma4-e4b-hauhau:q4_k_m": Model(
                label="Gemma 4",
                window=16384,
                instructions_end=(
                    "Five things to get right every time:\n"
                    '- A question about the user themselves ("What\'s my name?"): '
                    'answer from "What you know about the user" if it is given below; '
                    "if it is not, say you do not know and ask. Never call a tool for "
                    "it.\n"
                    # Measured 2026-12-11 (7 walkthrough cases x 10, Gemma): told to
                    # answer "whether you can send an email" with the fixed question,
                    # it gave that question to every request to write one (8 of 70
                    # passed); with these two lines 29 of 70. It still asks which
                    # reminder for "mark that reminder as done" (0 of 10).
                    "- Asked only whether you are able to send email "
                    '("can you send emails?"), reply: "I can write a draft for you to '
                    'send. Who is it to, and what should it say?" Asked to write, '
                    "reply to or send an email: call draft_email in this reply.\n"
                    "- The user names one of their reminders or events that you "
                    'cannot see ("the dentist reminder", "that reminder"): call '
                    "list_reminders or list_events to find it, then make the change. "
                    "Never ask which one before you have looked.\n"
                    "- Asked what you can do: answer in two or three short sentences. "
                    "No list.\n"
                    "- Telling the user about an email they opened: one or two short "
                    "sentences, who it is from and what it wants. Never read the email "
                    "out."
                ),
            ),
        }
    )


@dataclass(frozen=True)
class Chat:
    """The chat models: the one that answers unless Settings picks another
    (`default`), and what is known of the models the person knows, by the model
    server's exact name (`models`)."""

    default: str = "maternion/spark-x2.6:4b"
    models: Mapping[str, Model] = field(default_factory=_known_models)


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

    chat: Chat = field(default_factory=Chat)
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
        chat = self.table(data, "", "chat", required=False)
        pictures = self.table(data, "", "pictures", required=False)
        video = self.table(data, "", "video", required=False)
        voice = self.table(data, "", "voice", required=False)
        return Machine(
            chat=Chat() if chat is None else self.chat(chat),
            pictures=None if pictures is None else self.pictures(pictures),
            video=None if video is None else self.video(video),
            voice=None if voice is None else self.voice(voice),
        )

    def chat(self, data: dict) -> Chat:
        self.only(data, "chat", ("default", "models"))
        default = Chat()
        named = self.text(data, "chat", "default", required=False)
        models = self.table(data, "chat", "models", required=False)
        known = dict(default.models)
        for name in models or {}:
            key = f"chat.models.{_quoted(name)}"
            known[name] = self.model(models, key, name, known.get(name, Model()))
        return Chat(
            default=default.default if named is None else named,
            models=MappingProxyType(known),
        )

    def model(self, models: dict, key: str, name: str, known: Model) -> Model:
        """The model `name` as the file gives it: each key the file sets replaces that
        key of `known` (a `sampling` table replaces the whole of `known.sampling`)."""
        data = models[name]
        if not isinstance(data, dict):
            self.wrong(key, "a table", data)
        self.only(
            data,
            key,
            (
                "label",
                "window",
                "sampling",
                "structured",
                "structured_think",
                "instructions_end",
            ),
        )
        given = {
            "label": self.text(data, key, "label", required=False),
            "window": self.count(data, key, "window", required=False),
            "sampling": self.sampling(data, key),
            "structured": self.choice(data, key, "structured", STRUCTURED),
            "structured_think": self.flag(data, key, "structured_think"),
            "instructions_end": self.text(
                data, key, "instructions_end", required=False
            ),
        }
        return replace(known, **{fact: given[fact] for fact in given if fact in data})

    def sampling(self, data: dict, at: str) -> Mapping[str, float] | None:
        table = self.table(data, at, "sampling", required=False)
        if table is None:
            return None
        key = f"{at}.sampling"
        self.only(table, key, SAMPLING)
        for option, value in table.items():
            # a TOML true or false is a bool, which Python also counts as an int
            if not isinstance(value, int | float) or isinstance(value, bool):
                self.wrong(_joined(key, option), "a number", value)
        return MappingProxyType(dict(table))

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
