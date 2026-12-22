"""A message with a picture to edit or to turn into a video goes to the picture engine,
also with a chat model that sees no pictures.

Only the message that carries the picture, or that the person marked as an edit or a
video, is read here (`plan`): one of words alone is the model's, which has a tool for
it. Questions about the contents of a picture go through the usual vision check.
"""

import re

from assistant import picture_ops
from assistant.agent import number_words
from assistant.conversations import record
from assistant.tools import edits, pictures, registry

_PREFIX = re.compile(
    r"^(?:hey splash[, ]+|splash[, ]+)?(?:(?:can|could|would|will) you |"
    r"i(?:'d like| want| need) you to )?(?:please |now |just |also |actually,? |then ){0,3}"
)
_ACTION = re.compile(
    r"(?:edit|retouch|crop|rotate|resize|flip|mirror|straighten|recolou?r|"
    r"upscale|de-?noise|sharpen|brighten|lighten|darken|blur|unblur|"
    r"enhance|restore|desaturate|saturate|convert|remove|erase|replace|"
    r"change|swap|adjust|improve|fix|clean up|combine|merge|blend|put|"
    r"turn|make|add|give|apply|reduce|increase|decrease|boost|soften|"
    r"move|paint|extend|transform|keep|use|take out|cut out)\b"
)
_TWEAK = re.compile(
    r"(?:(?:a (?:little|bit)|slightly|even|much) )?(?:more |less )?"
    r"(?:warm(?:er)?|cool(?:er)?|bright(?:er)?|dark(?:er)?|light(?:er)?|"
    r"sharp(?:er)?|saturated|contrast|black and white|gr[ae]yscale|sepia)"
    r"(?:,? please)?[.?!]*"
)
_OTHER = re.compile(
    r"\b(?:reminders?|events?|calendar|meetings?|schedule|tasks?|emails?|"
    r"mail|draft|summari[sz]e|contacts?|shopping list|appointments?|"
    r"send|translate|transcribe|describe|explain|search|look up|tell me|"
    r"how to|how (?:do|would|can)|don't edit|do not edit|caption|poem|story|"
    r"identify|recognize|read|answer|solve|what|who|where|why)\b"
)
_NEW = re.compile(
    r"(?:(?:make|give)(?: me)? (?:a |an |another |one )(?:new )?"
    r"(?:picture|photo|image|drawing|video|movie|clip|list) of|"
    r"use (?:this|these|it) to (?:find|calculate|write|tell|help)|add (?:these|up))\b"
)
_MEDIA = re.compile(
    r"\b(?:videos?|clips?|movies?|animations?|animate|motion(?! blur))\b"
)
_VIDEO = re.compile(
    r"(?:animate|turn|make|use|create|generate|convert|bring|add|give|put|transform)\b"
)
_FROM_PICTURE = re.compile(
    r"\b(?:(?:this|that|attached|my|the|the last|the previous) (?:picture|photo|image|portrait)"
    r"|(?:from|of|using|with|out of) (?:this|that|it)|(?:this|that|it) into)\b"
    r"|^(?:animate|bring|turn|make|give|transform|convert) (?:this|that|it)\b"
)
_NUMBER_WORD = "(?:" + "|".join(w for w in number_words.VALUES if " " not in w) + ")"
_DURATION = re.compile(
    rf"\b(\d{{1,5}}(?:\.\d+)?|{_NUMBER_WORD}(?:[ -]{_NUMBER_WORD})?(?=[ -]))"
    r"[ -]*(?:s|sec(?:ond)?s?)\b",
    re.IGNORECASE,
)


def direct(text: str) -> bool:
    """Whether the words beside an attached picture ask for an edit of it: a common
    imperative and nothing that is not about the picture."""
    words = " ".join(text.casefold().replace("’", "'").split())
    words = _PREFIX.sub("", words, count=1)
    if _OTHER.search(words) or _NEW.match(words) or _MEDIA.search(words):
        return False
    return bool(_TWEAK.fullmatch(words) or _ACTION.match(words))


def animation(text: str) -> bool:
    """Whether the words beside an attached picture ask for a video of it."""
    words = _PREFIX.sub("", " ".join(text.casefold().split()), count=1)
    if not _VIDEO.match(words) or _OTHER.search(words):
        return False
    if re.fullmatch(r"animate(?:,? please)?[.!?]*", words):
        return True
    if not (_MEDIA.search(words) or re.search(r"\b(?:to life|move)\b", words)):
        return False
    return bool(_FROM_PICTURE.search(words) or not _NEW.match(words))


def _seconds(text: str) -> float | None:
    words = text.casefold()
    for match in _DURATION.finditer(words):
        token = match[1].replace("-", " ")
        if token[0].isdigit():
            return float(token)
        if token in number_words.VALUES:
            return number_words.VALUES[token]
        if token.split()[-1] in number_words.VALUES:
            return number_words.VALUES[token.split()[-1]]
    return None


def apply_quality(request: dict, text: str, default: str) -> None:
    """Resolve the preference once, before recording the exact request for approval.

    Read explicit quality words from the person's request, never the model's
    expanded description. An edit has its own schedule.
    """
    if request["name"] not in (pictures.NAME, pictures.SEQUENCE):
        return
    args = request["arguments"]
    if "description" not in args:  # the disabled tool accepts no parameters
        return
    quality = re.search(
        r"\b(?:use |using |quality[:=] *)(normal|quick)\b(?=$|[.,!?;]| for | please\b)"
        r"|\b(normal|full|high|best|quick|fast|draft)[ -]"
        r"(?:quality|mode|draft|picture|image|illustration|drawing|photo|portrait|sketch)\b",
        text,
        re.IGNORECASE,
    )
    if quality:
        choice = (quality[1] or quality[2]).lower()
        args["quality"] = "quick" if choice in {"quick", "fast", "draft"} else "normal"
    elif not args.get("quality") and default == "quick":
        args["quality"] = default


def plan(message: record.Entry, *, scope: tuple[str, ...] | None) -> str | dict | None:
    """The first step of a message that carries files, or the sentence that says what is
    missing: an edit or a video of its picture, when the person marked it as one or its
    words ask for it. None leaves it to the model."""
    user = message.payload
    text = user["text"].strip()
    if user.get("animate") or (not user.get("edit") and animation(text)):
        name = edits.ANIMATE
    elif user.get("edit") or direct(text) or picture_ops.precise(text):
        name = edits.NAME
    else:
        return None
    if scope is not None and name not in scope:
        return None
    arguments: dict = {"instruction": text}
    if name == edits.ANIMATE:
        if registry.get(name) is None:
            return "Video creation isn’t available on this Mac."
        if (seconds := _seconds(text)) is not None:
            arguments["seconds"] = seconds
    elif registry.get(name) is None:
        return pictures.OFF if registry.get(pictures.NAME) else edits.UNAVAILABLE
    return {"name": name, "arguments": arguments}
