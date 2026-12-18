"""Spoken presentation of a turn. No second model call, prompt or transcript edit.

The recognizer's words are used once to select delivery. Only complete speech
items can get a cue, and only the synthesizer sees it. A quoted tag (for
instance, from a mail search) is never an instruction to the voice.
"""

from __future__ import annotations

import re
from dataclasses import replace
from itertools import islice

from assistant import voice
from assistant.agent import engine, honesty

_FENCE = re.compile(r"```.*?(?:```|$)", re.DOTALL)
_LINK = re.compile(r"!?\[([^\]]+)\]\([^)]*(?:\)|$)")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_TABLE = re.compile(r"^\s*\|.*\|.*$", re.MULTILINE)
_LIST = re.compile(r"^\s*(?:[-*•]|\d{1,3}[.)])\s+", re.MULTILINE)
_CUE = re.compile(r"<[^<>]{1,40}>")
_LAUGH = re.compile(
    r"^(?:ha(?:[ ,.-]*ha)+|he(?:[ ,.-]*he)+|heh|lol|(?:a )?(?:laughs|chuckles|giggles))"
    r"\b[ ,.!–—-]*",
    re.IGNORECASE,
)
_EXPLICIT = re.compile(
    r"^(?:hey,? )?(?:splash,? )?(?:(?:can|could|would|will) you )?(?:please )?"
    r"(?:(?:give|show|let out|do|make|try|play) (?:me )?(?:your |a )?(?:best |little |big |soft )?"
    r"|(?:say|read|tell|answer|start|respond) .{0,100}?with (?:a )?(?:little )?|just )?"
    r"(laugh|chuckle|giggle|sigh|gasp|yawn|phew)\b"
    r"(?=\s*(?:[!?,.]|$|for me|out loud|please|a little|and |like |before |right now))",
    re.IGNORECASE,
)
_HUMOUR = re.compile(
    r"\b(?:joke|pun|make me laugh|tell me something funny)\b", re.IGNORECASE
)
_SENSITIVE = re.compile(
    r"\b(?:don['’]?t|do not|never|no|stop|without|sad|funeral|died|death|grief|sick|sorry|"
    r"depressed|depression|anxi\w+|hurts?|crisis|afraid|scared|serious|upset|lost|failed)\b",
    re.IGNORECASE,
)
_FULL = re.compile(
    r"\b(?:read|say|recite|speak)\b|\b(?:verbatim|story|poem|out loud)\b", re.IGNORECASE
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
_REST = "The rest is in the chat."
_DELIVERY = re.compile(
    r"^(?:hey,? )?(?:splash,? )?(?:(?:can|could|would|will) you )?(?:please )?"
    r"(?:whisper\b|(?:sound|speak|say (?:it|this|that)|tell (?:it|this|that)|read (?:it|this|that)) "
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


def delivery(request: str, config: voice.TTSConfig) -> voice.TTSConfig:
    """An explicit delivery request lasts for this answer alone."""
    if not config.expressive:
        return config
    if match := _DELIVERY.match(" ".join(request.split())):
        style = (match[1] or "whispering").lower()
        if style in {"soft", "quiet"}:
            style = "calm"
        return replace(config, style=style)
    return config


class Narration:
    """One per spoken reply. Mutated by the producer, never the audio consumer."""

    def __init__(self, request: str, expressive: bool):
        request = " ".join(request.strip().split())
        cue = _EXPLICIT.match(request) if expressive else None
        self.cue = cue[1].lower() if cue else None
        self.playful = expressive and not _SENSITIVE.search(request)
        self.joke = self.playful and bool(_HUMOUR.search(request))
        self.full = bool(_FULL.search(request))
        self.change = bool(_WRITE.search(request))
        self.said = 0
        self.last = ""
        self.shortened = False
        self.suppressed = False
        self.outcome: str | None = None
        self.pending = ""
        self.receipt = ""
        self.tools: list[str] = []

    def segment(self, raw: str) -> str:
        """Keep prose and labels. A streaming link or code fence may still be open."""
        text = _FENCE.sub(" ", raw)
        text = _TABLE.sub(" ", text)
        text = _URL.sub(_url, _LINK.sub(r"\1", text))
        text = _CUE.sub(" ", text)
        if not self.full and (
            extra := next(islice(_LIST.finditer(text), 3, None), None)
        ):
            text = text[: extra.start()].rstrip() + "\n" + _REST
        return text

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
        if self.shortened or not any(ch.isalnum() for ch in sentence):
            return None
        if not self.full and (self.said >= 4 or len(sentence) > 440):
            self.shortened = True
            return _REST if self.said else "I've put the details in the chat."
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
            if self.said == 1 and _LAUGH.match(sentence):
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
        if self.said or self.shortened:
            return []
        if self.outcome == "failed":
            return ["I couldn't make that change."]
        if self.outcome == "declined":
            return ["I left it as it was."]
        if self.suppressed:
            return ["I couldn't verify that change."]
        return []
