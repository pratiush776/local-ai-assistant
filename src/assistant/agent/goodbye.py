"""Whether the person says goodbye with a message, said by the model in one word.

It is asked after the answer (`api.runs`): in the running app the word takes about a
second, and a goodbye is answered well without anybody knowing that it is one."""

from assistant.agent import notes
from assistant.models import gateway

PURPOSE = "goodbye"
SAID_CHARS = 1_000  # the most that is read: a goodbye stands at one end of a message

# Measured with `OPTIONS` on 54 goodbyes and 246 other things people say in a talk, and on
# 34 long messages: all told right. "It is enough for now" had to be named.
INSTRUCTIONS = """\
You are shown one thing a person says to Splash, the app they are talking with. Say in one word what it is.
bye: they end the talk with it. They say goodbye, or that they have to go, want to sleep, want to stop here, or that it is enough for now.
other: everything else. A greeting, a thank you, an answer, a question, a task, news, how they feel, a story, also one about leaving, sleeping or ending something.
Answer with one word: bye or other."""
OPTIONS = {"temperature": 0, "num_predict": 1}


def said(text: str) -> bool:
    """Whether they say goodbye with `text`. One call in the side place, on the lane that
    goes on while the person says the next thing (``alongside``). A failed call raises
    (the gateway's errors), and so does one that gave the model to a person's call
    (`gateway.Preempted`)."""
    reply = gateway.chat(
        [
            {"role": "system", "content": INSTRUCTIONS},
            {"role": "user", "content": notes.shortened(text, SAID_CHARS)},
        ],
        purpose=PURPOSE,
        place="side",
        kept=(1,),  # the instructions, the same every time
        lane="alongside",
        think=False,
        options=OPTIONS,
    )
    return reply.content.strip().lower() == "bye"
