# The calls Splash's screens use

Version `v0`, step 1 (talk), polished. This file is the contract between the web app in this folder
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
| `GET /v0/threads` | The chats, newest first (at most 100). Threads started by background jobs are not listed. | `{"threads": [{"thread_id", "title", "last_message_at", "running", "naming", "memory", "deleting"}]}` |
| `POST /v0/threads` | A fresh, empty chat. | `201` `{"thread_id"}` |
| `GET /v0/threads/{id}` | One chat, as it was shown. | `{"thread_id", "title", "turns": [Turn], "running", "naming", "memory", "deleting", "created_at", "stats": Stats}`; `404` when there is no such chat |
| `DELETE /v0/threads/{id}?unsaved=save\|discard` | Deletes a chat (see "Deleting a chat"). | `204` deleted; `202` `{"memory": "saving"}` it is being saved to memory and is deleted after; `409` `{"error": "not_saved" \| "saving" \| "busy"}`; `404` no such chat; `422` `{"error": "unsaved"}` when `unsaved` is anything else |
| `POST /v0/threads/{id}/save` | Saves a chat to memory now; the chat stays (see "Saving a chat to memory now"). | `202` `{"memory": "saving"}`; `204` nothing to do; `409` `{"error": "busy"}`; `404` no such chat |
| `POST /v0/threads/{id}/messages` | Sends a message and starts a turn. Body `{"text", "client_id"}`. | An event stream (below). `404` no such chat; `409` `{"error": "busy"}` a turn is already running there; `422` empty text |
| `GET /v0/threads/{id}/events?after={n}` | Joins the turn that is running in the chat (or ended in the last minute), from the event after `n`. `after=0` replays it from the start. | An event stream, or `204` when there is nothing to join |
| `POST /v0/threads/{id}/stop` | Stops the running turn. | `{"stopped": true \| false}`; the open stream then ends with `done` |
| `POST /v0/prepare` | The new-chat screen is open. The backend has the model read, while nobody waits, what every new chat begins with, so the first word comes sooner. Nothing is done while a turn runs. | `204` |

- `last_message_at` and `created_at` are ISO 8601 times in UTC.
- **`title`**: `""` for a chat with no message yet. With its first message it becomes the
  first 60 characters of that message, trimmed (the backend sets it when it records the
  message, a moment after the `turn` event: until then the screen names the chat by the
  same rule from the message it is sending). After the chat's first answer the backend
  writes a short name for it with the model and `title` becomes that name. **`naming`**
  is true while that name is being written: the screen reads the list again every two
  seconds while any chat is `naming`. If no usable name comes back, the first title stays.
- **`memory`** says whether what was said in the chat has been saved to the assistant's
  memory (harvested): `"none"` nothing has been said in it; `"pending"` not saved;
  `"saving"` being saved right now; `"saved"` saved, and nothing has been said since. A
  chat is saved by the backend some hours after it goes quiet, or when it is deleted with
  `unsaved=save`. A new message in a saved chat makes it `"pending"` again.
- **`deleting`** is true from a `202` answer to a delete until the chat is gone (or, if
  the saving failed, until it is `"pending"` again). The screen reads the list again every
  two seconds while any chat is `"saving"`.
- **`Stats`** is `{"context_tokens", "window_tokens", "turns", "summaries"}`:
  `context_tokens` is how many tokens the model read and wrote in the chat's most recent
  answering call, by the model server's own count (`null` before the first answer);
  `window_tokens` is the model's window; `turns` is how many messages the user has sent;
  `summaries` is how many times older turns were folded into a summary.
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

## Saving a chat to memory now

`POST /v0/threads/{id}/save` saves (harvests) a chat without waiting for it to go quiet.
The chat stays.

| `memory` | Answer |
|---|---|
| `"pending"` | `202` `{"memory": "saving"}`: saved in the background; `memory` is `"saving"` until it is `"saved"` |
| `"saving"` | `202` `{"memory": "saving"}`; nothing new is started |
| `"saved"`, `"none"` | `204`: nothing to do |

`409` `{"error": "busy"}` while a turn runs in the chat or it is being deleted; `404` no
such chat. While it is being saved, a message sent to the chat is refused with `409`
`{"error": "busy"}`. If the saving fails the chat is `"pending"` again.

## Deleting a chat

A deleted chat is gone from the list and reads as `404`. Its conversation is erased from
the chats' record. What was saved to memory from it stays (that is what saving is for).
The per-turn trace files (`data/traces`, kept for looking back while the product is
built) are not touched by a delete: they carry no chat id today.

What `DELETE /v0/threads/{id}` does depends on the chat's `memory`:

| `memory` | no `unsaved` | `unsaved=discard` | `unsaved=save` |
|---|---|---|---|
| `"none"`, `"saved"` | deleted, `204` | deleted, `204` | deleted, `204` |
| `"pending"` | `409` `{"error": "not_saved"}`: nothing is deleted | deleted with nothing saved, `204` | `202` `{"memory": "saving"}`: saved in the background, then deleted |
| `"saving"` | `409` `{"error": "saving"}` | `409` `{"error": "saving"}` | `202` if this chat's delete is already under way, else `409` `{"error": "saving"}` |

- A chat is never deleted unsaved by accident: that takes the explicit `unsaved=discard`.
- `409` `{"error": "busy"}` while a turn is running in the chat (stop it first).
- From a `202` until the chat is gone, `deleting` is true and a message sent to the chat
  is refused with `409` `{"error": "busy"}`.
- If the saving fails, the chat is kept: `memory` is `"pending"` again and `deleting` false.
- Saving is model work and can take a minute; the turn of another chat may wait behind it.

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
