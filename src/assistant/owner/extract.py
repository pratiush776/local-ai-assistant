"""What a person's words say about keeping them, read by pattern."""

import re

_DECLINE = re.compile(
    # The imperative matters. "I don't remember the title" is a normal request.
    r"(?:(?:(?:^|[.!?,;:])\s*|\b(?:and|but|please|you)\s+)"
    r"(?:don['’]?t|do not|never|stop|avoid)\s+(?:ever |please )?"
    r"|\b(?:can you not|could you not|rather not|without|not to)\s+)"
    r"(?:"
    r"(?:remember|save|keep|store|retain|record)(?=\s*(?:[.!?,;]|$)|\s+(?:this|that|it|any|"
    r"anything|these|notes?|my|what I|our (?:chat|conversation)|personal|details?)\b)"
    r"|(?:taking|making|take|make) (?:any )?notes?|(?:saving|keeping|recording|storing|"
    r"remembering|noting) (?:this|that|anything|any|notes?)|write (?:this|that|it) down)\b"
    r"|\b(?:don['’]?t|do not)\s+want [^.!?]{0,48}\b(?:remember\w*|sav(?:e|ed|ing)|"
    r"keep(?:ing)? (?:this|that|it|any|anything|notes?)|kept|stor(?:e|ed|ing)|retain\w*|"
    r"notes?|memory|record(?:ed|ing)?)\b"
    r"|\b(?:no (?:more )?notes|off the record|keep (?:this|that) private|between us|"
    r"forget (?:everything|all of this|what I said|that|this))\b",
    re.IGNORECASE,
)

_HESITATION = re.compile(
    r"(?:i (?:really |honestly )?(?:don['’]?t|do not) (?:know|care|remember)(?: really| yet| what to say)?"
    r"|(?:i'm |i’m |i am )?(?:not (?:really )?sure|unsure)|i guess|i dunno|dunno|no idea|no preference|nothing(?: much)?"
    r"|i have no idea|anything|whatever|who knows|maybe|fine|probably|depends|it depends|i suppose"
    r"|skip(?: it| this)?|pass|yep|yeah|yes|no|nah|okay|ok|sure|thanks|thank you|all right"
    r"|[uhm]+|you know|like|well|so|actually|really|honestly|i mean|right|just|kind of|a bit)(?=\W|$)|[.?!,…—\s-]",
    re.IGNORECASE,
)


def empty_thought(text: str) -> bool:
    """Test individual fragments too. Uncertainty with a subject can still matter."""
    # Bound the input and consume a word at a time, including filler around a hesitation.
    rest = text.strip()
    while rest:
        match = _HESITATION.match(rest)
        if not match:
            return False
        rest = rest[match.end() :]
    return True


def declines(text: str) -> bool:
    """Whether the person asks that what they say is not kept."""
    return bool(_DECLINE.search(text))
