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
_TABLE_RULE = re.compile(r"[ \t|:-]*-[ \t|:-]*")
_ITEM = re.compile(r"[ \t]*(?:[-*+•]|\d{1,3}[.)])[ \t]+\S")
_HEADING = re.compile(r"[ \t]*#{1,6}[ \t]")
# The start of a line that may still become a list's item, a heading or a table's rule.
_UNDECIDED = re.compile(r"[ \t]*(?:(?:[-*+•]|\d{1,3}[.)]?)[ \t]*|#{1,6}|[ \t|:-]*)")
# Of a list or a table the voice says the first `_FIRST` items, and all of one with up
# to `_WHOLE`: "and one more" would take as long to say as the item.
_FIRST, _WHOLE = 3, 5
# How many are left, in words up to twelve: a longer list leaves at least three.
_LEFT = {
    3: "three",
    4: "four",
    5: "five",
    6: "six",
    7: "seven",
    8: "eight",
    9: "nine",
    10: "ten",
    11: "eleven",
    12: "twelve",
}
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
    r"(laugh|chuckle|giggle|snicker|sigh|gasp|yawn|phew|cough|sneeze|groan|tsk|"
    r"breathe|breath|take a (?:deep )?breath|exhale|clear your throat)\b"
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
    r"(?:funny|hilarious)\b|^(?:you|that) (?:crack(?:ed)? me up|made me laugh)\b",
    re.IGNORECASE,
)
_CELEBRATE = re.compile(
    r"^(?:guess what[!?,. ]+|good news[!,:. ]+)?(?:i|we) (?:just |finally )?"
    r"(?:won|graduated|did it|got (?:the job|promoted|accepted|engaged)|"
    r"passed (?:the|my|our) (?:test|exam|interview))\b[!,. ]*$",
    re.IGNORECASE,
)
_RELIEF = re.compile(
    r"^(?:phew[!,. ]+)?(?:(?:i['’]m|i am|we['’]re|we are) (?:so |really )?relieved"
    r"|(?:what|that(?:['’]s| is| was)(?: such)?) a relief)[!,. ]*$",
    re.IGNORECASE,
)
_COMFORT = re.compile(
    r"^(?:i['’]m|i am|i feel|i['’]ve been feeling) (?:very |so |really |a bit )?"
    r"(?:anxious|stressed|overwhelmed|nervous|heartbroken|scared|sad|lonely)\b",
    re.IGNORECASE,
)
_NEGATIVE = re.compile(
    r"\b(?:don['’]?t|do not|never|no|not|stop|without)\b", re.IGNORECASE
)
_SENSITIVE = re.compile(
    r"^(?:i|we) (?:can['’]?t|cannot|won['’]?t|don['’]?t|will not|do not)\b|"
    r"\b(?:sad|funeral|died|death|grief|sick|sorry|"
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
    r"(?:a little |more |in a |in an )?(cheerful|excited|calm|dramatic|serious|warm|soft|quiet|"
    r"sad|frightened|wry|tender|whispering|documentary)"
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
    "snicker": "Snicker.",
    "breath": "A breath.",
    "heavy breath": "A deep breath.",
    "exhales": "An exhale.",
    "throat-clearing": "Ahem.",
    "cough": "Cough.",
    "sneeze": "Achoo!",
    "groan": "Groan.",
    "tsk": "Tsk.",
}
# A bare event can make Libra complete a phrase or read a cue name.
# Ground short gestures in a speakable interjection. Use a light cough for
# throat clearing, which both tested voices pronounced as words.
_SOLO = {
    "laugh": "<laugh> Ha ha!",
    "chuckle": "<chuckle> Heh!",
    "giggle": "<giggle> He he!",
    "gasp": "<gasp> Oh!",
    "phew": "<phew> Phew!",
    "yawn": "<yawn> Ahh.",
    "throat-clearing": "<cough>",
    "sneeze": "<sneeze> Achoo!",
}
_SOUND_ALIASES = {
    "breathe": "breath",
    "take a breath": "breath",
    "take a deep breath": "heavy breath",
    "exhale": "exhales",
    "clear your throat": "throat-clearing",
}


def _requested_sound(text: str) -> tuple[str, str] | None:
    """Resolve a spoken gesture and retain any further instructions."""
    match = _EXPLICIT.match(text)
    if not match or asks_for_joke(text):
        return None
    sound = match[1].lower()
    return _SOUND_ALIASES.get(sound, sound), text[match.end() :].strip()


def performance(request: str, config: voice.TTSConfig) -> str | None:
    """Answer a request for a vocal gesture locally and keep its caption in history."""
    text = " ".join(request.split())
    sound = _requested_sound(text)
    if not sound or not _CUE_ONLY_END.fullmatch(sound[1]):
        return None
    # A quoted phrase followed by 'with a laugh' is not a bare gesture.
    if re.search(r"\bwith\b", text, re.IGNORECASE):
        return None
    if config.voice == "pocket-alba":
        return "Choose Nina in Voice settings to hear expressions."
    if not config.expressive:
        return "Turn on Expressive voice in Voice settings to hear that."
    return _SOUND_CAPTION[sound[0]]


def _url(match: re.Match) -> str:
    """Leave punctuation separating a link from the following words."""
    return match[0][-1] if match[0][-1] in ".?!" else ""


def caption(text: str) -> str:
    """No model control tokens in the public audio stream, even for a bare laugh."""
    return _CUE.sub("", text).strip() or ("…" if text else "")


def _reaction(text: str) -> str | None:
    """Select one sound from the speaker's own words, never from a tool or a tag."""
    if _CELEBRATE.match(text):
        return "gasp"
    if _RELIEF.match(text):
        return "phew"
    if _LAUGH.match(text):
        return "laugh"
    if _AMUSED.match(text):
        return "chuckle"
    return None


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
        if not _SENSITIVE.search(request) and not _NEGATIVE.search(request):
            reaction = _reaction(request)
            if reaction == "gasp":
                return replace(config, style="excited")
            if reaction == "phew":
                return replace(config, style="calm")
            if reaction in {"laugh", "chuckle"} or asks_for_joke(request):
                return replace(config, style="cheerful")
    return config


def _indent(line: str) -> int:
    return len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())


def _cells(row: str) -> str:
    """A table's row, its cells in order."""
    return ", ".join(cell.strip() for cell in row.split("|") if cell.strip())


class _Shortened:
    """`text` as the voice says it, line by line: headings, and a table's row of column
    names, are left out, and of a list or a table's rows what `_FIRST` and `_WHOLE` say.
    A line under an item, set further in than the list, belongs to that item.

    While `more` text may come, what is certain does not change with it. A last line
    whose kind is still open, and the items past the third of a list that has not ended,
    are held back; a single letter stands in their place, so the speaker, which holds
    back the last sentence of its text, knows that the one before it is complete."""

    def __init__(self, text: str, more: bool) -> None:
        self.said: list[str] = []
        self._kind = ""  # of the list being read: "item", "row" or none
        self._indent = 0
        self._count = 0
        self._kept: list[str] = []  # the lines of its items past the third
        self._names: str | None = None  # a table's first row, until the next line came
        *lines, last = text.split("\n")
        for line in lines:
            self._line(line)
        if not more or not self._open(last):
            self._line(last)
            last = ""
        if not more:
            self._end()
        elif last.strip() or self._kept or self._names is not None:
            self.said.append("x")

    def _open(self, line: str) -> bool:
        """Whether more of the last line may change what it is."""
        return bool(_UNDECIDED.fullmatch(line))

    def _line(self, line: str) -> None:
        ruled = _TABLE_RULE.fullmatch(line)
        if ruled and self._kind == "row":
            self._names = None  # the row above it names the columns
        elif ruled or (not line.strip() and self._kind == "row"):
            self._end()
        elif not line.strip():
            (self._kept or self.said).append(line)
        elif line.lstrip().startswith("|"):
            self._row(line)
        elif self._kind == "item" and _indent(line) > self._indent:
            (self._kept or self.said).append(line)
        elif _ITEM.match(line):
            if self._kind != "item":
                self._begin("item", _indent(line))
            self._item(line)
        else:
            self._end()
            if not _HEADING.match(line):
                self.said.append(line)

    def _row(self, line: str) -> None:
        if self._kind != "row":
            self._begin("row", 0)
            self._names = line
            return
        if self._names is not None:
            self._names, first = None, self._names
            self._item(_cells(first))
        self._item(_cells(line))

    def _item(self, line: str) -> None:
        self._count += 1
        (self.said if self._count <= _FIRST else self._kept).append(line)

    def _begin(self, kind: str, indent: int) -> None:
        self._end()
        self._kind, self._indent = kind, indent

    def _end(self) -> None:
        """The list, if one was being read, has ended."""
        if self._names is not None:
            self._item(_cells(self._names))
        if self._count > _WHOLE:
            left = self._count - _FIRST
            self._kept = [f"And {_LEFT.get(left, left)} more, on your screen."]
        self.said += self._kept
        self._kind, self._count, self._kept, self._names = "", 0, [], None


# The most words of a first sentence after a receipt that is taken for the receipt said
# again: of 80 such replies of the built-in model, 58 began with one of at most ten words,
# and 56 of those said nothing else; the longer ones often add something.
_AGAIN_WORDS = 10


class Narration:
    """One per spoken reply. Mutated by the producer, never the audio consumer."""

    def __init__(self, request: str, expressive: bool):
        request = " ".join(request.strip().split())
        self.change = bool(_WRITE.search(request))
        self.playful = (
            expressive
            and bool(request)
            and not self.change
            and not _SENSITIVE.search(request)
            and not _NEGATIVE.search(request)
        )
        sound = _requested_sound(request) if self.playful else None
        self.cue = sound[0] if sound else None
        self.joke = self.playful and asks_for_joke(request)
        self.reaction = _reaction(request) if self.playful else None
        self.said = 0
        self.last = ""
        self.suppressed = False
        self.outcome: str | None = None
        # the question the turn stops at (`aloud.question`)
        self.pending: list[str] = []
        self.receipt = ""
        self.confirmed = False  # the receipt was said when the change was made
        self.again = False  # the next sentence may say that receipt again
        self.tools: list[str] = []

    def segment(self, raw: str, *, more: bool = False) -> str:
        """Keep prose and labels, and the start of a long list (`_Shortened`). While
        `more` may come, a link or code fence may still be open."""
        text = "\n".join(_Shortened(_FENCE.sub(" ", raw), more).said)
        text = _URL.sub(_url, _LINK.sub(r"\1", text))
        return _CUE.sub(" ", text)

    def tool(self, name: str) -> None:
        self.tools.append(name)
        self.playful = False
        self.cue = None

    def prepare(self, sentence: str) -> str | None:
        """A decision card and its tool outcome are authoritative about writes."""
        # An approval continuation can have no initiating user text. For a failure,
        # speak a deterministic result even if the model follows up with a plausible
        # but incorrect confirmation. After a no to a change no model speaks
        # (`engine.LEFT`); after a no to a look-up its answer without it is the point.
        if self.outcome == "failed":
            return None
        again, self.again = self.again, False
        if again and len(sentence.split()) <= _AGAIN_WORDS and "?" not in sentence:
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
                return _SOLO.get(cue, f"<{cue}>")
            if cue == "throat-clearing":
                cue = "cough"
            sentence = _LAUGH.sub("", sentence)
            return f"<{cue}> {sentence}".strip()
        # A setup such as “Why don't skeletons …?” isn't an opt-out. Keep
        # subject and refusal checks active even when a joke was requested.
        if _SENSITIVE.search(sentence) or (
            not self.joke and _NEGATIVE.search(sentence)
        ):
            self.playful = False
        if self.playful:
            # Preserve a natural spoken interjection even when the user's
            # turn contained no cue. Only ordinary opening words qualify.
            if self.said == 1 and not self.reaction:
                if _LAUGH.match(sentence):
                    self.reaction = "chuckle"
                elif re.match(r"^phew[!,]", sentence, re.IGNORECASE):
                    self.reaction = "phew"
            if self.said == 1 and self.reaction:
                self.playful = False
                if self.reaction in {"laugh", "chuckle"}:
                    sentence = _LAUGH.sub("", sentence)
                elif self.reaction == "phew":
                    sentence = re.sub(
                        r"^phew\b[!,. ]*", "", sentence, flags=re.IGNORECASE
                    )
                if not sentence:
                    return _SOLO[self.reaction]
                return f"<{self.reaction}> {sentence}"
            if self.joke and self.said >= 2 and sentence.endswith((".", "!")):
                self.playful = False
                return sentence + " <chuckle>"
        return sentence

    def after_receipt(self) -> None:
        """The next words are the first the model wrote after a change that was made. Such a
        reply begins by saying the change again ("It's in for Friday at noon. Want me to
        invite her?"): that first sentence, when it is short, is left to the screen if the
        receipt was said."""
        self.again = self.confirmed

    def confirm(self) -> list[str]:
        """The receipt of the change just made, to be said now."""
        line = voice.clean_for_speech(self.segment(self.receipt))
        self.confirmed = bool(line)
        return voice.sentences(line) if line else []

    def closing(self) -> list[str]:
        """Only a verified successful outcome can speak an affirmative receipt."""
        if self.pending:
            if self.last.casefold() == self.pending[-1].casefold():
                return []
            asked = (voice.clean_for_speech(self.segment(s)) for s in self.pending)
            return [sentence for sentence in asked if sentence]
        if self.outcome == "done" and self.receipt:
            return [] if self.confirmed or self.said else self.confirm()
        # A one-line joke has no second sentence for the usual punchline cue.
        if (
            self.joke
            and self.playful
            and self.said == 1
            and self.last.endswith((".", "!"))
        ):
            return [_SOLO["chuckle"]]
        if self.said:
            return []
        if self.outcome == "failed":
            return ["I couldn't make that change."]
        if self.outcome == "declined":
            return [engine.LEFT]
        if self.suppressed:
            return ["I couldn't verify that change."]
        return []
