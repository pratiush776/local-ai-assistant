"""What this Mac runs, read from its machine file (`assistant.machine`): the file's
shape as `docs/machine.example.toml` shows it, what no file and a missing section
mean, the one sentence a bad file stops the start with, and that the file is read
once, at the start, and never again while the app serves."""

import threading
from functools import partial
from pathlib import Path

import pytest
import test_pictures
from fastapi.testclient import TestClient
from test_pictures import FOX, HERE, ended, engine_at, picture_started, read_thread

from assistant import machine
from assistant.api import __main__ as main
from assistant.api import app as api
from assistant.media import jobs
from assistant.tools import pictures

EXAMPLE = Path(__file__).resolve().parents[1] / "docs" / "machine.example.toml"

picture_engine = test_pictures.picture_engine
start = test_pictures.start
names = test_pictures.names

# This Mac's file, as the example is, with the engine at {command} and its model folder
# at {model}.
THIS_MAC = """
[pictures]
command = "{command}"
model = "{model}"
base_model = "qwen-image-2.1"
schedule = "plain_shift.PlainShift"
addon_flags = ["--no-bake-lora"]
flags = ["--guidance", "1", "--low-ram"]

[pictures.qualities.quick]
steps = 4
addon = "turbo-4step.safetensors"

[pictures.qualities.normal]
steps = 8
addon = "turbo-8step.safetensors"

[pictures.sizes]
small = 512
medium = 768
large = 1024

[voice]
speaking_model = "Ekam/Libra-TTS"
voice = "nina"
style = "warm"
listening_model = "mlx-community/parakeet-tdt-0.6b-v3"
"""
VOICE = machine.Voice(
    speaking_model="Ekam/Libra-TTS",
    voice="nina",
    style="warm",
    listening_model="mlx-community/parakeet-tdt-0.6b-v3",
)


@pytest.fixture
def named(tmp_path, monkeypatch):
    """A machine file `ASSISTANT_MACHINE` names, written with the text given."""
    file = tmp_path / "machine.toml"
    monkeypatch.setenv(machine.PATH_ENV, str(file))

    def write(text: str) -> Path:
        file.write_text(text)
        return file

    return write


@pytest.fixture
def starting(monkeypatch):
    """The server's start with no options, its run replaced by a call with the app it
    would serve: nothing listens and no browser opens."""
    monkeypatch.setattr("sys.argv", ["assistant.api"])

    def with_run(serve) -> None:
        def run(self, sockets=None) -> None:
            self.started = True
            serve(self.config.app)

        monkeypatch.setattr(main._Server, "run", run)

    return with_run


def this_mac(command="/engine/draw", model="/engine/model") -> str:
    return THIS_MAC.replace("{command}", str(command)).replace("{model}", str(model))


# ---------- what the file says ----------


def test_no_file_is_a_mac_with_no_pictures_and_no_voice(tmp_path, monkeypatch):
    monkeypatch.delenv(machine.PATH_ENV)
    monkeypatch.setattr(machine, "PATH", tmp_path / "nowhere" / "machine.toml")

    found = machine.load()

    assert found == machine.Machine()
    assert found.pictures is None and found.video is None and found.voice is None


def test_the_default_path_is_the_macs_own():
    assert machine.PATH == (
        Path.home() / "Library" / "Application Support" / "Splash" / "machine.toml"
    )
    assert machine.PATH_ENV == "ASSISTANT_MACHINE"


def test_a_full_file_is_read(named):
    named(this_mac("/engine/draw", "/engine/model"))

    found = machine.load()

    assert found == machine.Machine(
        pictures=engine_at(Path("/engine/draw"), Path("/engine/model")),
        voice=VOICE,
    )
    # the sizes and qualities in the order a person is offered them
    assert list(found.pictures.sizes) == ["small", "medium", "large"]
    assert list(found.pictures.qualities) == ["quick", "normal"]


def test_pictures_put_the_models_away_only_when_the_file_says_so(named):
    named(this_mac())
    assert machine.load().pictures.put_away is False
    with_it = this_mac().replace(
        'flags = ["--guidance", "1", "--low-ram"]',
        'flags = ["--guidance", "1", "--low-ram"]\nput_away = true',
    )
    named(with_it)
    assert machine.load().pictures.put_away is True
    named(with_it.replace("put_away = true", 'put_away = "yes"'))
    with pytest.raises(machine.MachineError, match="pictures.put_away"):
        machine.load()


def test_the_committed_example_is_this_macs_file_with_placeholder_paths(
    monkeypatch,
):
    monkeypatch.setenv(machine.PATH_ENV, str(EXAMPLE))

    found = machine.load()

    command = found.pictures.command
    model = found.pictures.model
    assert str(command).startswith("/path/to/") and str(model).startswith("/path/to/")
    python, pack = found.video.python, found.video.model
    assert str(python).startswith("/path/to/") and str(pack).startswith("/path/to/")
    assert found == machine.Machine(
        pictures=engine_at(command, model),
        video=machine.Video(
            python=python,
            model=pack,
            width=512,
            height=320,
            fps=24,
            piece_seconds=4,
            carry_frames=25,
            lengths=(4, 8, 15, 30),
        ),
        voice=VOICE,
    )
    assert str(Path.home()) not in EXAMPLE.read_text()


def test_the_file_orders_nothing_the_person_is_offered(named):
    """Sizes and qualities written in another order are offered in the code's."""
    text = this_mac()
    text = text.replace(
        "small = 512\nmedium = 768\nlarge = 1024",
        "large = 1024\nsmall = 512\nmedium = 768",
    )
    named(text)

    found = machine.load()

    assert list(found.pictures.sizes) == ["small", "medium", "large"]


def test_a_section_left_out_is_a_feature_not_installed(named):
    named(this_mac().split("[voice]")[0])
    found = machine.load()
    assert found.pictures is not None and found.voice is None
    named("")
    assert machine.load() == machine.Machine()


def test_a_file_that_still_names_chat_models_is_read_for_the_rest(named):
    # The chat model was the file's to choose once: such a file still opens.
    old = '[chat]\ndefault = "a:1"\n[chat.models."a:1"]\nlabel = "A"\n'
    named(old + this_mac())
    found = machine.load()
    assert found.voice == VOICE and found.pictures is not None


def test_assistant_machine_is_honoured_over_the_macs_file(tmp_path, monkeypatch, named):
    own = tmp_path / "own.toml"
    own.write_text(this_mac("/own/draw"))
    monkeypatch.setattr(machine, "PATH", own)
    named(this_mac("/named/draw"))

    assert machine.load().pictures.command == Path("/named/draw")

    monkeypatch.delenv(machine.PATH_ENV)
    assert machine.load().pictures.command == Path("/own/draw")


# ---------- a bad file: one sentence, and no start ----------


def refused(named, text: str) -> str:
    file = named(text)
    with pytest.raises(machine.MachineError) as raised:
        machine.load()
    said = str(raised.value)
    assert str(file) in said
    assert "\n" not in said and said.endswith(".")
    return said.replace(str(file), "FILE")


def test_a_file_named_that_is_not_there_is_an_error(tmp_path, monkeypatch):
    missing = tmp_path / "missing.toml"
    monkeypatch.setenv(machine.PATH_ENV, str(missing))
    with pytest.raises(machine.MachineError) as raised:
        machine.load()
    assert str(raised.value) == (
        f"The machine file {missing}, named by ASSISTANT_MACHINE, is not there."
    )


def test_a_file_that_can_not_be_read_is_an_error(tmp_path, monkeypatch):
    folder = tmp_path / "machine.toml"
    folder.mkdir()  # a folder where the file should be
    monkeypatch.setenv(machine.PATH_ENV, str(folder))
    with pytest.raises(machine.MachineError) as raised:
        machine.load()
    assert str(raised.value) == (
        f"The machine file {folder} can not be read: Is a directory."
    )


def test_a_file_that_is_not_toml_is_an_error(named):
    assert refused(named, "[chat\ndefault = 1\n") == (
        "The machine file FILE is not TOML that can be read: Expected ']' at the end "
        "of a table declaration (at line 1, column 6)."
    )


def test_a_file_that_is_not_utf8_text_is_an_error(named):
    file = named("")
    file.write_bytes(b"\xff\n")
    with pytest.raises(machine.MachineError) as raised:
        machine.load()
    assert str(raised.value) == (
        f"The machine file {file} is not TOML that can be read: it is not UTF-8 text."
    )


@pytest.mark.parametrize(
    ("change", "sentence"),
    [
        (
            ("small = 512", "small = 'big'"),
            (
                "In the machine file FILE, pictures.sizes.small must be a whole number "
                "above 0, not 'big'."
            ),
        ),
        (
            ("small = 512", "small = 0"),
            (
                "In the machine file FILE, pictures.sizes.small must be a whole number "
                "above 0, not 0."
            ),
        ),
        (
            ("steps = 4", "steps = true"),
            (
                "In the machine file FILE, pictures.qualities.quick.steps must be a whole "
                "number above 0, not True."
            ),
        ),
        (
            ("steps = 4", "steps = 8"),
            (
                "In the machine file FILE, pictures.qualities.normal.steps must differ from "
                "pictures.qualities.quick.steps, not 8."
            ),
        ),
        (
            ('flags = ["--guidance", "1", "--low-ram"]', 'flags = "--low-ram"'),
            (
                "In the machine file FILE, pictures.flags must be a list of text, not "
                "'--low-ram'."
            ),
        ),
        (
            ('flags = ["--guidance", "1", "--low-ram"]', "flags = [1]"),
            "In the machine file FILE, pictures.flags must be a list of text, not [1].",
        ),
        (
            ('voice = "nina"', 'voice = ""'),
            "In the machine file FILE, voice.voice must be text, not ''.",
        ),
    ],
)
def test_a_value_of_the_wrong_kind_is_an_error(named, change, sentence):
    assert refused(named, this_mac().replace(*change, 1)) == sentence


@pytest.mark.parametrize(
    ("change", "sentence"),
    [
        (
            ("[voice]", "[voices]"),
            "The machine file FILE has a key it can not have: voices.",
        ),
        (
            ('schedule = "plain_shift.PlainShift"', 'scheduler = "x"'),
            "The machine file FILE has a key it can not have: pictures.scheduler.",
        ),
        (
            ("[pictures.qualities.quick]", "[pictures.qualities.fast]"),
            "The machine file FILE has a key it can not have: pictures.qualities.fast.",
        ),
        (
            ("large = 1024", "large = 1024\nhuge = 2048"),
            "The machine file FILE has a key it can not have: pictures.sizes.huge.",
        ),
    ],
)
def test_a_key_the_file_can_not_have_is_an_error(named, change, sentence):
    assert refused(named, this_mac().replace(*change, 1)) == sentence


@pytest.mark.parametrize(
    ("change", "sentence"),
    [
        (
            ('base_model = "qwen-image-2.1"\n', ""),
            (
                "In the machine file FILE, pictures.base_model is missing: it must be "
                "text."
            ),
        ),
        (
            ("[pictures.sizes]\nsmall = 512\nmedium = 768\nlarge = 1024\n", ""),
            "In the machine file FILE, pictures.sizes is missing: it must be a table.",
        ),
        (
            ("medium = 768\n", ""),
            (
                "In the machine file FILE, pictures.sizes.medium is missing: it must be a "
                "whole number above 0."
            ),
        ),
        (
            ('addon = "turbo-8step.safetensors"\n', ""),
            (
                "In the machine file FILE, pictures.qualities.normal.addon is missing: it "
                "must be text."
            ),
        ),
        (
            ('listening_model = "mlx-community/parakeet-tdt-0.6b-v3"\n', ""),
            (
                "In the machine file FILE, voice.listening_model is missing: it must be "
                "text."
            ),
        ),
    ],
)
def test_a_value_missing_from_an_installed_feature_is_an_error(named, change, sentence):
    assert refused(named, this_mac().replace(*change, 1)) == sentence


def test_a_missing_add_on_is_no_error_but_leaves_pictures_unusable(
    named, picture_engine
):
    engine_ = picture_engine.engine
    (engine_.model / engine_.qualities["quick"].addon).unlink()
    named(this_mac(engine_.command, engine_.model))

    found = machine.load()

    assert found.pictures == engine_
    assert not jobs.usable(found.pictures)


def test_the_server_does_not_start_on_a_bad_file(named, starting, monkeypatch):
    named(this_mac().replace("small = 512", "small = 'big'"))
    monkeypatch.setattr(main, "create_app", lambda **options: pytest.fail("made"))
    starting(lambda app: pytest.fail("run"))

    with pytest.raises(SystemExit) as stopped:
        main.main()

    assert str(stopped.value).startswith("In the machine file ")
    assert "pictures.sizes.small must be a whole number above 0" in str(stopped.value)


# ---------- read once ----------


def test_the_server_hands_the_app_what_the_file_says(named, starting, monkeypatch):
    named(this_mac("/engine/draw", "/engine/model"))
    made = []
    monkeypatch.setattr(main, "create_app", lambda **options: made.append(options))
    starting(lambda app: None)

    main.main()

    assert made == [
        {
            "machine": machine.Machine(
                pictures=engine_at(Path("/engine/draw"), Path("/engine/model")),
                voice=VOICE,
            )
        }
    ]


def test_the_file_is_read_once_for_a_whole_run(
    named, starting, monkeypatch, tmp_path, start, model_server, names, picture_engine
):
    """The server's start reads the file; requests, turns and a picture job, drawn
    from start to end, read it no more."""
    monkeypatch.setenv(main.OPEN_ENV, "1")
    engine_ = picture_engine.engine
    file = named(this_mac(engine_.command, engine_.model).split("[voice]")[0])
    opened = []
    real_open = Path.open

    def counting(self, *args, **kwargs):
        if self == file:
            opened.append(threading.current_thread().name)
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", counting)
    db = tmp_path / "app.db"
    test_pictures.switched_on(db)
    monkeypatch.setattr(
        main,
        "create_app",
        partial(api.create_app, db_path=db, web_dist=tmp_path / "no-dist"),
    )
    seen = {}

    def serve(app):
        with TestClient(app, base_url=HERE) as client:
            thread_id, _ = picture_started(client, model_server)
            [turn] = read_thread(client, thread_id)["turns"]
            seen["job"] = ended(client, turn["jobs"][0]["id"])
            for _ in range(3):
                assert client.get("/v0/threads").status_code == 200
                assert client.get("/v0/settings").status_code == 200
                read_thread(client, thread_id)
        for worker in threading.enumerate():
            if worker.name.startswith(("turn-", "save-")):
                worker.join(5)

    starting(serve)

    main.main()

    assert seen["job"]["state"] == "done" and seen["job"]["description"] == FOX
    assert opened == ["MainThread"]
    # the tool was worded from the file's engine
    assert pictures._qualities == engine_.qualities
