"""Direct, instruction-only edits can go to the picture engine on a text-only chat.

Only inspect the user's current message. Questions about the contents of a
picture continue through the usual vision capability check.
"""

import re
from collections.abc import Callable
from pathlib import Path

from assistant import picture_ops
from assistant.agent import number_words
from assistant.conversations import record
from assistant.tools import edits, pictures, registry
from assistant.tools.tool import Failure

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
_VISUAL = re.compile(
    r"\b(?:picture|photo(?:graph)?|image|portrait|background|foreground|sky|"
    r"face|hair|shirt|jacket|colour|color|shadows?|lighting|brightness|"
    r"contrast|saturation|exposure|hue|warmer|cooler|darker|lighter|"
    r"brighter|sharper|black and white|gr[ae]yscale|sepia|transparent|"
    r"red|orange|yellow|green|blue|purple|pink|navy|black|white|"
    r"it look|this look|that look|watercolou?r|cartoon|sketch|cinematic)\b"
)
_FOLLOW = re.compile(
    r"(?:crop|rotate|resize|flip|recolou?r|retouch|sharpen|brighten|"
    r"darken|blur|unblur|upscale|de-?noise|straighten|desaturate)\b"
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


def direct(text: str, *, attached: bool) -> bool:
    """Recognize common imperatives, with narrower follow-ups after a picture."""
    words = " ".join(text.casefold().replace("’", "'").split())
    words = _PREFIX.sub("", words, count=1)
    if _OTHER.search(words) or _NEW.match(words) or _MEDIA.search(words):
        return False
    if _TWEAK.fullmatch(words):
        return True
    return bool(
        _ACTION.match(words)
        and (attached or _FOLLOW.match(words) or _VISUAL.search(words))
    )


def animation(text: str, *, attached: bool) -> bool:
    words = _PREFIX.sub("", " ".join(text.casefold().split()), count=1)
    if not _VIDEO.match(words) or _OTHER.search(words):
        return False
    if re.fullmatch(r"animate(?:,? please)?[.!?]*", words):
        return True
    if not (_MEDIA.search(words) or re.search(r"\b(?:to life|move)\b", words)):
        return False
    return bool(_FROM_PICTURE.search(words) or (attached and not _NEW.match(words)))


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


_CREATE = re.compile(
    r"^(?:generate|create|make|draw|paint|illustrate|render|design|sketch)\b",
    re.IGNORECASE,
)
_NEXT = re.compile(
    r"(?:\s*[,;.!]\s*|\s+(?:and\s+)?then\s+|\s+and\s+)"
    r"(?:(?:and|then|please)\s+)*"
    r"(?P<action>animate\b|bring (?:it|this|that|the (?:image|picture)) to life\b|"
    r"(?:turn|convert|transform|make|use|create|generate)\b(?=[^.!?;]*\b(?:video|clip|movie|animation)\b))",
    re.IGNORECASE,
)
_STILL = re.compile(
    r"\b(?:image|picture|photo(?:graph)?|illustration|sketch|portrait|drawing|painting|still|poster|artwork)\b",
    re.IGNORECASE,
)
_DEFAULT_MOTION = (
    "Keep the composition and add gentle, natural movement with a slow camera push-in."
)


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


def sequence(text: str) -> dict | None:
    """A new still followed by motion in the same message. Never look for a prior source."""
    text = " ".join(text.replace("’", "'").split())
    text = text[_PREFIX.match(text.lower()).end() :]
    if not (verb := _CREATE.match(text)):
        return None
    if re.search(
        r"\b(?:don't|do not|never|without|instead of)\s+(?:also |then )?animat",
        text,
        re.IGNORECASE,
    ):
        return None
    step = _NEXT.search(text)
    if not step:
        return None
    still = text[verb.end() : step.start()].strip(" ,")
    motion = text[step.start("action") :].strip()
    if not still and step["action"].lower() == "animate":
        # "Draw and animate a picture of a fox for eight seconds with falling snow".
        still = text[step.end() :].strip()
        if span := _DURATION.search(still):
            motion = "Animate it " + still[span.start() :]
            still = re.sub(
                r"\s+for$", "", still[: span.start()].rstrip(" ,"), flags=re.IGNORECASE
            )
        elif " with " not in still.lower():
            motion = _DEFAULT_MOTION
    if not still or re.search(
        r"\b(?:video|clip|movie|animation|email|reminder|story|poem|list|script)\b",
        still,
        re.IGNORECASE,
    ):
        return None
    if not (
        _STILL.search(still)
        or verb[0].lower() in {"draw", "paint", "sketch", "illustrate", "render"}
    ):
        return None
    still = re.sub(r"^me\s+", "", still, flags=re.IGNORECASE)
    args = {"description": still, "motion": motion}
    instruction = _DURATION.sub("", motion).rstrip(" ,.!?")
    if re.fullmatch(
        r"animate(?: (?:this|it|that|the (?:image|picture)))?(?: for)?",
        instruction,
        re.IGNORECASE,
    ):
        args["motion"] = _DEFAULT_MOTION
    if (seconds := _seconds(text[step.start() :])) is not None:
        args["seconds"] = seconds
    options = re.split(
        r"\b(?:of|showing|depicting)\b", still, maxsplit=1, flags=re.IGNORECASE
    )[0].lower()
    if size := re.search(r"\b(small|medium|large|high[- ]resolution)\b", options):
        args["size"] = "large" if size[0].startswith("high") else size[0]
    if re.search(r"\b(?:quick|draft)\b", options):
        args["quality"] = "quick"
    return args


def plan(
    message: record.Entry,
    entries: Callable[[], list[record.Entry]],
    db_path: Path,
    *,
    selected: bool,
    scope: tuple[str, ...] | None,
) -> str | dict | None:
    """A scoped first step or a clarification. Keep ordinary chat on its own path."""
    user = message.payload
    text = user["text"].strip()
    attached = bool(user.get("attachments"))
    if not attached and selected:
        return None
    if (
        not attached
        and not user.get("animate")
        and not user.get("edit")
        and (scope is None or pictures.SEQUENCE in scope)
        and (pair := sequence(text))
    ):
        if registry.get(pictures.NAME) is None:
            return "Picture creation isn’t available on this Mac."
        if not registry.asks(pictures.NAME, {}):
            return pictures.OFF
        if registry.get(pictures.SEQUENCE) is None:
            return "Video creation isn’t available on this Mac."
        if (error := registry.check(pictures.SEQUENCE, pair)) is not None:
            return error
        return {"name": pictures.SEQUENCE, "arguments": pair}
    if user.get("animate") or (
        not user.get("edit") and animation(text, attached=attached)
    ):
        name = edits.ANIMATE
    elif (
        user.get("edit") or direct(text, attached=attached) or picture_ops.precise(text)
    ):
        name = edits.NAME
    else:
        return None
    if scope is not None and name not in scope:
        return None
    if not attached:
        try:
            prior = edits.previous(entries(), message, db_path)
        except Failure as exc:
            return edits.SELECT_FRAME if name == edits.ANIMATE else str(exc)
        if not prior:
            return edits.SELECT_FRAME if name == edits.ANIMATE else None
    arguments: dict = {"instruction": text}
    if name == edits.ANIMATE:
        if registry.get(name) is None:
            return "Video creation isn’t available on this Mac."
        if (seconds := _seconds(text)) is not None:
            arguments["seconds"] = seconds
    elif registry.get(name) is None:
        return pictures.OFF if registry.get(pictures.NAME) else edits.UNAVAILABLE
    return {"name": name, "arguments": arguments}
