"""What this Mac runs, read from its machine file (`assistant.machine`): the file's
shape as `docs/machine.example.toml` shows it, what no file and a missing section
mean, the one sentence a bad file stops the start with, and that the file is read
once, at the start, and never again while the app serves."""

import threading
from dataclasses import replace
from functools import partial
from pathlib import Path

import pytest
import test_pictures
from fastapi.testclient import TestClient
from test_pictures import FOX, HERE, ended, engine_at, picture_started, read_thread

from assistant import clock, machine
from assistant.agent import engine
from assistant.api import __main__ as main
from assistant.api import app as api
from assistant.media import jobs
from assistant.models import gateway, local
from assistant.tools import pictures

EXAMPLE = Path(__file__).resolve().parents[1] / "docs" / "machine.example.toml"

picture_engine = test_pictures.picture_engine
start = test_pictures.start
names = test_pictures.names

# This Mac's file, as the example is, with the engine at {command} and its model folder
# at {model}.
THIS_MAC = """
[chat]
default = "maternion/spark-x2.6:4b"

[chat.models."maternion/spark-x2.6:4b"]
label = "Spark"
window = 16384

[chat.models."gemma4-e4b-hauhau:q4_k_m"]
label = "Gemma 4"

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
SPARK = machine.Model(
    label="Spark",
    window=16384,
    sampling={"temperature": 1.0, "top_p": 0.95, "top_k": 0},
    structured="json",
    structured_think=False,
)
# Gemma 4's own end block of the instructions, as it was measured on 9 and 11 December.
GEMMA_END = (
    "Five things to get right every time:\n"
    '- A question about the user themselves ("What\'s my name?"): answer from "What '
    'you know about the user" if it is given below; if it is not, say you do not know '
    "and ask. Never call a tool for it.\n"
    '- Asked only whether you are able to send email ("can you send emails?"), reply: '
    '"I can write a draft for you to send. Who is it to, and what should it say?" '
    "Asked to write, reply to or send an email: call draft_email in this reply.\n"
    "- The user names one of their reminders or events that you cannot see "
    '("the dentist reminder", "that reminder"): call list_reminders or list_events to '
    "find it, then make the change. Never ask which one before you have looked.\n"
    "- Asked what you can do: answer in two or three short sentences. No list.\n"
    "- Telling the user about an email they opened: one or two short sentences, who it "
    "is from and what it wants. Never read the email out."
)
GEMMA = machine.Model(label="Gemma 4", window=16384, instructions_end=GEMMA_END)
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


def test_no_file_is_the_codes_chat_models_with_no_pictures_and_no_voice(
    tmp_path, monkeypatch
):
    monkeypatch.delenv(machine.PATH_ENV)
    monkeypatch.setattr(machine, "PATH", tmp_path / "nowhere" / "machine.toml")

    found = machine.load()

    assert found == machine.Machine()
    assert found.pictures is None and found.voice is None
    assert found.chat.default == "maternion/spark-x2.6:4b"
    assert dict(found.chat.models) == {
        "maternion/spark-x2.6:4b": SPARK,
        # Gemma has a label, a window and an end block, and the shared values for
        # the rest
        "gemma4-e4b-hauhau:q4_k_m": GEMMA,
    }
    # the values every model shares, for a key no table sets
    assert machine.Model() == machine.Model(
        label=None,
        window=None,
        sampling={},
        structured="json",
        structured_think=False,
        instructions_end=None,
    )
    # the gateway, as a process that loads no file has it
    assert gateway.default_model() == gateway.primary_model() == found.chat.default
    assert gateway.label("maternion/spark-x2.6:4b") == "Spark"
    assert gateway.label("gemma4-e4b-hauhau:q4_k_m") == "Gemma 4"
    assert gateway.label("qwen3.5:9b-q4_K_M") == "Qwen 3.5"
    assert gateway.window_for("maternion/spark-x2.6:4b") == 16384
    # Qwen 3.5 was removed from this Mac (7 December): its name is a model in no table
    assert gateway.window_for("qwen3.5:9b") == gateway.DEFAULT_WINDOW


def test_the_default_path_is_the_macs_own():
    assert machine.PATH == (
        Path.home() / "Library" / "Application Support" / "Splash" / "machine.toml"
    )
    assert machine.PATH_ENV == "ASSISTANT_MACHINE"


def test_a_full_file_is_read(named):
    named(this_mac("/engine/draw", "/engine/model"))

    found = machine.load()

    assert found == machine.Machine(
        chat=machine.Chat(),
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
        chat=machine.Chat(),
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
    named('[chat]\ndefault = "gemma4-e4b-hauhau:q4_k_m"\n')

    found = machine.load()

    assert found.pictures is None and found.voice is None
    # a chat value left out keeps its default
    assert found.chat == machine.Chat(default="gemma4-e4b-hauhau:q4_k_m")


def test_an_empty_file_is_the_defaults(named):
    named("")
    assert machine.load() == machine.Machine()


def test_a_model_is_one_table_and_all_of_its_keys_are_optional(named):
    named(
        '[chat]\ndefault = "a/b:1"\n'
        '[chat.models."a/b:1"]\nlabel = "Ab"\nwindow = 4096\n'
        'structured = "tool_call"\nstructured_think = true\n'
        '[chat.models."a/b:1".sampling]\ntemperature = 0.7\nmin_p = 0.05\n'
        '[chat.models."c:2"]\n'
    )

    found = machine.load()

    # the file's models are added to the code's; one the code does not know has the
    # keys the file gives and the shared values for the rest
    assert dict(found.chat.models) == {
        **machine.Chat().models,
        "a/b:1": machine.Model(
            label="Ab",
            window=4096,
            sampling={"temperature": 0.7, "min_p": 0.05},
            structured="tool_call",
            structured_think=True,
        ),
        "c:2": machine.Model(),
    }
    gateway.use_chat(found.chat)
    assert gateway.default_model() == "a/b:1"
    assert (gateway.label("a/b:1"), gateway.window_for("a/b:1")) == ("Ab", 4096)
    assert (gateway.label("c:2"), gateway.window_for("c:2")) == ("C", 16384)
    assert gateway.model_facts("c:2") == machine.Model()
    assert gateway.label("maternion/spark-x2.6:4b") == "Spark"
    assert gateway.window_for("maternion/spark-x2.6:4b") == 16384


def test_a_file_that_gives_spark_only_a_label_keeps_its_sampling_and_shape(named):
    # This Mac's own file names Spark with a label and nothing else.
    named('[chat.models."maternion/spark-x2.6:4b"]\nlabel = "Spark (this Mac)"\n')

    found = machine.load()

    spark = found.chat.models["maternion/spark-x2.6:4b"]
    assert spark == machine.Model(
        label="Spark (this Mac)",
        window=SPARK.window,
        sampling=SPARK.sampling,
        structured=SPARK.structured,
        structured_think=SPARK.structured_think,
    )
    gateway.use_chat(found.chat)
    assert local.sampling_for("maternion/spark-x2.6:4b") == dict(SPARK.sampling)
    # the models the file does not name are the code's
    assert found.chat.models["gemma4-e4b-hauhau:q4_k_m"] == GEMMA


def test_a_key_the_file_gives_replaces_the_codes_and_the_rest_stay(named):
    named(
        '[chat.models."gemma4-e4b-hauhau:q4_k_m"]\nstructured_think = true\n'
        '[chat.models."maternion/spark-x2.6:4b".sampling]\ntemperature = 0.8\n'
    )

    found = machine.load()

    assert found.chat.models["gemma4-e4b-hauhau:q4_k_m"] == replace(
        GEMMA, structured_think=True
    )
    # a sampling table is one key: it replaces the whole of the code's
    assert found.chat.models["maternion/spark-x2.6:4b"] == machine.Model(
        label="Spark", window=16384, sampling={"temperature": 0.8}, structured="json"
    )


def test_a_file_gives_a_model_its_own_end_block_of_the_instructions(named):
    named(
        '[chat.models."gemma4-e4b-hauhau:q4_k_m"]\ninstructions_end = "Be brief."\n'
        '[chat.models."c:2"]\ninstructions_end = "Answer in French."\n'
    )

    found = machine.load()

    # the file's block replaces the code's; the rest of Gemma's facts stay
    assert found.chat.models["gemma4-e4b-hauhau:q4_k_m"] == replace(
        GEMMA, instructions_end="Be brief."
    )
    assert found.chat.models["c:2"] == machine.Model(
        instructions_end="Answer in French."
    )
    gateway.use_chat(found.chat)
    today = clock.date_line()
    assert engine.instructions_for("gemma4-e4b-hauhau:q4_k_m") == (
        f"{engine.INSTRUCTIONS}\n\nBe brief.\n\n{today}"
    )
    assert engine.instructions_for("c:2") == (
        f"{engine.INSTRUCTIONS}\n\nAnswer in French.\n\n{today}"
    )
    assert engine.instructions_for("maternion/spark-x2.6:4b") == (
        f"{engine.INSTRUCTIONS}\n\n{today}"
    )


def test_the_example_names_every_key_of_a_model(named):
    text = EXAMPLE.read_text()
    keys = ("label", "window", "structured", "structured_think", "instructions_end")
    for key in keys:
        assert f"\n{key} = " in text
    assert '[chat.models."maternion/spark-x2.6:4b".sampling]' in text


def test_assistant_machine_is_honoured_over_the_macs_file(tmp_path, monkeypatch, named):
    own = tmp_path / "own.toml"
    own.write_text('[chat]\ndefault = "from-the-macs-file"\n')
    monkeypatch.setattr(machine, "PATH", own)
    named('[chat]\ndefault = "from-the-named-file"\n')

    assert machine.load().chat.default == "from-the-named-file"

    monkeypatch.delenv(machine.PATH_ENV)
    assert machine.load().chat.default == "from-the-macs-file"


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
        (
            ("window = 16384", "window = 16384.0"),
            (
                'In the machine file FILE, chat.models."maternion/spark-x2.6:4b".window must be a whole '
                "number above 0, not 16384.0."
            ),
        ),
        (
            ('label = "Spark"', "label = 4"),
            (
                'In the machine file FILE, chat.models."maternion/spark-x2.6:4b".label must '
                "be text, not 4."
            ),
        ),
        (
            ('default = "maternion/spark-x2.6:4b"', "default = []"),
            "In the machine file FILE, chat.default must be text, not [].",
        ),
        (
            ("window = 16384", "instructions_end = 5"),
            (
                'In the machine file FILE, chat.models."maternion/spark-x2.6:4b".'
                "instructions_end must be text, not 5."
            ),
        ),
        (
            ("window = 16384", "instructions_end = ' '"),
            (
                'In the machine file FILE, chat.models."maternion/spark-x2.6:4b".'
                "instructions_end must be text, not ' '."
            ),
        ),
        (
            ("window = 16384", "structured = 'xml'"),
            (
                'In the machine file FILE, chat.models."maternion/spark-x2.6:4b".structured must be '
                '"json" or "tool_call", not \'xml\'.'
            ),
        ),
        (
            ("window = 16384", "structured = true"),
            (
                'In the machine file FILE, chat.models."maternion/spark-x2.6:4b".structured must be '
                '"json" or "tool_call", not True.'
            ),
        ),
        (
            ("window = 16384", "structured_think = 'yes'"),
            (
                'In the machine file FILE, chat.models."maternion/spark-x2.6:4b".structured_think '
                "must be true or false, not 'yes'."
            ),
        ),
        (
            ("window = 16384", "sampling = 1.0"),
            (
                'In the machine file FILE, chat.models."maternion/spark-x2.6:4b".sampling must be a '
                "table, not 1.0."
            ),
        ),
        (
            ("window = 16384", "sampling = {temperature = 'hot'}"),
            (
                'In the machine file FILE, chat.models."maternion/spark-x2.6:4b".sampling.temperature '
                "must be a number, not 'hot'."
            ),
        ),
        (
            ("window = 16384", "sampling = {top_k = false}"),
            (
                'In the machine file FILE, chat.models."maternion/spark-x2.6:4b".sampling.top_k must '
                "be a number, not False."
            ),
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
        (
            ("window = 16384", "window = 16384\nprovider = 'x'"),
            (
                "The machine file FILE has a key it can not have: "
                'chat.models."maternion/spark-x2.6:4b".provider.'
            ),
        ),
        (
            ('default = "maternion/spark-x2.6:4b"', 'default = "a"\nwindows = 1'),
            "The machine file FILE has a key it can not have: chat.windows.",
        ),
        (
            ("window = 16384", "sampling = {num_ctx = 4096}"),
            (
                "The machine file FILE has a key it can not have: "
                'chat.models."maternion/spark-x2.6:4b".sampling.num_ctx.'
            ),
        ),
        (
            ("window = 16384", "sampling = {seed = 1}"),
            (
                "The machine file FILE has a key it can not have: "
                'chat.models."maternion/spark-x2.6:4b".sampling.seed.'
            ),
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
