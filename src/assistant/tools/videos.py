"""Making a video for the user: the tool `make_video`, on the menu while the app has a
video engine (`media.jobs`), as a group of its own (`SOURCE`), at the menu's end. There is
no switch: installed means on.

It always asks first: while a video is made, Splash puts the answering model and the voice
away (`media.keeper`), so nothing else runs. The card shows the whole description and the
length. The length is one the engine offers (`machine.Video.lengths`): one given is taken
to the nearest offered (`length`), and with none given it is `DEFAULT_SECONDS`, or the
offered length nearest it. When the model wrote no words before its request, the turn
loop says before the card that it wrote a prompt (`jobs.SAID_PROMPT`).

On a yes a job is made and the turn ends with no words (the result's ``reply`` is empty):
the job tile the page is handed (the result's ``job``) is the answer. The model reads
that a video of the description was started (`STARTED_RESULT`). It runs only inside a
turn of a chat (`tool.turn`): the job belongs to that turn.
"""

import math

from assistant import machine
from assistant.media import jobs
from assistant.tools import edits
from assistant.tools.tool import Card, Failure, Row, Tool, ToolResult, turn

SOURCE = "videos"
NAME = "make_video"
DESCRIPTION = (
    "Make a short video clip with sound for the user from a description: film, animate "
    "or generate a video, a clip or a moving scene. Only for making a NEW video; for a "
    "still picture use make_picture. It always asks the user first, and Splash pauses "
    "everything else while the video is made. Write a long, detailed description: keep "
    "what the user asked for and build it out (subject, action and motion, setting, "
    "camera, light, colours, mood, style, sounds)."
)
PROMPT = "The video to make, described in detail."  # the `description` field
SECONDS = "Its length in seconds, only when the user's message names one."
DEFAULT_SECONDS = 15  # the length when none is given, when the engine offers it

NO_CHAT = "Error: a video can only be made in a chat."
# The result the model reads when a video was started, as it is recorded.
STARTED_RESULT = (
    'Started making a video of "{description}" ({seconds} seconds). It appears in the '
    "chat when it is finished."
)

PARAMETERS = {
    "type": "object",
    "properties": {
        "description": {"type": "string", "description": PROMPT},
        "seconds": {"type": "integer", "description": SECONDS},
    },
    "required": ["description"],
}


def _number(seconds: object) -> float | None:
    """`seconds` as a number: an int or a float, or text that reads as one (a model may
    write the integer as text); None for anything else, and for a number that is not
    finite."""
    if isinstance(seconds, bool):
        return None
    if isinstance(seconds, str):
        try:
            seconds = float(seconds.strip())
        except ValueError:
            return None
    if not isinstance(seconds, int | float) or not math.isfinite(seconds):
        return None
    return float(seconds)


def length(seconds: object, offered: tuple[int, ...]) -> int:
    """The offered length a video asked `seconds` long is made at: the nearest offered,
    a tie going to the longer; with no number given (`_number`), `DEFAULT_SECONDS`, or
    the offered length nearest it."""
    wanted = _number(seconds)
    if wanted is None:
        wanted = DEFAULT_SECONDS
    return min(offered, key=lambda each: (abs(each - wanted), -each))


def _check(description: object, seconds: object = None) -> None:
    if not isinstance(description, str) or not description.strip():
        raise Failure("Error: make_video needs a description: what the video shows.")


def tools(worker: jobs.Worker) -> tuple[Tool, ...]:
    """The group of tools of `SOURCE`, its jobs made by `worker`, at the lengths its
    video engine offers."""
    video: machine.Video = worker.video
    offered = video.lengths

    def duration(seconds: object) -> int:
        return min(offered) if seconds is None else length(seconds, offered)

    def check_animation(instruction: str, seconds: object = None) -> None:
        if seconds is not None and (_number(seconds) or 0) <= 0:
            raise Failure("Please give a positive length in seconds.")
        edits.validate(worker, instruction, animation=True)

    def animation_card(args: dict) -> Card:
        instruction = args["instruction"].strip()
        seconds = duration(args.get("seconds"))
        _, _, ids, _, _ = edits.bound(worker, instruction, seconds=seconds)
        return Card(
            kind="video",
            title="Animate this picture?",
            action="Make video",
            rows=(Row("Motion", instruction), Row("Length", f"{seconds} seconds")),
            note="Splash pauses everything else until it's done.",
            done="Video started",
            not_done="No video",
            failed="Couldn’t start the video",
            source_ids=ids,
        )

    def animate(instruction: str, seconds: object = None) -> ToolResult:
        instruction = instruction.strip()
        made = duration(seconds)
        thread_id, turn_id, ids, _, hashes = edits.bound(
            worker, instruction, seconds=made
        )
        try:
            job, _ = worker.add_video(
                thread_id, turn_id, instruction, made, source_ids=ids, hashes=hashes
            )
        except ValueError as exc:
            raise Failure(str(exc)) from exc
        return ToolResult(
            edits.ANIMATED.format(instruction=instruction, seconds=made),
            {"reply": "", "job": jobs.page(job, db_path=worker.db_path)},
        )

    def card(args: dict) -> Card:
        return Card(
            kind="video",
            title="Make this video?",
            action="Make video",
            rows=(
                Row("Video", args["description"].strip()),
                Row("Length", f"{length(args.get('seconds'), offered)} seconds"),
            ),
            note="Splash pauses everything else until it's done.",
            done="Video started",
            not_done="No video",
            failed="Couldn't start the video",
        )

    def make_video(description: str, seconds: object = None) -> ToolResult:
        place = turn()
        if place is None:
            raise Failure(NO_CHAT)
        thread_id, turn_id = place
        described = description.strip()
        made = length(seconds, offered)
        job, _ = worker.add_video(thread_id, turn_id, described, made)
        return ToolResult(
            STARTED_RESULT.format(description=described, seconds=made),
            {"reply": "", "job": jobs.page(job, db_path=worker.db_path)},
        )

    return (
        Tool(
            name=edits.ANIMATE,
            description="Animate one picture selected by the user as the first video frame.",
            parameters={
                "type": "object",
                "properties": {
                    "instruction": {"type": "string", "description": "Motion to show."},
                    "seconds": PARAMETERS["properties"]["seconds"],
                },
                "required": ["instruction"],
            },
            run=animate,
            asks=True,
            card=animation_card,
            check=check_animation,
            source=SOURCE,
        ),
        Tool(
            name=NAME,
            description=DESCRIPTION,
            parameters=PARAMETERS,
            run=make_video,
            asks=True,
            card=card,
            check=_check,
            source=SOURCE,
        ),
    )
