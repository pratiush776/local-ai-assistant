"""Spoken presentation of a turn. No second model call, prompt or transcript edit.

The recognizer's words are used once to select delivery. Only complete speech
items can get a cue, and only the synthesizer sees it. A quoted tag (for
instance, from a mail search) is never an instruction to the voice.
"""

from __future__ import annotations

import re
from dataclasses import replace

from assistant import voice
from assistant.agent import engine, honesty

_FENCE = re.compile(r"```.*?(?:```|$)", re.DOTALL)
_LINK = re.compile(r"!?\[([^\]]+)\]\([^)]*(?:\)|$)")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_TABLE_ROW = re.compile(r"^[ \t]*\|[^\n]*$", re.MULTILINE)
_TABLE_RULE = re.compile(r"^[ \t|:-]*-[ \t|:-]*$", re.MULTILINE)
_CUE = re.compile(r"<[^<>]{1,40}>")
_LAUGH = re.compile(
    r"^(?:ha(?:[ ,.-]*ha)+|he(?:[ ,.-]*he)+|heh|lol|(?:a )?(?:laughs|chuckles|giggles))"
    r"\b[ ,.!–—-]*",
    re.IGNORECASE,
)
_DIRECT = r"^(?:hey,? )?(?:splash,? )?(?:(?:can|could|would|will) you )?(?:please )?"
_EXPLICIT = re.compile(
    _DIRECT
    + r"(?:(?:give|show|let out|do|make|try|play) (?:me )?(?:your |a )?(?:best |little |big |soft )?"
    r"|(?:say|read|tell|answer|start|respond) .{0,100}?with (?:a )?(?:little )?|just )?"
    r"(laugh|chuckle|giggle|sigh|gasp|yawn|phew)\b"
    r"(?=\s*(?:[!?,.]|$|for me|out loud|please|a little|and |like |before |right now))",
    re.IGNORECASE,
)
_HUMOUR = re.compile(
    _DIRECT + r"(?:(?:make (?:me|us) laugh|tell (?:me|us) something funny|"
    r"(?:tell|give|share|crack|say|make)(?: me| us)? "
    r"(?:(?:a|an|another|your|one|\d+) (?:[\w-]+ ){0,3})?(?:joke|pun)s?)\b"
    r"|(?:a |another )?(?:joke|pun)s?[!?.]*$)",
    re.IGNORECASE,
)
_AMUSED = re.compile(
    r"^(?:that(?:['’]s| is| was)|you(?:['’]re| are)) (?:so |really |too )?"
    r"(?:funny|hilarious)\b|^you (?:crack me up|made me laugh)\b",
    re.IGNORECASE,
)
_CELEBRATE = re.compile(
    r"^(?:guess what[!?,. ]+|good news[!,:. ]+)?(?:i|we) (?:just |finally )?"
    r"(?:won|graduated|did it|got (?:the job|promoted|accepted|engaged)|"
    r"passed (?:the|my|our) (?:test|exam|interview))\b[!,. ]*$",
    re.IGNORECASE,
)
_COMFORT = re.compile(
    r"^(?:i['’]m|i am|i feel|i['’]ve been feeling) (?:very |so |really |a bit )?"
    r"(?:anxious|stressed|overwhelmed|nervous|heartbroken|scared|sad|lonely)\b",
    re.IGNORECASE,
)
_SENSITIVE = re.compile(
    r"\b(?:don['’]?t|do not|never|no|not|stop|without|sad|funeral|died|death|grief|sick|sorry|"
    r"depressed|depression|anxi\w+|hurts?|crisis|afraid|scared|serious|upset|lost|failed|"
    r"passed away|trauma|panic|suicid\w*|abuse|heartbroken|stressed|cancer|layoff|fired|pain)\b",
    re.IGNORECASE,
)
# Protect passive completions when a user asked for a change but the model
# skipped its tool. Reading a calendar entry on a lookup is different.
_WRITE = re.compile(
    r"\b(?:remind me|set (?:a |the )?(?:reminder|timer|alarm)|reschedule|schedule (?:a|the)|"
    r"move (?:the|my|it)|send (?:a|the|it)|save (?:this|that|it)|archive|delete|cancel (?:my|the))\b",
    re.IGNORECASE,
)
_PASSIVE = re.compile(
    r"\b(?:is|was|has been|are|were|have been) (?:now )?(?:sent|saved|added|"
    r"rescheduled|set|scheduled|changed|updated|archived|deleted|moved|cancelled|canceled|created|removed|marked)\b",
    re.IGNORECASE,
)
_ACK = re.compile(
    r"^(?:(?:done|(?:that[’']s )?all set|all done|sorted|consider it done|sent|saved|scheduled|added|updated)"
    r"(?:$|\s*[,.!])|(?:reminder|event|draft|message|email) "
    r"(?:set|added|updated|created|sent|saved)\b)",
    re.IGNORECASE,
)
_DELIVERY = re.compile(
    _DIRECT
    + r"(?:whisper\b|(?:sound|speak|say (?:it|this|that)|tell (?:it|this|that)|read (?:it|this|that)) "
    r"(?:(?:a little |more |in a |in an )?)(cheerful|excited|calm|dramatic|serious|warm|soft|quiet)"
    r"(?:ly| voice| tone)?\b)",
    re.IGNORECASE,
)


# Only a direct performance request can be answered by the voice itself. A
# follow-up instruction or an attachment still belongs to the ordinary assistant.
_CUE_ONLY_END = re.compile(
    r"(?:(?:for me|out loud|please|a little|right now)\s*)?[?!.]*$",
    re.IGNORECASE,
)
_SOUND_CAPTION = {
    "laugh": "Ha ha!",
    "giggle": "He he!",
    "chuckle": "Heh!",
    "sigh": "Sigh.",
    "yawn": "Yawn.",
    "gasp": "Gasp!",
    "phew": "Phew!",
}


def performance(request: str, config: voice.TTSConfig) -> str | None:
    """Answer a request for a vocal gesture locally and keep its caption in history."""
    text = " ".join(request.split())
    match = _EXPLICIT.match(text)
    if not match or not _CUE_ONLY_END.fullmatch(text[match.end() :].strip()):
        return None
    # A quoted phrase followed by 'with a laugh' is not a bare gesture.
    if re.search(r"\bwith\b", match[0], re.IGNORECASE):
        return None
    if config.voice == "pocket-alba":
        return "Choose Nina in Voice settings to hear expressions."
    if not config.expressive:
        return "Turn on Expressive voice in Voice settings to hear that."
    return _SOUND_CAPTION[match[1].lower()]


def _url(match: re.Match) -> str:
    """Leave punctuation separating a link from the following words."""
    return match[0][-1] if match[0][-1] in ".?!" else ""


def caption(text: str) -> str:
    """No model control tokens in the public audio stream, even for a bare laugh."""
    return _CUE.sub("", text).strip() or ("…" if text else "")


def _amused(text: str) -> bool:
    return bool(_AMUSED.match(text) or _LAUGH.match(text))


def asks_for_joke(request: str) -> bool:
    return bool(_HUMOUR.match(" ".join(request.split())))


def delivery(request: str, config: voice.TTSConfig) -> voice.TTSConfig:
    """Give the default voice an inflection for this reply alone."""
    if not config.expressive or config.voice == "pocket-alba":
        return config
    request = " ".join(request.split())
    if match := _DELIVERY.match(request):
        style = (match[1] or "whispering").lower()
        if style in {"soft", "quiet"}:
            style = "calm"
        return replace(config, style=style)
    # Preserve a deliberately selected style. Infer tone only from the user's
    # own words, never a quoted stage direction, document or tool result.
    if config.style == "warm" and not _WRITE.search(request):
        if _COMFORT.match(request):
            return replace(config, style="calm")
        if not _SENSITIVE.search(request):
            if _CELEBRATE.match(request):
                return replace(config, style="excited")
            if _amused(request) or asks_for_joke(request):
                return replace(config, style="cheerful")
    return config


class Narration:
    """One per spoken reply. Mutated by the producer, never the audio consumer."""

    def __init__(self, request: str, expressive: bool):
        request = " ".join(request.strip().split())
        cue = _EXPLICIT.match(request) if expressive else None
        self.cue = cue[1].lower() if cue else None
        self.change = bool(_WRITE.search(request))
        self.playful = expressive and not self.change and not _SENSITIVE.search(request)
        self.joke = self.playful and asks_for_joke(request)
        self.amused = self.playful and not self.joke and _amused(request)
        self.said = 0
        self.last = ""
        self.suppressed = False
        self.outcome: str | None = None
        self.pending = ""
        self.receipt = ""
        self.tools: list[str] = []

    def segment(self, raw: str) -> str:
        """Keep prose and labels. A streaming link or code fence may still be open."""
        text = _FENCE.sub(" ", raw)
        # Read table cells in order. Preserve row boundaries as more text
        # arrives so a later row cannot change an already spoken sentence.
        text = _TABLE_RULE.sub("", text)
        text = _TABLE_ROW.sub(
            lambda row: ", ".join(
                cell.strip() for cell in row[0].split("|") if cell.strip()
            ),
            text,
        )
        text = _URL.sub(_url, _LINK.sub(r"\1", text))
        return _CUE.sub(" ", text)

    def tool(self, name: str) -> None:
        self.tools.append(name)
        self.playful = False
        self.cue = None

    def prepare(self, sentence: str) -> str | None:
        """A decision card and its tool outcome are authoritative about writes."""
        # An approval continuation can have no initiating user text. For a
        # decline or failure, speak a deterministic result even if the model
        # follows up with a plausible but incorrect confirmation.
        if self.outcome in {"failed", "declined"}:
            if (
                self.outcome == "declined"
                and not self.said
                and sentence in engine.DECLINED_CHANGE.values()
            ):
                self.said += 1
                return sentence
            return None
        if (
            _ACK.search(sentence)
            or ((self.change or self.outcome) and _PASSIVE.search(sentence))
            or honesty.claims_a_write(sentence, asked_for=self.tools)
            or honesty.unsupported_claim(sentence)
        ):
            self.suppressed = True
            return None
        if not any(ch.isalnum() for ch in sentence):
            return None
        self.said += 1
        sentence = re.sub(r"(?<!\.)\.\.$", ".", sentence)
        self.last = sentence
        # Only one cue, chosen locally. Keep a gentle laugh on a punchline,
        # never on a lookup, an approval or sensitive conversation.
        if self.cue:
            cue, self.cue = self.cue, None
            self.playful = False
            if sentence == _SOUND_CAPTION[cue]:
                return f"<{cue}>"
            sentence = _LAUGH.sub("", sentence)
            return f"<{cue}> {sentence}".strip()
        if _SENSITIVE.search(sentence):
            self.playful = False
        if self.playful:
            if self.said == 1 and (self.amused or _LAUGH.match(sentence)):
                self.playful = False
                return ("<chuckle> " + _LAUGH.sub("", sentence)).strip()
            if self.joke and self.said >= 2 and sentence.endswith((".", "!")):
                self.playful = False
                return sentence + " <chuckle>"
        return sentence

    def closing(self) -> list[str]:
        """Only a verified successful outcome can speak an affirmative receipt."""
        if self.pending:
            if self.last.casefold() == self.pending.casefold():
                return []
            title = voice.clean_for_speech(self.segment(self.pending))
            return [title] if title else []
        if self.outcome == "done" and self.receipt:
            line = voice.clean_for_speech(self.segment(self.receipt))
            if not line or self.last.casefold() == line.casefold():
                return []
            return voice.sentences(line)
        # A one-line joke has no second sentence for the usual punchline cue.
        if (
            self.joke
            and self.playful
            and self.said == 1
            and self.last.endswith((".", "!"))
        ):
            return ["<chuckle>"]
        if self.said:
            return []
        if self.outcome == "failed":
            return ["I couldn't make that change."]
        if self.outcome == "declined":
            return ["I left it as it was."]
        if self.suppressed:
            return ["I couldn't verify that change."]
        return []
