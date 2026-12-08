"""Making a picture for the user: the tool `make_picture`, on the menu only while the app
has a picture engine (`media.jobs`), as a group of its own (`SOURCE`), at the menu's end.

A request starts a job and returns at once: the picture is drawn in the background and
appears in the chat when it is done. The turn ends with the tool's own sentence (the
result's ``reply``: how long it takes, or that it waits behind others), with no other
model call, and the page is handed the job (the result's ``job``). The model reads that
a picture of the description was started, so a later request can build on it.

It does not ask: the user asked for the picture. In a turn that has read text written
by others it asks after all (`Tool.asks_once_tainted`), since a planted instruction
could have asked for it. It runs only inside a turn of a chat (`tool.turn`): the job
belongs to that turn.
"""

from assistant.media import jobs
from assistant.tools.tool import Card, Failure, Row, Tool, ToolResult, turn

SOURCE = "pictures"
MAX_DESCRIPTION = 1000  # the most characters a description may have

DESCRIPTION = (
    "Make a new picture for the user from a description: draw, paint, generate or "
    "create an image, an illustration or a photo-like picture of something. The "
    "picture is square. It takes from half a minute to a few minutes, by its size, "
    "and then appears in the chat. Only for making a NEW picture: it can not change a "
    "picture the user attached, and to find a picture or a photo the user already has "
    "(in an email or a file), search for it instead. A question about what something "
    "real looks like is not a request for a picture: answer it in words."
)
_SIDES = jobs.SIZES
_STEPS = jobs.QUALITIES
SIZE = (
    f"The picture's resolution. 'small' is {_SIDES['small']} pixels a side, 'medium' "
    f"is {_SIDES['medium']} and 'large' is {_SIDES['large']}, the highest there is. "
    "Give it only when the user's message asks for a size or a resolution: small, "
    "medium or large, or high resolution, highest, maximum, big or detailed, which all "
    "mean 'large'. Otherwise leave it out, and the picture is small."
)
QUALITY = (
    f"How many steps the picture is drawn in. 'normal' is {_STEPS['normal']} steps: "
    "the full quality, and there is nothing higher. 'quick' is "
    f"{_STEPS['quick']} steps: a faster draft. Give 'quick' only when the user's "
    "message asks for a quick, fast or draft picture. Otherwise leave it out, and the "
    "picture is normal."
)
PARAMETERS = {
    "type": "object",
    "properties": {
        "description": {
            "type": "string",
            "description": "What the picture shows, in the user's words, with any "
            "style they asked for.",
        },
        "size": {
            "type": "string",
            "enum": list(jobs.SIZES),
            "description": SIZE,
        },
        "quality": {
            "type": "string",
            "enum": list(jobs.QUALITIES),
            "description": QUALITY,
        },
    },
    "required": ["description"],
}

STARTED = "Making your picture. It should take about {about}."
BEHIND_ONE = "Your picture is in line behind another one."
BEHIND = "Your picture is in line behind {ahead} others."
NO_CHAT = "Error: a picture can only be made in a chat."


def about(seconds: int) -> str:
    """A duration as the person reads it, to the nearest 5 seconds: '40 s',
    '1 min 15 s', '2 min'."""
    rounded = 5 * round(seconds / 5)
    minutes, rest = divmod(rounded, 60)
    if not minutes:
        return f"{rest} s"
    return f"{minutes} min {rest} s" if rest else f"{minutes} min"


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
    if size is not None and size not in jobs.SIZES:
        offered = ", ".join(f"'{name}'" for name in jobs.SIZES)
        raise Failure(
            f"Error: there is no size {size!r}. Give one of {offered}, or leave size "
            "out."
        )
    if quality is not None and quality not in jobs.QUALITIES:
        offered = ", ".join(f"'{name}'" for name in jobs.QUALITIES)
        raise Failure(
            f"Error: there is no quality {quality!r}. Give one of {offered}, or leave "
            "quality out."
        )


def _card(args: dict) -> Card:
    size = _size(args.get("size"))
    quality = _quality(args.get("quality"))
    return Card(
        kind="other",
        title="Make this picture?",
        action="Make picture",
        rows=(
            Row("Picture", args["description"].strip()),
            Row("Size", size.capitalize()),
            Row("Quality", quality.capitalize()),
        ),
        note=f"About {about(jobs.about_seconds(size, quality))}.",
        done="Picture started",
        not_done="Not made",
        failed="Couldn't start the picture",
    )


def tools(worker: jobs.Worker) -> tuple[Tool, ...]:
    """The group of tools of `SOURCE`, its jobs made and drawn by `worker`."""

    def make_picture(
        description: str, size: str | None = None, quality: str | None = None
    ) -> ToolResult:
        place = turn()
        if place is None:
            raise Failure(NO_CHAT)
        thread_id, turn_id = place
        described = description.strip()
        job, ahead = worker.add(
            thread_id, turn_id, described, _size(size), _quality(quality)
        )
        drawn = jobs.quality(job)
        if ahead == 0:
            reply = STARTED.format(about=about(jobs.about_seconds(job.size, drawn)))
        elif ahead == 1:
            reply = BEHIND_ONE
        else:
            reply = BEHIND.format(ahead=ahead)
        return ToolResult(
            f'Started making a picture of "{described}" ({job.size}, {drawn}). It '
            "appears in the chat when it is finished.",
            {"reply": reply, "job": jobs.page(job, db_path=worker.db_path)},
        )

    return (
        Tool(
            name="make_picture",
            description=DESCRIPTION,
            parameters=PARAMETERS,
            run=make_picture,
            asks=False,
            asks_once_tainted=True,
            card=_card,
            check=_check,
            source=SOURCE,
        ),
    )
