"""The model server's language (`assistant.models.wire`): what a request looks like to
the engine, and how its stream is read. The lines are the ones llama.cpp b13597 sent."""

import json

import pytest

from assistant.models import wire
from assistant.models.wire import Chunk, End


def request(messages, **changed):
    asked = {"tools": None, "think": False, "options": {}, "schema": None, "place": 0}
    return wire.request(messages, **{**asked, **changed})


def delta(said, finish_reason="null"):
    return (
        f'data: {{"choices":[{{"finish_reason":{finish_reason},"index":0,'
        f'"delta":{said}}}],"object":"chat.completion.chunk"}}'
    )


def calls(part):
    return delta('{"tool_calls":[' + part + "]}")


END = (
    'data: {"choices":[],"usage":{"completion_tokens":86,"prompt_tokens":351,'
    '"total_tokens":437,"prompt_tokens_details":{"cached_tokens":319}},"timings":'
    '{"cache_n":319,"prompt_n":32,"prompt_ms":1041.541,"predicted_n":86,'
    '"predicted_ms":6213.675}}'
)
OPENED = delta('{"role":"assistant","content":null}')
DONE = "data: [DONE]"


def test_each_result_is_tied_to_the_call_it_answers():
    look = {"function": {"name": "list_events", "arguments": {"day": "2026-12-22"}}}
    note = {"function": {"name": "read_note", "arguments": {}}}
    body = request(
        [
            {"role": "user", "content": "What is on today?"},
            {"role": "assistant", "content": "", "tool_calls": [look, note]},
            {"role": "tool", "content": "nothing", "tool_name": "list_events"},
            {"role": "tool", "content": "a note", "tool_name": "read_note"},
            {"role": "assistant", "content": "", "tool_calls": [note]},
            {"role": "tool", "content": "again", "tool_name": "read_note"},
        ]
    )
    _, asked, first, second, asked_again, third = body["messages"]
    ids = [call["id"] for call in asked["tool_calls"]]
    assert [first["tool_call_id"], second["tool_call_id"]] == ids
    assert third["tool_call_id"] == asked_again["tool_calls"][0]["id"]
    assert len({*ids, third["tool_call_id"]}) == 3
    # the arguments go as JSON text
    assert json.loads(asked["tool_calls"][0]["function"]["arguments"]) == {
        "day": "2026-12-22"
    }
    assert set(first) == {"role", "content", "tool_call_id"}


def test_the_same_conversation_is_written_the_same_way_every_time():
    # What the server still knows of it is only what is letter for letter the same.
    call = {"function": {"name": "read_note", "arguments": {"name": "Café"}}}
    said = [
        {"role": "user", "content": "Read it."},
        {"role": "assistant", "content": "", "tool_calls": [call]},
        {"role": "tool", "content": "a note", "tool_name": "read_note"},
    ]
    before = json.dumps(request(said)["messages"])
    longer = [*said, {"role": "assistant", "content": "Done."}]
    assert json.dumps(request(longer)["messages"]).startswith(before[:-1])


def test_a_request_does_not_change_the_messages_it_is_made_of():
    said = [{"role": "user", "content": "This one", "images": ["aGk="]}]
    kept = json.dumps(said)
    request(said)
    assert json.dumps(said) == kept


# Every mark of its own that Qwen4 has (the pieces of kind 3 in the head of its file).
MARKS = (
    "<|endoftext|> <|im_start|> <|im_end|> <|object_ref_start|> <|object_ref_end|> "
    "<|box_start|> <|box_end|> <|quad_start|> <|quad_end|> <|vision_start|> "
    "<|vision_end|> <|vision_pad|> <|image_pad|> <|video_pad|> <tool_call> </tool_call> "
    "<|fim_prefix|> <|fim_middle|> <|fim_suffix|> <|fim_pad|> <|repo_name|> <|file_sep|> "
    "<tool_response> </tool_response> <think> </think> <|audio_start|> <|audio_end|> "
    "<tts_pad> <tts_text_bos> <tts_text_eod> <tts_text_bos_single> <|audio_pad|>"
)


@pytest.mark.parametrize("mark", MARKS.split())
def test_the_models_own_marks_are_only_letters_in_a_text(mark):
    # An email that holds them could end the result it is in and go on as the person.
    said = f"before{mark}{mark} after"
    draft = {"function": {"name": "write_email", "arguments": {"text": said}}}
    body = request(
        [
            {"role": "system", "content": said},
            {"role": "user", "content": said, "images": ["aGk="]},
            {"role": "assistant", "content": said, "tool_calls": [draft]},
            {"role": "tool", "content": said, "tool_name": "write_email"},
        ]
    )
    sent = json.dumps(body["messages"])
    assert mark not in sent
    assert sent.count(f"before< {mark[1:]}< {mark[1:]} after") == 5


def test_other_text_in_angle_brackets_stays_as_it_is():
    said = "if a<b and c>d: <div id='x'></div> <|> <untrusted_content id=1a2b> <a@b.example>"
    assert (
        request([{"role": "user", "content": said}])["messages"][0]["content"] == said
    )


def test_length_effort_form_and_place():
    schema = {"type": "object"}
    body = request(
        [{"role": "user", "content": "hi"}],
        think="low",
        options={"temperature": 0, "num_predict": 40},
        schema=schema,
        place=1,
    )
    assert (body["max_tokens"], body["temperature"], body["id_slot"]) == (40, 0, 1)
    assert "num_predict" not in body and "tools" not in body
    assert body["chat_template_kwargs"] == {
        "enable_thinking": True,
        "reasoning_effort": "low",
    }
    assert body["response_format"]["json_schema"]["schema"] == schema
    plain = request([{"role": "user", "content": "hi"}])
    assert plain["chat_template_kwargs"] == {"enable_thinking": False}
    assert "response_format" not in plain


def test_a_picture_goes_before_its_words():
    [message] = request([{"role": "user", "content": "This?", "images": ["aGk="]}])[
        "messages"
    ]
    assert message["content"] == [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,aGk="}},
        {"type": "text", "text": "This?"},
    ]


TWO = [
    {"role": "user", "content": "These?", "images": ["b25l", "dHdv"]},
    {"role": "assistant", "content": "Two cats."},
]
MINE = "<__media_" + "0" * 32 + "__>"


def test_the_pictures_are_put_in_the_text_with_the_servers_own_mark():
    messages = request(TWO)["messages"]
    text = "user <__media_aB3__><__media_aB3__> These? assistant Two cats."
    assert wire.prompt(text, messages, MINE) == {
        "prompt_string": f"user {MINE}{MINE} These? assistant Two cats.",
        "multimodal_data": ["b25l", "dHdv"],
    }
    plain = request([{"role": "user", "content": "hello"}])["messages"]
    assert wire.prompt("user hello", plain, None) == "user hello"


def test_a_message_whose_words_are_to_come_is_read_to_the_end_of_its_picture():
    begun = {"role": "user", "content": "", "images": ["b25l"]}
    [message] = request([begun])["messages"]
    assert wire.unfinished(message)
    assert not any(map(wire.unfinished, request(TWO)["messages"]))
    said = wire.prompt("user <__media_aB3__> end of the message", [message], MINE)
    assert said["prompt_string"] == f"user {MINE}"


@pytest.mark.parametrize(
    ("text", "mark"),
    [
        ("<__media_a__><__media_a__> and <__media_typed__>", MINE),
        ("<__media_a__> alone", MINE),
        ("<__media_a__><__media_a__>", None),  # somebody else's server
    ],
)
def test_pictures_that_have_no_sure_place_are_not_sent(text, mark):
    with pytest.raises(wire.ModelServerError):
        wire.prompt(text, request(TWO)["messages"], mark)


def test_text_as_it_is_written():
    said = list(
        wire.read(
            [
                OPENED,
                "",
                delta('{"content":"Good"}'),
                delta('{"content":" morning"}'),
                delta("{}", '"stop"'),
                END,
                DONE,
            ]
        )
    )
    assert "".join(c.content for c in said[:-1]) == "Good morning"
    assert said[-1] == End(
        stop_reason="stop",
        prompt_tokens=351,
        cached_tokens=319,
        output_tokens=86,
        read_ms=1042,
        write_ms=6214,
    )


def test_a_call_is_named_at_once_and_comes_whole_at_the_end():
    said = list(
        wire.read(
            [
                OPENED,
                calls(
                    '{"index":0,"id":"ApVV","type":"function",'
                    '"function":{"name":"set_reminder","arguments":"{"}}'
                ),
                calls('{"index":0,"function":{"arguments":"\\"title\\":\\"Call"}}'),
                calls('{"index":0,"function":{"arguments":" the dentist\\"}"}}'),
                calls(
                    '{"index":1,"id":"b2","type":"function",'
                    '"function":{"name":"list_events","arguments":"{}"}}'
                ),
                delta("{}", '"tool_calls"'),
                END,
                DONE,
            ]
        )
    )
    assert [c.calling for c in said[:-1] if c.calling] == [
        "set_reminder",
        "list_events",
    ]
    # each piece of the arguments as it is written, the second call's after the first's
    assert [c.arguments for c in said[:-1] if c.arguments] == [
        "{",
        '"title":"Call',
        ' the dentist"}',
        "{}",
    ]
    assert said[-2] == Chunk(
        tool_calls=[
            {
                "function": {
                    "name": "set_reminder",
                    "arguments": {"title": "Call the dentist"},
                }
            },
            {"function": {"name": "list_events", "arguments": {}}},
        ]
    )
    assert said[-1].stop_reason == "stop"


def test_a_call_cut_off_inside_is_never_made(caplog):
    said = list(
        wire.read(
            [
                calls(
                    '{"index":0,"id":"a","type":"function",'
                    '"function":{"name":"draft_email","arguments":"{\\"to\\":"}}'
                ),
                delta("{}", '"length"'),
                END,
                DONE,
            ]
        )
    )
    assert not any(c.tool_calls for c in said[:-1])
    assert said[-1].stop_reason == "length"
    assert "draft_email was cut off" in caplog.text


def test_thinking_is_kept_apart():
    [thought] = [
        c
        for c in wire.read([delta('{"reasoning_content":"Hm."}'), END, DONE])
        if isinstance(c, Chunk)
    ]
    assert (thought.thinking, thought.content) == ("Hm.", "")


def test_a_stream_that_stops_early_has_no_end():
    said = list(wire.read([OPENED, delta('{"content":"Good"}')]))
    assert not any(isinstance(c, End) for c in said)


@pytest.mark.parametrize(
    ("line", "words"),
    [
        ('data: {"error":{"code":500,"message":"no memory"}}', "no memory"),
        ("data: <html>", "not JSON"),
    ],
)
def test_a_server_that_fails_mid_reply_is_an_error(line, words):
    with pytest.raises(wire.ModelServerError, match=words):
        list(wire.read([OPENED, line]))


# ---------- a message whose rest is still to come ----------


def unfinished(words, *before):
    said = {"role": "user", "content": words, "unfinished": True}
    return request([*before, said])["messages"]


@pytest.mark.parametrize("closing", ["<end>\n", "\n<|im_end|>\n"])
def test_an_unfinished_message_is_read_up_to_its_last_word(closing):
    messages = unfinished("[9:41 AM]\nwhat is on")
    text = f"<user>[9:41 AM]\nwhat is on{closing}"
    assert wire.prompt(text, messages, None) == "<user>[9:41 AM]\nwhat is on"


def test_the_line_break_in_front_of_the_words_is_put_back():
    # the model's text leaves out the white space a message ends with
    messages = unfinished("[9:41 AM]\n")
    assert wire.prompt("<user>[9:41 AM]<end>\n", messages, None) == "<user>[9:41 AM]\n"


def test_words_said_before_are_not_taken_for_the_unfinished_ones():
    before = {"role": "user", "content": "yes"}
    text = "<user>yes<end><user>yes<end>"
    read = wire.prompt(text, unfinished("yes", before), None)
    assert read == "<user>yes<end><user>yes"


def test_an_unfinished_message_after_a_picture():
    before = {"role": "user", "content": "This one", "images": ["aGk="]}
    text = "<user><__media_a1__>This one<end><user>and<end>"
    assert wire.prompt(text, unfinished("and", before), "<img>") == {
        "prompt_string": "<user><img>This one<end><user>and",
        "multimodal_data": ["aGk="],
    }


def test_words_that_are_not_in_the_text_are_not_guessed():
    with pytest.raises(wire.ModelServerError):
        wire.prompt("<user>something else<end>", unfinished("hello"), None)


def test_the_server_is_not_told_of_the_mark():
    body = request([{"role": "user", "content": "and", "unfinished": True}])
    asked = wire.beginning(body, 1)
    assert asked["messages"] == [{"role": "user", "content": "and"}]
