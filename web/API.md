# The calls Splash's screens use

Version `v0`, step 1 (talk). This file is the contract between the web app in this folder
and the backend. It lists only what a screen that exists today needs; each later step adds
its own calls when its screen is designed.

Served by the backend at `http://127.0.0.1:8000` on the loopback address only, with no
sign-in (one person, one machine). Every body is JSON except the event streams.

**Only this backend's own page may call it.** A browser on this Mac will carry any
website's requests to the loopback address, so the backend refuses (`403`
`{"error": "forbidden"}`) a request whose `Host` is not `127.0.0.1` or `localhost`, and
one whose `Origin` is not the address it was served at. The page is served by the same
backend, so its calls go to its own origin. In development the dev server passes `/v0` on
to the backend (the page still calls its own origin).

## Calls

| Call | Does | Returns |
|---|---|---|
| `GET /v0/status` | Is the model ready? | `{"model": "waking" \| "ready" \| "unreachable", "version": "<backend version>"}` |
| `GET /v0/threads` | The chats, newest first (at most 100). Threads started by background jobs are not listed. | `{"threads": [{"thread_id", "title", "last_message_at", "running"}]}` |
| `POST /v0/threads` | A fresh, empty chat. | `201` `{"thread_id"}` |
| `GET /v0/threads/{id}` | One chat, as it was shown. | `{"thread_id", "title", "turns": [Turn], "running"}`; `404` when there is no such chat |
| `POST /v0/threads/{id}/messages` | Sends a message and starts a turn. Body `{"text", "client_id"}`. | An event stream (below). `404` no such chat; `409` `{"error": "busy"}` a turn is already running there; `422` empty text |
| `GET /v0/threads/{id}/events?after={n}` | Joins the turn that is running in the chat (or ended in the last minute), from the event after `n`. `after=0` replays it from the start. | An event stream, or `204` when there is nothing to join |
| `POST /v0/threads/{id}/stop` | Stops the running turn. | `{"stopped": true \| false}`; the open stream then ends with `done` |
| `POST /v0/prepare` | The new-chat screen is open. The backend has the model read, while nobody waits, what every new chat begins with, so the first word comes sooner. Nothing is done while a turn runs. | `204` |

- `last_message_at` is an ISO 8601 time in UTC. `title` is the first 60 characters of the
  chat's first message, trimmed, or `""` for a chat with no message yet. The backend sets
  it when it records that message, a moment after the `turn` event: until then the screen
  names the chat by the same rule from the message it is sending.
- Opening a chat (`GET /v0/threads/{id}`) also has the model read that chat ahead, so the
  next message there is answered sooner.
- `running` is true while a turn is running in the chat.
- **`Turn`** is `{"turn_id", "user", "answer", "stopped"}`: the message, what the assistant
  showed for it (Markdown text, without any closing sentence about how it ended), and how
  it ended: `null` for a normal answer, or a code from the table below.
- While `running` is true the last turn's `answer` may be incomplete: draw that turn from
  the event stream instead (`events?after=0`).
- `client_id` is any unique string the screen makes per message. Sending the same one again
  (a retry after a lost connection) joins the turn it already started; it never starts a
  second one.

## A turn belongs to the backend

Closing the page, reloading or losing the connection does **not** stop a turn. It runs to
its end and is recorded. Stopping is always the explicit call. After a reload the screen
reads the chat; if `running` is true it joins the events from 0.

## The event stream

`text/event-stream`. Each message has `id` (counting from 1 within the turn), `event` (the
kind) and `data` (JSON):

| `event` | When | `data` |
|---|---|---|
| `turn` | First, at once: the backend has the message. | `{"thread_id", "client_id"}` |
| `delta` | A piece of the answer arrived. | `{"text"}`. Glued together, a turn's deltas are its `answer`. |
| `tool_call` | The assistant started looking something up. | `{"name", "label"}`. `label` is the plain sentence for the screen: "Checking your calendar…". |
| `tool_result` | That look-up ended. | `{"name", "ok"}` |
| `done` | The turn ended. Always last; the stream then closes. | `{"stopped": null \| "<code>"}` |

A comment line (`: waiting`) is sent after every 10 seconds of silence.

A failure inside a turn is never an HTTP error: the stream ends with `done` and a code.

## How a turn can end

| `stopped` | What happened |
|---|---|
| `null` | The assistant answered. |
| `cancelled` | The user stopped it. |
| `cut_off` | The answer hit its length limit. |
| `time` | The turn hit its time limit. |
| `repeat` | It asked for the same thing twice and was stopped. |
| `empty` | The model said nothing. |
| `model_error` | The model server did not answer. |
| `context_overflow` | The chat is too long to read. |
| `max_steps`, `working_room` | It ran out of steps or room and answered with what it had. |
| `needs_decision` | It asked to change something. This step cannot show that question. |
| `busy` | Another part of the assistant held this chat for too long. Nothing was recorded, the message included: the screen keeps the message and offers to send it again. |

A turn that ended with `needs_decision` reads back with that code (`Turn.stopped`) while
its question is still waiting, which is until the next message in the chat. Every other
code reads back as it was sent, except `busy`, which leaves no turn.

## Nothing changes without a decision

The assistant works with all of its tools. One that would change something (a reminder, a
calendar event, a contact, a file) asks first, and step 1 has no screen for that question:
the turn ends there with `needs_decision`, nothing is changed, and the screen says it can
only look things up for now. The next message leaves the question behind. Step 2 gives the
question its screen.

One thing is written without asking: an email draft. A draft is never sent.
