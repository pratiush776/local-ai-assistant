"""What Splash believes the model server can go back to, against an engine that keeps the
rule (`assistant.models.kept.Place`).

`Engine` reads as llama.cpp b13597 does (`server-context.cpp`): it goes on from the end
of what it holds or from a bookmark, and sets and drops its bookmarks as the server does.
The requests go through the real `Place`. Two things matter, and the person waits for the
whole chat to be read again when either fails: it never believes in a bookmark that is
gone, and it does not take one for gone that is there.
"""

import functools
import random
import re

import pytest

from assistant.models import kept, server, wire

RUN = object()  # one run of the server
START, END = "<|im_start|>", "<|im_end|>"
PICTURE, BEHIND = "<|image_pad|>", "<|vision_end|>"
REPLY = [START, "assistant", "\n", "<think>", "\n\n", "</think>", "\n\n"]
TOP = [{"role": "system", "content": "Be kind and brief, and true. " * 12}]
FILE = [*TOP, {"role": "system", "content": "They are called Sam. " * 6}]


@functools.cache
def pieces(text):
    """The text in tokens. A word that is cut has other ones than the whole word."""
    return re.findall(r"\]\n| ?[A-Za-z]{1,5}|\d|\s|[^\w\s]", text)


def said(minute, words=""):
    return f"[9:{minute:02} PM, spoken]\n{words}"


def user(content, **more):
    """A message of the person's. One of `images` with no words is read up to the last
    of them (`wire.unfinished`)."""
    return {"role": "user", "content": content, **more}


def assistant(content):
    return {"role": "assistant", "content": content}


class Engine:
    """One place of the server: the tokens it holds, and where its bookmarks are."""

    def __init__(self):
        self.holds, self.marks = [], []

    def text(self, messages, asks):
        """The tokens of a request, and where the person's messages start in them. A
        result is written as a message of the person's, as this model's text does."""
        tokens, starts, before = [], [], None
        for message in messages:
            role = "user" if message["role"] == "tool" else message["role"]
            inside = message["role"] == before == "tool"
            if role == "user" and not inside:
                starts.append(len(tokens))
            tokens += ["\n"] if inside else [START, role, "\n"]
            if role == "assistant":
                tokens += REPLY[3:]
            for image in message.get("images", ()):
                tokens += [*[(PICTURE, image)] * 40, BEHIND]
            tokens += pieces(message["content"])
            if message.get("unfinished") or not (message["content"] or role != "user"):
                return tokens, []
            tokens += [END, "\n"]
            before = message["role"]
        return tokens + (REPLY if asks else []), starts if asks else []

    def goes_on(self, tokens):
        """From where it goes on with a request of these `tokens`."""
        same = next(
            (n for n, (a, b) in enumerate(zip(self.holds, tokens)) if a != b),
            min(len(self.holds), len(tokens)),
        )
        if same == len(self.holds) < len(tokens):
            return same, same
        usable = [at for at in self.marks if at <= same and at < len(tokens)]
        return max(usable, default=0), same

    def read(self, messages, asks=False, stop=None, reply=()):
        """Read a request, up to the batch number `stop`, and write `reply`. Returns the
        End the server tells, None when it was stopped."""
        tokens, starts = self.text(messages, asks)
        end, last = len(tokens), starts[-1] if starts else None
        begun, same = self.goes_on(tokens)
        self.marks = [at for at in self.marks if at <= begun and at <= same]
        at, batch = begun, 0
        while at < end:
            if batch == stop:
                self.holds = tokens[:at]
                return None
            # Pictures are read by themselves, and no bookmark is set then.
            words = at
            while tokens[words][0] == PICTURE:
                words += 1
            pictured, at = words > at, words
            picture = (n for n in range(at, end) if tokens[n][0] == PICTURE)
            # Of the person's messages the last one counts, or the next while it has no
            # bookmark at all.
            begins = [n for n in starts if n == last or not self.marks]
            breaks = [at + server.BATCH, end, end - 4, end - server.BATCH, *begins]
            to = min(n for n in (*breaks, next(picture, end)) if n > at)
            near = end < to + server.BATCH
            if at > 0 and not pictured and (at in begins or near):
                while len(self.marks) >= server.BOOKMARKS:
                    del self.marks[0]
                self.marks = [m for m in self.marks if m != at] + [at]
            at, batch = to, batch + 1
        self.holds = [*tokens, *reply]
        return wire.End("stop", end, begun, len(reply), 1, 1)


class Chat:
    """A chat whose requests go to the engine, each told to the place as the gateway
    tells it."""

    def __init__(self):
        self.engine, self.place = Engine(), kept.Place()
        self.messages = list(FILE)
        # Splash hears that the server has begun before it stops the request.
        self.hears = True

    def body(self, messages):
        return wire.request(
            messages, tools=None, think=False, options={}, schema=None, place=0
        )

    def reading(self, messages, asks=False):
        return kept.Reading.of(self.body(messages), asks=asks)

    def load(self, number=2):
        """The file of what every chat begins with."""
        self.engine.read(self.messages[:number])
        self.engine.marks = self.engine.marks[-1:]
        self.place._loaded(RUN, None)
        self.place._loaded(RUN, self.reading(self.messages).first(number))

    def read(self, *more, stop=None):
        """Read the chat and `more` ahead. How many tokens were new. It can be stopped
        between two batches: at `stop` 0 the server has not begun on it, and once it has,
        it reads the first one."""
        return self._send([*self.messages, *more], False, stop, None)

    def ask(self, *more, reply="Yes, all done.", whole=True, stop=None):
        """Ask for the reply to the chat and `more`."""
        return self._send([*self.messages, *more], True, stop, reply, whole)

    def _send(self, messages, asks, stop, reply, whole=True):
        reading = self.reading(messages, asks)
        self.place.sent(RUN, reading, "a-chat")
        if stop == 0:  # before the server began on it
            return None
        if self.hears or stop is None:
            self.place.begun(reading, "a-chat")
        wrote = [*pieces(reply or ""), *([END] if whole else [])] if asks else ()
        end = self.engine.read(messages, asks, stop, wrote)
        if end is None:
            return None
        self.place.read()
        if whole:
            self.place.read(end.new)
            if asks:
                self.place.replied()
        return end.new

    def along(self, minute, words):
        """The next message as it is read while it is spoken: its beginning, then its
        first words."""
        self.read(user(said(minute), unfinished=True))
        self.read(user(said(minute, words), unfinished=True))

    def is_read(self):
        """Whether there is nothing to do to have the chat read (`gateway.holds`)."""
        reading = self.reading(self.messages)
        return self.place.reaches(RUN, reading) == len(self.messages)

    def believed(self, messages, asks=True):
        """How many tokens of a request Splash believes are read, by a bookmark or by
        what the place holds; and how many are."""
        reading = self.reading(messages, asks)

        def at(point):
            """Where in the request `point` is, at least."""
            if point.where == "inside":
                return len(self.engine.text(messages[: point.since], False)[0])
            part = messages[: point.text.whole]
            if point.text.said:
                text = messages[point.text.whole]["content"][: point.text.said[0]]
                part = [*part, user(text, unfinished=True)]
            elif point.text.unfinished:
                seen = len(point.text.pictures[-1])
                part = [*part, user("", images=messages[len(part)]["images"][:seen])]
            before = {"near": 4, "last": 1}.get(point.where, 0)
            return len(self.engine.text(part, point.asks)[0]) - before

        ways = [{*way.marks, way.held} - {None} for way in self.place._ways]
        known = {p: at(p) for p in set().union(*ways) if p.goes_on(reading)}
        most = min(max((known.get(p, 0) for p in way), default=0) for way in ways)
        return most, self.engine.goes_on(self.engine.text(messages, asks)[0])[0]


@pytest.fixture
def chat():
    """A long chat, as it stands after an answer: its request was read from the file."""
    chat = Chat()
    for n in range(20):
        chat.messages += [user(said(n, "What is on today?")), assistant("A walk. " * 9)]
    chat.load()
    question = user(said(30, "And what is on tomorrow?"))
    chat.ask(question, reply="A call at ten.")
    chat.messages += [question, assistant("A call at ten.")]
    return chat


def knows(chat, *more):
    """Whether the whole chat is known to be read when the request is made."""
    most, begun = chat.believed([*chat.messages, *more])
    assert begun >= most - 4
    whole = len(chat.engine.text(chat.messages, False)[0])
    assert (most >= whole - 2) == (begun >= whole - 6)
    return most >= whole - 2


SAID = "Remind me to call the bank tomorrow at ten"


def test_a_message_read_along_leaves_its_end_to_be_read(chat):
    chat.along(31, "Remind me to call")
    assert chat.ask(user(said(31, SAID))) < 25


def test_the_person_goes_on_after_it_was_sent(chat):
    chat.along(31, "Remind me to call")
    chat.ask(user(said(31, SAID)))
    longer = user(said(31, SAID + ", and what else is there?"))
    assert knows(chat, longer)
    assert chat.ask(longer) < 35


@pytest.mark.parametrize("seed", range(40))
def test_the_person_goes_on_again_and_again(chat, seed):
    """Every time it was sent, and stopped somewhere: while it was read, or while the
    reply was written. The chat is read all the while, and known to be."""
    chance = random.Random(seed)
    chat.along(31, "Remind me to call")
    words = SAID
    for _ in range(8):
        stop = chance.choice([0, 1, 2, None])
        chat.hears = chance.random() < 0.7
        chat.ask(user(said(31, words)), reply="Sure, I", whole=False, stop=stop)
        words += chance.choice([" and", " then the", ", no, wait,"])
        message = user(said(31 + (stop == 2), words))
        assert knows(chat, message)
        known = chat.reading([*chat.messages, message], asks=True)
        assert chat.place.reaches(RUN, known) >= len(chat.messages)


def test_the_minute_changed_before_it_was_sent(chat):
    chat.along(31, "Remind me to call")
    message = user(said(32, SAID))
    assert knows(chat, message)
    assert chat.ask(message) < 40


def test_something_was_read_along_and_never_sent(chat):
    for minute in range(31, 40):  # a cough every minute
        chat.along(minute, "Um well no I was")
        assert knows(chat, user(said(minute + 1, SAID)))
    chat.along(41, "Remind me to call")
    assert chat.ask(user(said(41, SAID))) < 25


def test_the_person_goes_on_and_the_minute_has_changed(chat):
    chat.along(31, "Remind me to call")
    chat.ask(user(said(31, SAID)))
    longer = user(said(32, SAID + ", and what else is there?"))
    assert knows(chat, longer)
    assert chat.ask(longer) < 50


def test_a_reply_that_was_cut_off(chat):
    message = user(said(31, SAID))
    chat.along(31, "Remind me to call")
    chat.ask(message, reply="Sure, I will remind you of", whole=False)
    chat.messages += [message, assistant("Sure, I")]
    after = user(said(32, "No, at eleven."))
    most, begun = chat.believed([*chat.messages, after])
    assert 0 < most - 4 <= begun  # from the message, not from the file
    assert chat.ask(after) < 60


def test_a_tool_step(chat):
    message = user(said(31, SAID))
    chat.along(31, "Remind me to call")
    chat.ask(message, reply="")
    chat.messages += [message, assistant("")]
    results = [{"role": "tool", "tool_name": "a", "content": "Done."}] * 2
    assert chat.ask(*results) < 40
    chat.messages += [*results, assistant("Yes, all done.")]
    assert chat.read() <= 2
    chat.along(32, "What else is there")
    assert knows(chat, user(said(33, "What else is there")))


def test_after_a_file_only_the_file_is_there(chat):
    chat.load()
    most, begun = chat.believed(chat.messages)
    assert most == begun == len(chat.engine.text(FILE, False)[0])
    chat.read()
    chat.along(31, "Remind me to call")
    assert knows(chat, user(said(32, SAID)))


def test_a_request_the_server_never_began_on(chat):
    """It was sent and stopped: it may have been read, and it may not."""
    message = user(said(31, SAID))
    chat.place.sent(RUN, chat.reading([*chat.messages, message], True), "a-chat")
    assert chat.place.held(RUN) is None
    most, begun = chat.believed([*chat.messages, user(said(32, "Hello"))])
    assert 0 < most <= begun + 4


def test_what_an_earlier_run_had_read_is_gone(chat):
    reading = chat.reading(chat.messages)
    assert chat.place.reaches(RUN, reading) == len(chat.messages) - 1
    another = object()
    assert chat.place.reaches(another, reading) == 0
    chat.place.sent(another, reading, None)
    assert chat.place.reaches(another, reading) == 0


def test_no_text_is_kept(chat):
    chat.along(31, "Remind me to call")
    chat.ask(user(said(31, SAID)))
    assert "Remind" not in repr(vars(chat.place))
    known = [point.text for way in chat.place._ways for point in way.marks]
    assert known and not any(m.sent for m in (*known, chat.place._held))


def test_a_message_begins_with_its_words_and_only_with_them(chat):
    def reading(content, **more):
        return chat.reading([*chat.messages, user(content, **more)])

    front = reading(said(31), unfinished=True)
    words = reading(said(31, "Remind me to"), unfinished=True)
    whole = reading(said(31, "Remind me to"))
    assert words.begins_with(front) and whole.begins_with(front)
    assert whole.begins_with(words) and not words.begins_with(whole)
    assert not front.begins_with(words) and words != whole
    assert reading(said(31, "Remind me to go")).begins_with(words)
    assert not reading(said(31, "Remind him to go")).begins_with(words)
    assert not reading(said(32, "Remind me to go")).begins_with(front)
    assert words.begins_with(chat.reading(chat.messages))
    pictured = {**user(said(31, "Remind me to go")), "images": ["a"]}
    assert not chat.reading([*chat.messages, pictured]).begins_with(words)


@pytest.mark.parametrize("seed", range(100))
def test_nothing_is_believed_that_is_gone(seed, monkeypatch):
    """Whatever happens, in any order: a request Splash believes the server goes on with
    from a bookmark is not read again from further back."""
    monkeypatch.setattr(server, "BATCH", 150)
    chance = random.Random(seed)
    chat = Chat()
    chat.load()
    words = [
        "remind",
        "me",
        "to",
        "call",
        "Priya",
        "about",
        "the",
        "offer",
        "tomorrow",
        "morning",
        "at",
        "ten",
    ]
    minute, message = 0, None

    def some(least=1):
        first = chance.randint(least, len(words))
        extra = chance.choice([[], [], ["today"], ["it", "was", "long"] * 20])
        return " ".join(words[:first] + extra)

    def shows():
        """The pictures a message comes with, now and then."""
        images = chance.choice([[], [], [], [], [], ["a"], ["b"], ["a", "b"]])
        return {"images": images} if images else {}

    for _ in range(40):
        stop = chance.choice([None, None, None, 0, 1, 2])
        chat.hears = chance.random() < 0.7
        what = chance.choice(["front", "words", "ask", "ask", "answer", "chat", "file"])
        minute = (minute + chance.choice([0, 0, 1])) % 60
        if what == "front" and (images := shows()):
            chat.read(user("", **images), stop=stop)
        elif what == "front":
            chat.read(user(said(minute), unfinished=True), stop=stop)
        elif what == "words":
            chat.read(user(said(minute, some()), unfinished=True), stop=stop)
        elif what == "ask":
            message = user(said(minute, some()), **shows())
            whole = chance.random() < 0.8
            reply = " ".join(["Done."] * chance.choice([0, 1, 3, 70]))
            if chat.ask(message, reply=reply, whole=whole, stop=stop) is None:
                continue
            if chance.random() < 0.6:  # else it is taken back
                chat.messages += [message, assistant(reply)]
                if chance.random() < 0.5:
                    found = " ".join(["row"] * chance.choice([1, 9, 200]))
                    chat.messages += [
                        {"role": "tool", "tool_name": "a", "content": found}
                    ] * chance.choice([1, 2])
        elif what == "answer":
            chat.ask(stop=stop, reply="Fine.")
        elif what == "chat":
            if not chat.is_read():
                chat.read(stop=stop)
        elif chance.random() < 0.2:
            chat.load()
        for asks, more in (
            (True, [user(said(minute, some()))]),
            (True, [user(said(minute + 1, some()), **shows())]),
            (False, [user(said(minute), unfinished=True)]),
            (True, [message] if message else []),
        ):
            most, begun = chat.believed([*chat.messages, *more], asks)
            assert begun >= most - 4, (what, stop, more)
