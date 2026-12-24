"""Whether a message is a goodbye, in the model's one word (`assistant.agent.goodbye`).
The model is scripted."""

import httpx
import pytest
from fake_model_server import reply

from assistant.agent import goodbye
from assistant.models import gateway

SAID = "Okay, I'm off to bed. Good night."


@pytest.mark.parametrize(
    ("word", "is_one"),
    [("bye", True), (" Bye", True), ("other", False), ("good", False), ("", False)],
)
def test_the_model_says_it_in_one_word(model_server, word, is_one):
    lanes = []
    gateway.add_listener(lambda call: lanes.append(call["lane"]))
    model_server.script(reply(word))
    assert goodbye.said(SAID) is is_one
    [seen] = model_server.replies
    assert seen.purpose == goodbye.PURPOSE
    assert [(m["role"], m["content"]) for m in seen.json["messages"]] == [
        ("system", goodbye.INSTRUCTIONS),
        ("user", SAID),
    ]
    assert seen.json["options"]["num_predict"] == 1
    assert seen.json["options"]["temperature"] == 0
    assert seen.body["id_slot"] == gateway.PLACES.index("side")
    assert lanes == ["alongside"]


def test_a_long_message_is_read_at_both_ends(model_server):
    model_server.script(reply("other"))
    goodbye.said(f"I have to go. {'word ' * 400}Good night.")
    read = model_server.replies[0].json["messages"][1]["content"]
    assert read.startswith("I have to go.") and read.endswith("Good night.")
    assert len(read) < goodbye.SAID_CHARS + 10


def test_a_failed_call_raises(model_server):
    model_server.script(httpx.ConnectError("gone"))
    with pytest.raises(httpx.HTTPError):
        goodbye.said(SAID)
