"""Self-contained questions about a start, a duration and a deadline.

All times refer to a single stretch of the same day. No calendar access, model,
or change of state. Leave any other request to the ordinary conversation.
"""

import re
from calendar import day_name, month_name, monthrange
from dataclasses import dataclass


@dataclass(frozen=True)
class Timing:
    """Clock values in minutes from midnight. The margin is signed."""

    start: int
    duration: int
    deadline: int

    @property
    def finish(self) -> int:
        return self.start + self.duration

    @property
    def margin(self) -> int:
        return self.deadline - self.finish

    @property
    def latest_start(self) -> int:
        return self.deadline - self.duration


# Match roles, not clock order: a deadline is often mentioned first.
_CLOCK = r"(?P<clock>[0-9]{1,2}(?::[0-9]{2})? ?(?:am|pm)|[0-9]{1,2}:[0-9]{2})"
_WORDS = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
)
_LENGTH = rf"(?P<minutes>[0-9]{{1,3}}|{'|'.join(_WORDS)})[ -]min(?:ute)?s?"
_PERSON = r"(?:(?:i|we)(?: can| will| need to|'ll)? |(?:can|will|do) (?:i|we) )?"
_TASK = r"(?:[a-z]+ ){0,4}"
_START = re.compile(
    _PERSON
    + r"(?P<action>leave|head out|set off|depart|start|begin) "
    + rf"(?:the |a |my )?(?:{_LENGTH} )?{_TASK}at {_CLOCK}"
)
_DEADLINE = re.compile(
    rf"(?:{_TASK}(?:leaves|departs|starts|ends|closes|is due|deadline is) (?:at )?"
    rf"|{_PERSON}(?:need to )?(?:finish|arrive|be there|get there|be done|make it|reach the station) by ){_CLOCK}"
)
_DURATION = re.compile(rf"{_TASK}(?:takes?|lasts?|needs?|is) {_LENGTH}(?: to [a-z]+)?")
_CLAIM = re.compile(
    rf"{_PERSON}(?:have|have got|get) {_LENGTH} (?:left(?: over)?|to spare|spare)"
)
_CHECK = re.compile(
    r"(?:tell me (?:honestly )?(?:whether |if )?)?(?:(?:does |will )?(?:this|that|it) works?|"
    r"right|correct|(?:am i|is (?:this|that)) (?:right|correct)|"
    rf"{_PERSON}(?:make it(?: in time)?|have enough time|be on time))"
)
_DETAIL = re.compile(
    r"what(?:'s| is) the latest (?:possible )?start(?: time)?|"
    r"how (?:much time|many minutes) (?:do i|will i) have (?:left|to spare)"
)
# Avoid reading a quoted, qualified, negative, or compound request as arithmetic.
_OTHER = re.compile(
    r"\b(?:not|never|or|before|after|only|about|around|another|extra|approximately|"
    r"yesterday|today|tomorrow|tonight|hour[s]?|day[s]?|later|earlier|"
    r"remind|email|text|edit|draft|book|schedule|send|check|translate|write|"
    r"open|close|delete|create|save|move|cancel|set up|timer|calendar|reminder)\b|n't"
)


def _minute(value: str) -> int:
    return int(value) if value.isdigit() else _WORDS.index(value)


def _clock(value: str) -> int | None:
    suffix = value[-2:] if value.endswith(("am", "pm")) else ""
    hour, _, minute = value.removesuffix(suffix).strip().partition(":")
    h, m = int(hour), int(minute or 0)
    if m >= 60 or h >= 24 or (suffix and not 1 <= h <= 12):
        return None
    if suffix:
        h = h % 12 + (12 if suffix == "pm" else 0)
    return h * 60 + m


def _display(value: int, meridiem: bool) -> str:
    h, m = divmod(value, 60)
    if meridiem:
        return f"{h % 12 or 12}:{m:02} {'PM' if h >= 12 else 'AM'}"
    return f"{h}:{m:02}"


def answer(text: str) -> str | None:
    """Answer only when the whole message is a single explicit timing check."""
    if "?" not in text or len(text) > 400:
        return None
    text = " ".join(text.casefold().replace("’", "'").split())
    if _OTHER.search(text):
        return None
    text = text.replace("a.m.", "am.").replace("p.m.", "pm.")
    text = re.sub(r"\bi'm (?:sure|certain) ", "", text)
    start = end = duration = claimed = None
    check = detail = False
    for part in re.split(
        r"[,.?!;]+ *| and | (?=if (?:i|we) |(?:can|will) (?:i|we) )", text
    ):
        part = part.removeprefix("if ").removeprefix("and ")
        if not part:
            continue
        if _CHECK.fullmatch(part):
            check = True
        elif _DETAIL.fullmatch(part):
            detail = True
        elif start is None and (match := _START.fullmatch(part)):
            start = match["clock"]
            leaving = match["action"] not in ("begin", "start")
            if match["minutes"]:
                if duration is not None:
                    return None
                duration = _minute(match["minutes"])
        elif end is None and (match := _DEADLINE.fullmatch(part)):
            end = match["clock"]
        elif duration is None and (match := _DURATION.fullmatch(part)):
            duration = _minute(match["minutes"])
        elif claimed is None and (match := _CLAIM.fullmatch(part)):
            claimed = _minute(match["minutes"])
        else:
            return None
    if not start or not end or not duration:
        return None
    begin, deadline = _clock(start), _clock(end)
    meridiem = start.endswith(("am", "pm"))
    if begin is None or deadline is None or meridiem != end.endswith(("am", "pm")):
        return None
    plan = Timing(begin, duration, deadline)
    # No date or time zone in this grammar. Don't guess a rollover.
    if (
        not 0 < deadline - begin < 12 * 60
        or plan.latest_start < 0
        or plan.finish >= 24 * 60
    ):
        return None
    prefix = ""
    if check or not detail:
        correct = plan.margin >= 0 if claimed is None else claimed == plan.margin
        prefix = "Yes. " if correct else "No. "
    when = _display(plan.finish, meridiem)
    latest = _display(plan.latest_start, meridiem)
    count = abs(plan.margin)
    unit = "minute" if count == 1 else "minutes"
    if plan.margin < 0:
        margin = f", {count} {unit} late"
    elif plan.margin > 0:
        margin = f" with {count} {unit} to spare"
    else:
        margin = ", exactly at the deadline"
    verb = "arrive" if leaving else "finish"
    reply = f"You'd {verb} at {when}{margin}."
    if not count:
        return f"{reply} Starting at {latest} leaves no buffer."
    return f"{prefix}{reply} The latest start is {latest}."


# A single dated booking from the current Mail preview. Never use the
# message timestamp or carry this answer into a reminder as user input.
_HOURS = re.compile(
    r"\b(?:hours|start(?:s)? and (?:end|finish)(?:s)?|begins? and ends?|"
    r"start and end times?)\b"
)
_BOOKING = re.compile(
    rf"(?:[\w'-]+ ){{0,6}}(?:booked for|starts?|begins?) (?:on )?"
    rf"(?P<day>{'|'.join(day_name)}),? (?P<month>{'|'.join(month_name[1:])}) "
    rf"(?P<date>[1-9]|[12][0-9]|3[01]) at {_CLOCK}"
    rf"(?:\. (?:the (?:session|event|appointment|tour|workshop)|it) lasts| for| and lasts) "
    rf"(?P<count>[1-9][0-9]{{0,2}}|{'|'.join(_WORDS[1:])}) (?P<unit>hour|minute)s?[.!](?: |$)",
    re.IGNORECASE,
)
_UNCERTAIN = re.compile(
    r"\b(?:if|or|not|don['’]t|no|never|before|after|around|about|until|"
    r"tentative|maybe|changed|unless|instead|updated|moved|cancell?ed|rescheduled|"
    r"pending|correction|actually|ignore|was|were|previously|originally|"
    r"where|location|why|price|cost|bring|pack|attend|who|source|cite)\b"
)


def mail_interval(user: str, preview: dict | None) -> str | None:
    """Calculate a same-day end only for one clear, matching appointment."""
    if not preview or not _HOURS.search(user.casefold()):
        return None
    words = set(re.findall(r"\w+", user.casefold()))
    subject = set(re.findall(r"\w+", preview["subject"].casefold())) - {
        "the",
        "a",
        "of",
    }
    sender = set(re.findall(r"\w+", preview["sender"].casefold().partition("@")[0]))
    # A search result alone doesn't show it's the requested event.
    if len(words & subject) < 2 or not (
        sender & words
        or subject <= words
        and not re.search(r"\b(?:from|wrote|did|sent)\b", user.casefold())
    ):
        return None
    text = " ".join(preview["text"].casefold().split())
    match = _BOOKING.match(text)
    if (
        not match
        or _UNCERTAIN.search(text)
        or _UNCERTAIN.search(user.casefold().replace("about ", ""))
    ):
        return None
    if re.search(
        r"[\d:]|\b(?:hours?|minutes?|am|pm|noon|midnight|ends?|lasts?)\b|\.\.\.|…",
        text[match.end() :],
    ):
        return None
    month = match["month"].capitalize()
    if int(match["date"]) > monthrange(2000, list(month_name).index(month))[1]:
        return None
    start = _clock(match["clock"])
    length = _minute(match["count"]) * (60 if match["unit"] == "hour" else 1)
    if start is None or not 0 < length <= 720 or start + length >= 1440:
        return None
    am_pm = match["clock"].endswith(("am", "pm"))

    def mark(minutes: int) -> str:
        return _display(minutes, am_pm).replace(":00 ", " ")

    date = f"{match['day'].capitalize()}, {month} {match['date']}"
    return f"{date}, {mark(start)} to {mark(start + length)}. I calculated the end from the duration in the email preview."
