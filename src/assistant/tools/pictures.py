"""Making a picture for the user: the tool `make_picture`, on the menu only while the app
has a picture engine (`media.jobs`) and pictures are switched on, as a group of its own
(`SOURCE`), at the menu's end. Its wording names each size's side in pixels and each
quality's steps as that engine has them (`machine.Pictures`). While pictures are
switched off, a stand-in of the same name takes its place (`switched_off`): it starts
nothing, and the turn ends with the sentence that says where to switch them on.

A request starts a job and returns at once: the picture is drawn in the background and
appears in the chat when it is done. The turn ends with no words of its own (the
result's ``reply`` is empty) and no other model call: the job's line the page is handed
(the result's ``job``) says it is under way, or where it waits in line. The model reads
that a picture of the description was started (`STARTED_RESULT`), so a later request
can build on it. No time is foretold: how long a picture takes is not known in advance.

It always asks first (its card, `_card`): a picture takes the machine for a while, and
a planted instruction, or a picture the model was shown, could have asked for it. It
runs only inside a turn of a chat (`tool.turn`): the job belongs to that turn. When the
model wrote no words before its request, the turn loop says before the card that it
wrote a prompt (`jobs.SAID_PROMPT`).

In each later request, the recorded result of a request that started a picture is
shown as its job is at that moment (`result_lines`): waiting, the step being drawn
with how long the finished steps took and how long the current one has run, or how it
ended. The record keeps the sentence it was given; a job ended is shown the same way
from then on.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from assistant import machine
from assistant.media import jobs
from assistant.tools import approval_guard, edits, videos
from assistant.tools.tool import Card, Failure, Row, Tool, ToolResult, turn

if TYPE_CHECKING:
    from assistant.conversations.record import Entry

SOURCE = "pictures"
NAME = "make_picture"
SEQUENCE = "make_and_animate_picture"
# The most characters a description may have: room for a long, detailed prompt, and
# well inside what the picture engine reads (2,048 tokens).
MAX_DESCRIPTION = 4000
# The picture's description field. The instruction to build the user's request out into
# a long prompt lives in the tool's description (`DESCRIPTION`), because one model
# (Gemma 4) ignores a field's wording; measured 9 December.
PROMPT = f"The long prompt you wrote for the picture. At most {MAX_DESCRIPTION:,} characters."

# The qualities of the engine the tool was made for (`tools`): a started picture's
# result names its job's quality by them, in the turn that started it and in every
# later request (`result_lines`, which is called without the worker). Before the tool
# is made, none: every job reads as the default quality.
_qualities: Mapping[str, machine.Quality] = {}

DESCRIPTION = (
    "Make a new picture for the user from a description: draw, paint, generate or "
    "create an image, an illustration or a photo-like picture of something. The "
    "picture is square. It is drawn in the background, and appears in the chat when "
    "it is done. Only for making a NEW picture: it can not change a "
    "picture the user attached, and to find a picture or a photo the user already has "
    "(in an email or a file), search for it instead. A question about what something "
    "real looks like is not a request for a picture: answer it in words. "
    "The description you give must be a long prompt you write yourself, at least four "
    "sentences: what the user asked for, then the setting, the light, the colours, "
    "the mood, the viewpoint and the style. Never pass on only the user's few words. "
    "Give a size or a quality only when the user's own message names one; a long "
    "prompt is not a reason for a larger size."
)
# The parameters' wording, with each size's side in pixels and each quality's steps as
# the installed engine has them (`size_wording`, `quality_wording`).
SIZE = (
    "The picture's resolution. 'small' is {small} pixels a side, 'medium' "
    "is {medium} and 'large' is {large}, the highest there is. "
    "Give it only when the user's message asks for a size or a resolution: small, "
    "medium or large, or high resolution, highest, maximum, big or detailed, which all "
    "mean 'large'. Otherwise leave it out, and the picture is small."
)
QUALITY = (
    "How many steps the picture is drawn in. 'normal' is {normal} steps: "
    "the full quality, and there is nothing higher. 'quick' is "
    "{quick} steps: a faster draft. Give 'quick' only when the user's "
    "message asks for a quick, fast or draft picture. Otherwise leave it out, and the "
    "picture is normal."
)


def size_wording(engine: machine.Pictures) -> str:
    """`SIZE`, with the sides `engine` draws each size at."""
    return SIZE.format(**engine.sizes)


def quality_wording(engine: machine.Pictures) -> str:
    """`QUALITY`, with the steps `engine` draws each quality in."""
    return QUALITY.format(
        **{name: quality.steps for name, quality in engine.qualities.items()}
    )


def parameters(engine: machine.Pictures) -> dict:
    """The tool's parameters, as `engine` draws."""
    return {
        "type": "object",
        "properties": {
            "description": {
                "type": "string",
                "description": PROMPT,
            },
            "size": {
                "type": "string",
                "enum": list(machine.SIZES),
                "description": size_wording(engine),
            },
            "quality": {
                "type": "string",
                "enum": list(machine.QUALITIES),
                "description": quality_wording(engine),
            },
        },
        "required": ["description"],
    }


NO_CHAT = "Error: a picture can only be made in a chat."
# The result the model reads when a picture was started, as it is recorded.
STARTED_RESULT = (
    'Started making a picture of "{description}" ({size}, {quality}). It appears in the '
    "chat when it is finished."
)

# A started picture's result as the model reads it later (`result_lines`): which picture
# it is (`PICTURE`), then how its job is now. Only what has happened is said: the step
# being drawn (one after those finished, the step the page shows), the time the
# finished steps took and the time the current one has run, never when it will be done.
PICTURE = 'Picture of "{description}" ({size}, {quality})'
VIDEO = 'Video of "{description}" ({seconds} seconds)'
WAITING_NEXT = "{picture}: waiting, and it is next."
WAITING_BEHIND_ONE = "{picture}: waiting, behind 1 other picture."
WAITING_BEHIND = "{picture}: waiting, behind {ahead} other pictures."
FIRST_STEP = (
    "{picture}: being drawn, on step 1 of {steps}, which also loads the picture model. "
    "It has been running for {running}."
)
ON_STEP = (
    "{picture}: being drawn, on step {current} of {steps} ({finished} finished). "
    "{took} Step {current} has been running for {running}."
)
LAST_STEPS_DONE = (
    "{picture}: being drawn, on step {steps} of {steps}: all its steps are finished, and "
    "the picture is being finished. {took}"
)
TOOK_FIRST = "Step 1 took {first}, as it also loads the picture model."
TOOK_SECOND = (
    "Step 1 took {first}, as it also loads the picture model; step 2 took {each}."
)
TOOK_EACH = (
    "Step 1 took {first}, as it also loads the picture model; steps 2 to {finished} "
    "took about {each} each."
)
DONE = "{picture}: done, it took {took}. It is in the chat."
FAILED = "{picture}: failed. {error}"
CANCELLED = "{picture}: cancelled."


# The stand-in's description and the sentence its turn ends with (`switched_off`).
OFF_DESCRIPTION = (
    "Pictures are switched off in Settings. When the user asks you to draw, paint, "
    "generate or create a picture or an image, call this: it tells them how to switch "
    "pictures on."
)
OFF = "Pictures are off. You can turn them on in Settings, under Pictures."


def _size(size: str | None) -> str:
    return jobs.DEFAULT_SIZE if size is None else size


def _quality(quality: str | None) -> str:
    return jobs.DEFAULT_QUALITY if quality is None else quality


def _check(description: object, size: object = None, quality: object = None) -> None:
    if not isinstance(description, str) or not description.strip():
        raise Failure(
            "Error: make_picture needs a description: what the picture shows."
        )
    if len(description) > MAX_DESCRIPTION:
        raise Failure(
            f"Error: the description has {len(description):,} characters; it can "
            f"have at most {MAX_DESCRIPTION:,}. Describe the picture in fewer words."
        )
    if size is not None and size not in machine.SIZES:
        offered = ", ".join(f"'{name}'" for name in machine.SIZES)
        raise Failure(
            f"Error: there is no size {size!r}. Give one of {offered}, or leave size "
            "out."
        )
    if quality is not None and quality not in machine.QUALITIES:
        offered = ", ".join(f"'{name}'" for name in machine.QUALITIES)
        raise Failure(
            f"Error: there is no quality {quality!r}. Give one of {offered}, or leave "
            "quality out."
        )


def _card(args: dict) -> Card:
    size = _size(args.get("size"))
    quality = _quality(args.get("quality"))
    return Card(
        kind="picture",
        title="Make this picture?",
        action="Make picture",
        rows=(
            Row("Picture", args["description"].strip()),
            Row("Size", size.capitalize()),
            Row("Quality", quality.capitalize()),
        ),
        note=None,
        done="Picture started",
        not_done="Not made",
        failed="Couldn't start the picture",
    )


def _started(job: jobs.Job) -> str:
    """The result recorded for the request that started `job`."""
    if job.kind == jobs.VIDEO and job.source_ids:
        return edits.ANIMATED.format(instruction=job.description, seconds=job.size)
    if job.source_ids:
        return edits.STARTED.format(instruction=job.description)
    return STARTED_RESULT.format(
        description=job.description, size=job.size, quality=_quality_of(job)
    )


def _quality_of(job: jobs.Job) -> str:
    """The job's quality, by the steps of the qualities of the engine the tool was made
    for (`tools`)."""
    return jobs.quality(job, _qualities)


def result_lines(
    thread_id: str | None, entries: Sequence["Entry"], *, db_path: Path
) -> dict[int, str]:
    """For each result among the chat's `entries` of a request that started a picture,
    by its entry id, the line that shows how its job is now (`shown`). No read when
    `entries` hold no result of `NAME` that is not an error; else one read of the chat's
    jobs (`jobs.with_ahead`)."""
    results = [
        entry
        for entry in entries
        if entry.kind == "tool"
        and entry.payload["tool_name"] in (NAME, SEQUENCE, edits.NAME, edits.ANIMATE)
        and not entry.payload["is_error"]
    ]
    if thread_id is None or not results:
        return {}
    found = jobs.with_ahead(thread_id, db_path=db_path)
    return shown(results, found, datetime.now(UTC))


def shown(
    results: Sequence["Entry"], found: list[tuple[jobs.Job, int]], now: datetime
) -> dict[int, str]:
    """The line of each of `results` (results of `NAME`) whose job is among `found`
    (jobs, each with how many are before it while it waits), at the moment `now`. A
    result's job is the one of its turn whose started sentence (`STARTED_RESULT`) is the
    result, taken in the order the jobs were made; a result with no such job (one that
    started nothing, or whose job is gone) has no line."""
    of_turn: dict[str | None, list[tuple[jobs.Job, int]]] = {}
    for job, ahead in found:
        of_turn.setdefault(job.turn_id, []).append((job, ahead))
    lines: dict[int, str] = {}
    for entry in results:
        unmatched = of_turn.get(entry.turn_id, [])
        if entry.payload["tool_name"] == SEQUENCE:
            # One approval has two results. Match the durable link, never the
            # newest image or a video with a similar motion prompt.
            for movie, queue in unmatched:
                if not movie.source_job_id:
                    continue
                pair = next(
                    (j for j in unmatched if j[0].id == movie.source_job_id), None
                )
                if (
                    pair
                    and _sequence_started(pair[0], movie) == entry.payload["result"]
                ):
                    lines[entry.id] = f"{line(*pair, now)} {line(movie, queue, now)}"
                    unmatched.remove(pair)
                    unmatched.remove((movie, queue))
                    break
            continue
        for at, (job, ahead) in enumerate(unmatched):
            if _started(job) == entry.payload["result"]:
                lines[entry.id] = line(job, ahead, now)
                del unmatched[at]
                break
    return lines


def line(job: jobs.Job, ahead: int, now: datetime) -> str:
    """How `job` is at the moment `now`, `ahead` the jobs before it while it waits. A
    video job is named as a video, with its length (`VIDEO`)."""
    if job.kind == jobs.VIDEO:
        picture = VIDEO.format(description=job.description, seconds=job.size)
    elif job.source_ids:
        picture = f'Picture edit "{job.description}"'
    else:
        picture = PICTURE.format(
            description=job.description, size=job.size, quality=_quality_of(job)
        )
    if job.state == "waiting":
        if ahead == 0:
            return WAITING_NEXT.format(picture=picture)
        if ahead == 1:
            return WAITING_BEHIND_ONE.format(picture=picture)
        return WAITING_BEHIND.format(picture=picture, ahead=ahead)
    if job.state == "working":
        if job.source_ids:
            stage = "animating" if job.kind == jobs.VIDEO else "editing a copy"
            return f"{picture}: {stage}, step {min(job.step + 1, job.steps)} of {job.steps}."
        return _working(job, picture, now)
    if job.state == "done":
        return DONE.format(picture=picture, took=_seconds(job.seconds or 0.0))
    if job.state == "failed":
        return FAILED.format(picture=picture, error=job.error or jobs.FAILED)
    return CANCELLED.format(picture=picture)


def _working(job: jobs.Job, picture: str, now: datetime) -> str:
    """A working job's line: the step it is on (one after those finished, at most its
    last), what the finished ones took, and how long the current one has been
    running."""
    ends = job.step_ends
    finished = len(ends)
    since_start = (
        0.0
        if job.started_at is None
        else (now - datetime.fromisoformat(job.started_at)).total_seconds()
    )
    running = _seconds(since_start - (ends[-1] if ends else 0.0))
    if not finished:
        return FIRST_STEP.format(picture=picture, steps=job.steps, running=running)
    first = _seconds(ends[0])
    if finished == 1:
        took = TOOK_FIRST.format(first=first)
    else:
        # the first step is left out: it also loads the picture model
        each = _seconds((ends[-1] - ends[0]) / (finished - 1))
        wording = TOOK_SECOND if finished == 2 else TOOK_EACH
        took = wording.format(first=first, each=each, finished=finished)
    if finished >= job.steps:
        return LAST_STEPS_DONE.format(picture=picture, steps=job.steps, took=took)
    return ON_STEP.format(
        picture=picture,
        current=finished + 1,
        steps=job.steps,
        finished=finished,
        took=took,
        running=running,
    )


def _seconds(seconds: float) -> str:
    """A time that has passed, in whole seconds: '4 s', '1 min 15 s', '2 min'."""
    minutes, rest = divmod(max(0, round(seconds)), 60)
    if not minutes:
        return f"{rest} s"
    return f"{minutes} min {rest} s" if rest else f"{minutes} min"


def _sequence_started(still: jobs.Job, movie: jobs.Job) -> str:
    return (
        f"{_started(still)} Queued a {movie.size}-second video from that picture. "
        f'Motion: "{movie.description}".'
    )


def _sequence_tool(worker: jobs.Worker) -> Tool:
    """Authorize both stages together, before any picture exists."""
    video = worker.video
    assert video is not None
    params = parameters(worker.engine)
    params["properties"].update(
        motion={
            "type": "string",
            "description": "Movement, camera and sound for the video.",
        },
        seconds=videos.PARAMETERS["properties"]["seconds"],
    )
    params["required"].append("motion")

    def check(description, motion, size=None, quality=None, seconds=None):
        _check(description, size, quality)
        if (
            not isinstance(motion, str)
            or not motion.strip()
            or len(motion) > MAX_DESCRIPTION
            or "\x00" in motion
            or "\x00" in description
        ):
            raise Failure(
                "Give a picture prompt and motion of up to 4,000 characters each."
            )
        if seconds is not None and (videos._number(seconds) or 0) <= 0:
            raise Failure("Please give a positive length in seconds.")

    def resolve(description, motion, size=None, quality=None, seconds=None):
        duration = (
            min(video.lengths)
            if seconds is None
            else videos.length(seconds, video.lengths)
        )
        values = (
            description.strip(),
            _size(size),
            _quality(quality),
            motion.strip(),
            duration,
        )
        approval_guard.bind(SEQUENCE, None, *values)
        return values

    def card(args: dict) -> Card:
        description, size, quality, motion, seconds = resolve(**args)
        return Card(
            kind="picture",
            title="Make and animate this picture?",
            action="Make and animate",
            rows=(
                Row("Picture", description),
                Row("Size", size.capitalize()),
                Row("Quality", quality.capitalize()),
                Row("Motion", motion),
                Row("Length", f"{seconds} seconds"),
            ),
            note="Splash will use the new picture as the first frame. Chat and voice pause during the video.",
            done="Picture and video queued",
            not_done="Not made",
            failed="Couldn’t start the picture and video",
        )

    def run(**args) -> ToolResult:
        if (place := turn()) is None:
            raise Failure(NO_CHAT)
        still, movie = worker.add_sequence(*place, *resolve(**args))
        return ToolResult(
            _sequence_started(still, movie),
            {
                "reply": "",
                "jobs": [
                    jobs.page(job, db_path=worker.db_path) for job in (still, movie)
                ],
            },
        )

    return Tool(
        name=SEQUENCE,
        description=(
            "Use only when the user explicitly asks for BOTH a new picture and a video "
            "animated from that same picture. Write separate still and motion prompts. "
            "For a video alone use make_video. Never use an existing picture here."
        ),
        parameters=params,
        run=run,
        asks=True,
        card=card,
        check=check,
        source=SOURCE,
    )


def tools(worker: jobs.Worker, *, can_draw: bool = True) -> tuple[Tool, ...]:
    """The group of tools of `SOURCE`, its jobs made and drawn by `worker`, worded as
    its engine draws. Its engine's qualities are kept for the lines of the started
    pictures' results (`result_lines`)."""
    global _qualities
    _qualities = worker.engine.qualities
    if not can_draw:
        return (edits.tool(worker, SOURCE),)

    def make_picture(
        description: str, size: str | None = None, quality: str | None = None
    ) -> ToolResult:
        place = turn()
        if place is None:
            raise Failure(NO_CHAT)
        thread_id, turn_id = place
        described = description.strip()
        job, _ = worker.add(
            thread_id, turn_id, described, _size(size), _quality(quality)
        )
        return ToolResult(
            _started(job),
            {"reply": "", "job": jobs.page(job, db_path=worker.db_path)},
        )

    return (
        *((_sequence_tool(worker),) if worker.video else ()),
        edits.tool(worker, SOURCE),
        Tool(
            name=NAME,
            description=DESCRIPTION,
            parameters=parameters(worker.engine),
            run=make_picture,
            asks=True,
            card=_card,
            check=_check,
            source=SOURCE,
        ),
    )


def switched_off() -> tuple[Tool, ...]:
    """The group of `SOURCE` while pictures are switched off: a stand-in `make_picture`
    that starts nothing and has code end the turn with `OFF` (its result's ``reply``),
    with no other model call: left to word it, a model answered empty. It takes no
    arguments, and a request that carries some (a description copied from an earlier
    picture's request) is recorded without them, so it runs all the same."""

    def make_picture() -> ToolResult:
        return ToolResult(OFF, {"reply": OFF})

    def settle(args: dict, waiting: dict | None) -> tuple[str, dict]:
        return NAME, {}

    return (
        Tool(
            name=NAME,
            description=OFF_DESCRIPTION,
            parameters={"type": "object", "properties": {}, "required": []},
            run=make_picture,
            asks=False,
            settle=settle,
            source=SOURCE,
        ),
    )
