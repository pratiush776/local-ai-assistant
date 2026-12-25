# The calls Splash's screens use

Version `v0`, step 2 (let it act). This file is the contract between the web app in this folder
and the backend. It lists only what a screen that exists today needs; each later step adds
its own calls when its screen is designed.

Served by the backend at `http://127.0.0.1:8000` on the loopback address only, with no
sign-in (one person, one machine). Every body is JSON except the event streams.

**Every request carries the window cookie** (`splash_window`, this launch's secret), or
it is refused (`403`). The Mac app's window is given it by its shell; a browser gets it
by opening, once, the address the backend prints when it starts (`/open?k=…`).

**Only this backend's own page may call it.** A browser on this Mac will carry any
website's requests to the loopback address, so the backend refuses (`403`
`{"error": "forbidden"}`) a request whose `Host` is not `127.0.0.1` or `localhost`, and
one whose `Origin` is not the address it was served at. The page is served by the same
backend, so its calls go to its own origin. In development the dev server passes `/v0` on
to the backend (the page still calls its own origin).

## Calls

The full-product demo adds `demo_at` to `GET /v0/status`, a local ISO date and time
such as `2026-12-16T08:48:00`. The Clock and the greeting on Today both follow
this time. Ordinary profiles omit this field and use the device clock. Chat history
always groups activity by the device's local date, even during a demo.

| Call | Does | Returns |
|---|---|---|
| `GET /v0/day?offset=0&overview=false` | Read today's plan (0) or tomorrow's (1) on the profile clock. | A [Day](#today) |
| `GET /v0/day?offset=0&overview=true` | Read Today with its brief and schedule. | A [Day](#today) with `morning` |
| `POST /v0/day/schedule` | Edit an entry or schedule a proposed activity in either profile. | Updated Day and morning, 409 for a stale entry, 422 for invalid input |
| `POST /v0/day` | Preview or change one local plan. | The updated [Day](#today) |
| `GET /v0/preparation` | Read the approved topics, the check hour and its status. | [Daily preparation](#daily-preparation) |
| `PUT /v0/preparation` | Save the approved topics and the check hour. | Updated preparation status |
| `POST /v0/preparation/run` | Request a background check now. | Current preparation status |
| `GET /v0/status` | Is the model ready (else why it can not start: `in_use` by another Splash on this Mac, `missing` from it, `unreachable` for any other reason), and is Splash away (see "Making a video")? | `{"model": "waking" \| "ready" \| "in_use" \| "missing" \| "unreachable", "model_label": "Qwen 4", "version": "<backend version>", "reminder_alerts": boolean, "away": null \| {"job_id", "thread_id", "kind": "video" \| "picture"}}` |
| `GET /v0/threads` | All chats with a user message, pinned first and then by most recent activity. Excludes background jobs. | `{"threads": [{"thread_id", "title", "last_message_at", "running", "naming", "memory", "deleting"}]}` |
| `POST /v0/threads` | A fresh, empty chat. | `201` `{"thread_id"}` |
| `GET /v0/threads/{id}` | One chat, as it was shown. | `{"thread_id", "title", "turns": [Turn], "running", "naming", "noting", "memory", "deleting", "created_at", "stats": Stats}`; `404` when there is no such chat |
| `DELETE /v0/threads/{id}?unsaved=save\|discard` | Deletes a chat (see "Deleting a chat"). | `204` deleted; `202` `{"memory": "saving"}` it is being saved to memory and is deleted after; `409` `{"error": "not_saved" \| "saving" \| "busy"}`; `404` no such chat; `422` `{"error": "unsaved"}` when `unsaved` is anything else; `500` `{"error": "leftovers"}` deleted, but not everything of it could be erased |
| `POST /v0/threads/{id}/save` | Saves a chat to memory now; the chat stays (see "Saving a chat to memory now"). | `202` `{"memory": "saving"}`; `204` nothing to do; `409` `{"error": "busy"}`; `404` no such chat |
| `POST /v0/threads/{id}/messages` | Sends a message and starts a turn. Body `{"text", "client_id", "attachments", "screen", "pasted"}`; `attachments` (optional, default `[]`) is a list of 0 to 4 ids of pictures uploaded to this chat (see "Pictures"); `screen` (optional) identifies an open app or Today detail (see "The island's apps"); `"open": true` (optional, a spoken message without attachments) lets it be taken back (see "A message that can be taken back"); `pasted` (optional, a list of strings) is the texts the person pasted into the message, each as it stands in `text`: the server takes no note about the person from one that is long. | An event stream (below). `404` no such chat; `409` `{"error": "busy"}` a turn is already running there; `409` `{"error": "away"}` while a video is made (see "Making a video"); `422` empty text with no picture; `422` `{"error": "attachments"}` more than 4 ids, an id twice, or an id that is not a picture of this chat; `422` `{"error": "screen"}` a `screen` not of its shape (nothing is started); `422` `{"error": "open"}` `open` on a typed message or on one with attachments |
| `POST /v0/threads/{id}/attachments` | Uploads a picture for a message of this chat (see "Pictures"). Body: the file's bytes; header `Content-Type: image/jpeg \| image/png \| image/webp`. | `201` `{"id", "kind": "image", "media_type", "bytes"}`; `413` over 5 MB; `415` another type, or bytes that are not a picture of that type; `404` no such chat; `409` `{"error": "busy"}` while the chat is being deleted |
| `GET /v0/threads/{id}/attachments/{attachment_id}` | A picture or a video of this chat. A `Range: bytes=a-b` (or `a-`, or `-n` for the last n) asks for one piece of it. | The bytes, as their media type, with `Cache-Control: no-store` (the browser keeps no copy) and `Accept-Ranges: bytes`; for a range, `206` with that piece and `Content-Range: bytes a-b/<size>`; `416` with `Content-Range: bytes */<size>` for a range that starts past the end; several ranges, or one that can not be read, get the whole file; `404` for anything that is not there |
| `POST /v0/threads/{id}/decisions/{request_id}` | Answers the question a turn is waiting on (see "Changes"). Body `{"answer": "yes" \| "no"}`. Add a fresh `client_id` to request a spoken continuation and use it for the speech and played routes. | An event stream: the rest of that turn. `404` no such chat; `409` `{"error": "decided"}` the question is not waiting; `409` `{"error": "busy"}`; `409` `{"error": "away"}` while a video is made; `422` `{"error": "answer"}` for any other answer |
| `POST /v0/threads/{id}/decisions/{request_id}/speech` | What Splash says to an answer in words that does not count, read aloud: the question's title once more or, when it `needs_press`, that it takes the button. No body. | A speech stream (below). `404` when that question is not waiting, or this Mac has no speech-out engine; `409` `{"error": "voice_off"}` while voice is not switched on or its engines are not loaded |
| `POST /v0/threads/{id}/changes/{request_id}/undo` | Takes back a change Splash made in the chat (see "Undo"). No body. Also while a turn runs there. | `{"undo": "done" \| null, "changed": [Ref], "line"}`; `404` no such chat, or a change that never had an Undo; `409` `{"error": "away"}` while a video is made; `409` `{"error": "busy"}` while the chat is held for a save or a delete |
| `GET /v0/threads/{id}/events?after={n}` | Joins the turn that is running in the chat (or ended in the last minute), from the event after `n`. `after=0` replays it from the start. | An event stream, or `204` when there is nothing to join |
| `POST /v0/threads/{id}/stop` | Stops the running turn. | `{"stopped": true \| false}`; the open stream then ends with `done` |
| `POST /v0/threads/{id}/take-back` | Takes back a message sent `open`. Body `{"client_id"}`. See "A message that can be taken back". | `{"taken": true \| false}`; `404` no such chat |
| `POST /v0/threads/{id}/turns/{turn_id}/unnote` | Takes back what the message of that turn changed in the notes about the person. No body. See "Notes about the person". | `204`, also when there is nothing to take back; `404` no such chat |
| `GET /v0/jobs/{job_id}` | One picture or video job (see "Making a picture"). | a Job; `404` when there is no such job |
| `POST /v0/jobs/{job_id}/cancel` | Cancels an active picture or video job. See "Making and animating a picture together" for linked jobs. No body. | the Job as it is afterwards; `404` when there is no such job |
| `POST /v0/jobs/{job_id}/speech` | What Splash says of a job that ended (its `said`), read aloud, once (see "Making a picture"). It first waits, at most 60 s, for the voice put away while the job was made to be loaded again. No body. | A speech stream (below). `404` when there is no such job, it has nothing said, or this Mac has no speech-out engine; `409` `{"error": "voice_off"}` while voice is not switched on or its engines are not loaded; `409` `{"error": "busy"}` while a turn runs in its chat or that chat's answer is still being spoken; `409` `{"error": "spoken"}` once it was read aloud |
| `POST /v0/prepare` | Today is open. What every new chat begins with is kept in a file the model loads in a moment, so the first word comes sooner. If it has changed, the model reads it again while nobody waits: not while a turn runs. The same happens after every request that may change something. | `204` |
| `POST /v0/ahead` | The person is saying their next message, hands-free. Body `{"thread_id": string \| null, "text", "screen"}`, all three: the chat (`null`: a new one), the words that are certain so far (`""` when none is yet) and the `screen` the message will carry, or `null`. The model reads up to there while they speak, so the message itself waits for less. Nothing is kept or shown of the words. Send it twice for a message at most: when speech begins, and at its first four certain words. Nothing is read, with the same answer, of a chat that is not there, or in which something runs; nor with an item of Today or a screen that can not be read, or when files were uploaded for the message. Not for a private chat. | `204` at once; `422` for a body of another shape |
| `GET /v0/apps` | The apps the island holds, their tabs (see "The island's apps"). | `{"apps": [AppInfo]}` |
| `GET /v0/apps/{app}/items?tab=&q=&cursor=` | One batch of an app's list. | `{"rows": [Row], "next", "what"}`; refusals below |
| `GET /v0/apps/{app}/items/{id}` | One item, open (Mail's email or draft, a Knowledge item). | an open item; refusals below |
| `POST /v0/apps/{app}/items/{id}/act` | A change made by hand (a reminder ticked, edited or deleted, a memory corrected or erased, a draft edited or deleted, a space edited, archived, brought back or deleted, a thing filed into a space or taken out). Body `{"action", "thread_id"}`, with `"text"` or `"fields"` for an action that takes them. | `{"changed": [Ref], "line"}`; refusals below |
| `POST /v0/apps/knowledge/files` | Adds a file to Knowledge by hand. Body: a multipart form, its `file` part and an optional `thread_id`. | `201` `{"changed": [Ref], "line"}`; refusals below |
| `POST /v0/apps/knowledge/spaces` | Makes a space in Knowledge by hand. Body `{"name", "description", "thread_id"}`, the last two optional. | `201` `{"changed": [Ref], "line"}`; refusals below |
| `GET /v0/waiting` | The questions waiting across the chats, oldest first. | `{"waiting": [{"thread_id", "request_id", "title", "thread_title", "refs"}]}` |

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
- **`memory_paused`** appears only as `true` on a `"pending"` chat when the initial
  automatic save and two delayed retries have failed. The chat list and the open
  chat both include it. The person can retry with the existing Save action. A
  successful save or a new message clears the pause.
- **`deleting`** is true from a `202` answer to a delete until the chat is gone (or, if
  the saving failed, until it is `"pending"` again). The screen reads the list again every
  two seconds while any chat is `"saving"`.
- **`Stats`** is `{"context_tokens", "window_tokens", "turns", "summaries"}`:
  `context_tokens` is how many tokens the model read and wrote in the chat's most recent
  answering call, by the model server's own count (`null` before the first answer);
  `window_tokens` is the model's window; `turns` is how many messages the user has sent;
  `summaries` is how many times older turns were folded into a summary.
- Opening a chat (`GET /v0/threads/{id}`) also has the model read that chat ahead, so the
  next message there is answered sooner. It waits a second for another chat to be opened,
  so going through chats reads only the last one.
- `running` is true while a turn is running in the chat.
- **`Turn`** is `{"turn_id", "user", "user_attachments", "parts", "reply_attachments",
  "jobs", "steps", "sources", "noted", "stopped", "ending"}`: the message, and the files it carries; what the assistant
  showed for it, in order (`parts`), and the files its replies carry, in order, then the
  picture of each of its jobs that is done; the picture jobs made in it, oldest first
  (`jobs`, always there, `[]` when there are none; see "Making a picture"); its steps, in
  the order they ended (`steps`, always there, `[]` when there are none): each a **Step**
  `{"name", "line", "ok"}`, the same as its stream's `tool_result` said it; what it read
  for its answer, the cited first (`sources`, `[]` when it read nothing; a turn recorded
  without the list is read as having none), the same as its stream's `sources` said it; what its message changed in the notes about
  the person (`noted`, null for nothing; see "Notes about the person"). A change is never
  a step (its receipt says what became of it), but for one made without asking that failed;
  nor is a request the chat moved on from before it ran, nor a web request that the model
  was told to make without the person's words. How it ended (`stopped`):
  `null` for a normal answer, or a code from the table below; and `ending`, always there:
  the sentence the backend wrote for the turn's end when it keeps one (today only for
  `unsupported`, see "Pictures"), else `null` (the page writes the other codes'
  sentences). Each file is an
  **Attachment** `{"id", "kind", "media_type"}`, `kind` one of `"image"`, `"audio"`,
  `"video"` (only pictures are sent today); both lists are always there, `[]` when
  there are none. `user` contains the submitted text, including any corrections
  to a transcript, or `""` for pictures alone. When supplied, `voice_input` is
  `true` for a microphone message and `false` for a typed one. Older turns may
  omit the field. `pasted` is there when texts were pasted into the message, as it was
  sent with it. A **part** is one of `{"type": "text", "text"}` (Markdown,
  without any closing sentence about how the turn ended; the texts of replies that follow
  one another are one part, joined by a blank line; never empty), `{"type": "decision",
  "decision": Decision, "outcome": Outcome, "undo": Undo}`: a question asked before a
  change, and what became of it, `{"type": "change", "change": Decision, "outcome":
  Outcome, "undo": Undo}`: a change made without asking (both in "Changes: made at once,
  or asked about first"), `{"type": "shown", "show", "count"}`: a
  list or an item the assistant showed, and `{"type": "hand", "line", "refs"}`: the quiet
  line of a change made by hand (both in "The island's apps").
- While `running` is true the last turn may be incomplete. Draw its parts up to and
  including its last decision whose `outcome` is not `"waiting"` (when it has none, no
  parts), then its event stream (`events?after=0`), which begins right after that point:
  after the answer to that question, or at the start of the turn. Its steps so far come
  from that stream alone, since the recorded steps of the part being joined are in it
  again; those before that point are in the turn read once it has ended.
- `client_id` is any unique string the screen makes per message. Sending the same one again
  (a retry after a lost connection) joins the turn it already started; it never starts a
  second one.

### A message that can be taken back

A spoken message may be half of a thought: the person pauses, its answer begins, and they
go on. Sent `open`, it can be taken back until its answer has reached them.

- `take-back` with its `client_id` answers `{"taken": true}` when the message is the chat's
  latest, was sent `open`, and is not settled. Its answer may still be written or already
  be complete. Its work and its speech stop, and the turn is erased: the message, the
  answer, what was read for it, its trace and its model calls. The chat is as if the
  message had never been sent. What it changed in the notes about the person is taken back
  with it (see "Notes about the person"). A question it left unanswered waits again. The chat stays,
  also when this was its first message. The answer to the call comes once all of this is
  done.
- A message is settled by the first step of its turn that changes something, asks the
  person a question or sends something out of the Mac (a web search, a page). Such a step
  waits until the message is 1.5 s old. Reading Splash's own lists or the connected mail
  settles nothing and waits for nothing. Deleting or saving the chat settles it too.
- `{"taken": false}`: nothing changed. The message stands, and what the person said since
  is a message of its own.
- The stream of a turn taken back ends with `done`, `"stopped": "taken_back"`. Draw nothing
  for it.
- What follows an answer (the chat's name, its summary) begins once the answer has been read
  aloud, at the latest 4 s after `done`.

The page takes a message back at the first real word it hears, as long as less than a second
of the answer has sounded, no word of an answer that is not spoken is drawn, and no change,
question or list is drawn. Until that word, a sound only holds the answer's voice back. The message
stays where it is and grows by what is heard, and its whole is sent as a new message with a
`client_id` of its own.

## Personal desktop profile

The personal Mac server marks its HTML with `data-splash-personal`. WebKit
also sets `window.splashDesktop` before loading. Either signal requires
reading `GET /v0/profile` before rendering a workspace.

- `GET /v0/profile` returns `{"name":"…","meeting":{"state":"new","thread_id":null}}`.
  The profile is made with an empty name when the app starts and has none.
  `meeting` says where the first meeting stands (below).
- `PUT /v0/profile` takes `{"name":"…"}` and returns the same shape. An empty name
  clears the greeting. Names are trimmed and accept up to 40 printable
  characters excluding angle brackets. A validation failure returns 422.

### The first meeting

Two who have just met: a chat like any other, which opens with a fixed line. What the
person tells is a note at once, as in every chat. Only a personal app has it. Every answer
carries `Cache-Control: no-store`.

- `state` is `new` (never begun), `talking` (open), `done` or `skipped`. It is `done` once
  the answer to the message in which the person says goodbye is out: the talk has no length
  of its own. It may go on after that. A message taken back takes that back too.
  `thread_id` is its chat in `talking` and in `done`, null without one. Somebody who had a
  profile before the meeting existed is `skipped`.
- Whether they said goodbye is found out once the answer is out. `GET
  /v0/meeting` waits for it: a second or two after an answer in the open meeting, ten at
  most. Read it when an answer is over.
- `GET /v0/meeting` returns

  ```json
  {
    "state": "talking", "thread_id": "…",
    "hello": "Hi, I'm Splash. I just moved in on this Mac, so I'm new here. What should I call you?",
    "lines": [{"id": "owner-name", "revision": 2, "heading": "name", "text": "Maya"}]
  }
  ```

  `lines` are the notes about the person that came from this chat, the oldest first, after
  what Splash calls them, when it knows a name, wherever that came from. A `heading` is
  `name`, `open`, `mind`, `day`, `way` or `also`; `open` is what they want to do, decide or
  talk about some other time and have not settled yet. A line is given other words or taken
  out as in About me, the name too: `POST /v0/owner/{id}` with its `revision` and `edit` or
  `forget`. Whether notes are still being written is `noting` of the chat. Without a chat
  (`new`, `skipped`, or `done` and the chat is gone) `hello` is null and `lines` empty.
- `POST /v0/meeting` begins it, also after `done` and `skipped`, or gives the open one:
  the same shape. The chat has a fixed title and no message. Its
  `GET /v0/threads/{thread_id}` carries `hello`, the same for as long as the chat exists.
- `POST /v0/meeting/skip` makes a `new` meeting `skipped`, and changes nothing otherwise:
  the same shape.
- `POST /v0/meeting/speech` takes no body and reads `hello` aloud, as a question is asked
  again (`…/decisions/{request_id}/speech`). 404 when no meeting is open, 409 `voice_off`.
- When its chat is deleted, or goes after 30 days, `done` stays `done`. An open meeting is
  `skipped` then, or `new` again when it was `new` before and nothing was said.
- When the app starts, an open meeting in which nobody has said a word is undone: its chat
  is deleted, and it is `new` again when it was `new` before, else `skipped`.

### Notes about the person

What the person tells about themselves, in any chat of a personal app, is noted after the
answer and known in the next chat. Nothing is noted in a private chat.

- **`noting`** of a chat is true from an answer's `done` until the notes of what was said
  are through: read the chat again every second and a half while it is. The chats of the
  last seven days are caught up with when the app starts.
- **`noted`** of a Turn is what its message changed:

  ```json
  {"lines": ["You go by June", "Wants to move into design"], "open": ["Redo the CV"],
   "out": 0, "settled": 1}
  ```

  `open` are the notes it gave of the kind `open`, `lines` all others: those that still
  stand as they were written, so one that is corrected, erased, ticked off or replaced
  later is not there any more. `settled` is how many `open` notes it took out that can
  still be put back, `out` how many others: 0 after the app was started again. All four
  are always there. `null` when there is none of them, and always in a private chat.
- `POST /v0/threads/{id}/turns/{turn_id}/unnote` takes the `lines` and the `open`
  ones out of the notes and puts back what the message had taken out or replaced, as far as
  that is still known. A note the person has corrected since is theirs and stays.
- `GET /v0/owner` returns `{notes}`, the notes for About me, the name first and then the
  newest first. Each has `id`, `kind` (a `heading` of the first meeting), `text`,
  `source`, `state` (`saved`), `revision`, `spaces`, `observed_at` (when it was told), and,
  where applicable, `turn_id` and `memory_id`. The list on Today of what is still open is
  made of these: the notes of the kind `open`, the newest first.
- `POST /v0/owner/{note_id}` takes `{action, revision}`. Use `edit` with `text`, `forget`, or
  `link` with a chosen `space_id` for a note that has a `memory_id`. `done` ticks off a note
  of the kind `open` (422 for any other): it goes, and `undone`, with the `revision` it had,
  puts it back as it was, until the app ends. 409 when there is nothing to put back.
  Success returns `{}`.
  Refresh after a 409 conflict. Invalid choices return 422. About me is a local tab. Its
  content is never included in the screen context sent with a message.
- Deleting a chat keeps the notes that came from it, without where they came from: their
  `thread_id`, `turn_id` and `source` are empty.

## Daily preparation

Once a day Splash looks up the public topics the person approved. The topics are the
permission: with at least one the look-up runs at the chosen hour, with none it does
nothing. Both profiles use the same worker and routes. Private sessions cannot
access them. Successful calls return `Cache-Control: no-store` and the same
JSON shape. A new personal profile starts with these values.

```json
{"hour": 3, "topics": [], "epoch": 0, "state": "off", "checked_at": null}
```

- `PUT /v0/preparation` accepts only `hour` and `topics`. Use whole hours from 0
  through 23 on the profile clock. Save at most three public search phrases of
  3–100 characters each. Validation rejects personal or invalid phrases with 422.
  A topic taken away takes what was found for it away, and `[]` stops the look-up.
- Send the latest `epoch` as `If-Match` on the PUT and on the bodyless
  `POST /v0/preparation/run`. A stale value returns 409. Read the current
  status before reconsidering a change. A manual run also returns 409 while there is
  no topic or the worker is busy. A successful run request starts asynchronous
  work. Poll GET while `state` is `running`, then refresh the Today overview.
- `state` is `off` (no topic), `idle`, `running`, `ready`, `partial` or `failed`.
  `checked_at` is a UTC timestamp or null.

The scheduler checks at startup and every five minutes for a due daily
run. It can catch up after the chosen hour when the model becomes available.
Incomplete runs can retry after 15 and then 30 minutes, for the topics still missing.
Only the approved phrases are searched for. The overview's `morning.findings` carries
what was found today, cited. Reading the overview performs no search.

## Today

The `/today` screen and chat share one plan per date. [Day and Change](../src/assistant/today/contract.py)
define the JSON fields. Dates use `YYYY-MM-DD` and times use `HH:MM` on the Mac. Use the
returned `today` and `now` even if the browser is on another clock.

The overview adds a `morning` snapshot for today. In the regular app,
`morning.live` is true. The snapshot includes timed calendar and reminder
entries, active plan blocks and date-only reminder findings. The plan alone
does not include calendar titles. A clock tick updates the countdown while
the view identifier stays valid for unchanged entries.

Use `POST /v0/day/schedule` only for an explicit local edit. Send
`action: "edit_item"`, the displayed `revision`, the entry’s opaque `item_id`,
and `time`. A new `title` is optional. Only calendar events take `minutes`.
For an activity, send the displayed morning revision, `idea_id` and either
`place` with a time and optional minutes, `remove`, or `complete`. Completing
a starter leaves the source reminder and plan unchanged. Read the updated
snapshot after a conflict. The sample profile retains `/v0/day/morning`
for its stepped clock and prepared sample activities. For older clients
that omit `overview`, offset zero returns the overview in the sample
profile and the plan in a personal profile.

Each `POST /v0/day` includes the displayed `date`, `revision`, a fresh `action_id` and one `action`.
Reuse that ID only to retry the same request after losing its response.

| Action | Input and effect |
|---|---|
| `prepare` | Send `intent` with the goal, result, first step, window and work minutes. It can include fixed commitments, a break, an end buffer and permission to shorten work to a minimum. Returns a preview in `proposal`. |
| `recover` | Preview the remaining hours today using the accepted inputs. After reporting partial or complete progress, edit the inputs instead. |
| `accept` | Replace `accepted` with the current preview and clear any earlier check-in for the day. |
| `dismiss` | Drop the preview and leave the accepted plan in place. |
| `review` | Send `review` on an accepted plan today with no pending preview. Its status is `done`, `partial`, `missed` or `skip`. Only `partial` requires `next_step`. Omit the step or send null for `skip`. |
| `clear` | Remove the selected day's plan, preview and check-in. |

An empty day can offer an editable `seed` from the previous day's check-in. It requires a
new preview and acceptance. Send `from_seed: true` on the first `prepare` after choosing
**Use this goal**. A correction invalidates that preview even if the goal was renamed.
A fresh preview stays independent even with an identical label. Reminder times in `due` are points. The plan's `remaining`
counts unscheduled work minutes. Only the person's check-in records progress.

Recheck on focus and after changes. A stale preview needs another preview before acceptance.
For a `409`, show the returned `detail` and read the latest day before another decision.
A `422` can ask for corrected inputs and a `503` means Splash could not verify the day.
Planning actions never change calendar entries, reminders or mail.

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

## Storage, versions and retention

The regular profile checks every 15 minutes for unpinned conversations with
successful memory processing and **more than 30 days** since the last user
message or assistant reply. Pending and failed memory saves stay. A new
message resets eligibility. Expiration skips a chat with an active turn or
render, waits for background summaries to stop and rechecks eligibility in
the deletion transaction. Saved facts and files explicitly marked Keep survive.
The thread list and individual chat responses include `"pinned": true` for
pinned chats. Private sessions have no storage access.

| Endpoint | Result |
|---|---|
| `GET /v0/storage` | Byte counts, free space, `threads` sorted by decreasing media size and `kept` media |
| `GET /v0/storage/pressure` | `free_bytes` and `low_space` (under the video engine's 10 GB floor), without indexing files |
| `GET /v0/storage/threads/{id}` | A single thread's inventory |
| `PUT /v0/storage/threads/{id}/pin` | `{"pinned": true}` exempts a chat from expiry. Passing false restores the previous deadline |
| `PUT /v0/storage/threads/{id}/files/{key}/keep` | Keep this file independently of the chat |
| `DELETE /v0/storage/threads/{id}/files/{key}` | Remove the chat's version only. Completed edits and videos remain available |
| `GET /v0/storage/kept/{key}` | A kept file with range support and `Cache-Control: no-store` |
| `DELETE /v0/storage/kept/{key}` | Remove the independent link. Any remaining chat link survives |

Storage reports `total_bytes` as the sum of `media_bytes` (chat files),
`kept_bytes` (files held solely by Keep), `knowledge_bytes` (index and source
files), `temporary_bytes` (media processing), `models_bytes` (the built-in model,
and the media and voice models on this Mac), and `other_bytes`
(shared database, settings and logs). These are logical file sizes. Keep uses
a hard link to immutable media in the same profile, so the bytes count once
and a kept file has no separate copy of the chat's title or prompt.

An inventory includes `thread_id`, `title`, `pinned`, `expires_at` (ISO time,
null while pinned), `extracted`, `bytes` and `files` oldest first. Each file is
an Attachment with `bytes`, `created_at`, `kept`, `origin` (upload, generation,
edit, video or kept) and ordered `source_ids`. A chat file's `root_id` connects
forks through removed intermediate versions. Only the first source establishes
parentage. The file's `version` and `source_label` identify a result and
its parent even after an intermediate edit was removed. A clip has
`duration_s` when known. Only the single-chat review includes a short
`label` from the operation description. Kept files have no ancestry outside
their original chat. The kept bytes themselves can contain original metadata.

Successful updates return 204. Missing files or threads return 404. A chat
in use, an unfinished rendering or an input awaiting a decision can return
409. A failed filesystem change returns 500. Removed versions disappear from
turn previews but messages stay until the conversation is deleted.

## Deleting a chat

A deleted chat is gone from the list and reads as `404`, and nothing of it is left to
retrieve: its row and its conversation are erased from the database (and overwritten in
the database file), with its pictures, sent or not, its picture jobs, its per-turn trace
records (`data/traces`) and the records of its model calls (`data/traces/model_calls`),
and the marks of the memories erased from it (see `POST /v0/apps/{app}/items/{id}/act`).
Existing memories, the notes about the person, separate People notes and files marked Keep
remain.

If the chat is deleted but something of it could not be erased, the answer is `500`
`{"error": "leftovers"}`: the chat is gone all the same, and deleting it again (which
answers `404`) retries its cleanup. Until the external records have been removed,
Splash keeps the chat and turn IDs needed to find them, without any message text.
The regular deletion sweep also retries outstanding records. Successful cleanup
removes those IDs and empties the database's write-ahead log.

What `DELETE /v0/threads/{id}` does depends on the chat's `memory`:

| `memory` | no `unsaved` | `unsaved=discard` | `unsaved=save` |
|---|---|---|---|
| `"none"`, `"saved"` | deleted, `204` | deleted, `204` | deleted, `204` |
| `"pending"` | `409` `{"error": "not_saved"}`: nothing is deleted | deleted without saving pending changes, `204` | `202` `{"memory": "saving"}`: saved in the background, then deleted |
| `"saving"` | `409` `{"error": "saving"}` | `409` `{"error": "saving"}` | `202` if this chat's delete is already under way, else `409` `{"error": "saving"}` |

- A chat is never deleted unsaved by accident: that takes the explicit `unsaved=discard`.
- `409` `{"error": "busy"}` while a turn is running in the chat (stop it first).
- From a `202` until the chat is gone, `deleting` is true and a message sent to the chat,
  and a picture uploaded to it are refused with `409` `{"error": "busy"}`; a change made
  by hand that names it is made, with no quiet line written there.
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
| `delta` | A piece of the answer arrived. | `{"text"}`. Glued together, the deltas between two questions are one text part of the turn. The one exception is `{"text", "ending": true}`: the sentence a turn ends with when it says something only the backend knows (`unsupported`, below); it is not part of the turn's text parts. `"after_receipt": true` with the first words after a change that was made: for the voice, which has just said the receipt, and leaves out a short first sentence that says it again. |
| `naming` | The assistant is writing a request: its tool is known, the rest of it is still to come. At most once in each of its replies, for the first request, and before that request's `tool_call`. None for a change, which may ask first, but for the two that take a while to write (a draft, a picture's description). | `{"label"}`: the plain sentence to show until the `tool_call`'s own takes its place, written by the backend from the tool alone: "Checking your calendar…", "Looking on the web…", "Writing a draft…", "Describing your picture…". |
| `tool_call` | The assistant started a step (a look-up, or a change it makes without asking), or (after a yes) making the change. | `{"name", "label"}`. `label` is the plain sentence to show while it runs, written by the backend from the tool and its arguments, never by the model: "Searching the web: tide times…", "Opening email 4…", "Adding the reminder \"buy milk\"…"; a tool whose arguments name nothing keeps its plain sentence ("Checking your calendar…"). |
| `tool_result` | That step ended. | `{"name", "ok", "line"}`: a Step. `line` is what the step leaves in the turn's trail, written the same way: "Searched the web: tide times", "Opened email 4"; when `ok` is false, in the tool's own words, never the error's: "tides.example.com: could not be read". |
| `change` | A change was made without asking, right after its `tool_call` and in place of its `tool_result`. One that failed has the `tool_result` of any step. | `{"change": Decision, "outcome": "done", "undo": Undo}`: the part of the turn it is (see "Changes"). `"back"` with it when a wrong one was taken back for it (see "Undo"): a sentence for the voice, not drawn. |
| `decision` | The assistant asks before changing something. `done` with `needs_decision` follows at once. | a Decision (see "Changes") |
| `job` | One event per job after a successful `outcome`. A combined picture and animation request emits two events in order. | a Job (see "Making a picture", "Making a video") |
| `show` | A tool made a list, opened an item, or closed the island, for the person. Right after its `tool_result`, before the reply. | a Show, or `{"app": null, "open": null}` for the island closed (see "The island's apps") |
| `changed` | After the `outcome` or the `change` of a change that was made, and after an `undone`. | `{"refs": [Ref]}` |
| `undone` | The message asked, in words, to take back a change of an earlier turn: one event for each. | `{"request_id", "undo": "done" \| null}`: what the receipt of that change offers from now on |
| `outcome` | What became of the question just answered. Only in the stream of an answer, after the change (for a yes) and before the assistant writes again. | `{"request_id", "outcome": "done" \| "failed" \| "declined"}`, and `"spoken"` with a change that was made: what became of it, in a sentence for the voice ("Reminder added: buy milk, Thursday, May 16."). The screen shows the receipt instead. `"undo": "open"` with it when the change can be undone, and `"back"` as in a `change`. |
| `sources` | What the turn read for its answer: once, right before `done`, on every ending of a turn that read anything. | `{"sources": [Source]}`: everything it read, once each, the ones the text cites first (see below) |
| `done` | The turn ended. Always last; the stream then closes. | `{"stopped": null \| "<code>"}` |

A comment line (`: waiting`) is sent after every 10 seconds of silence.

**Sources.** Everything the turn read for its answer is sent, cited or not. The model reads
each passage after its source tag, its own number after an S, and the answer's text marks
a sentence it took from a passage with that tag: `[Sn]`, `[Sn, Sm]` or `[Sn][Sm]`
(`[Sn, m]` is read as `[Sn, Sm]`). A bare number in brackets (`[2]`) is no marker: it is
the answer's own text. A **Source** is `{"n", "kind", "name", "detail", "text", "ref",
"url", "cited"}`: `n` the model's number (any, 7 or 12); `kind` one of `"mail"`, `"file"`,
`"memory"`, `"person"`, `"chat"`, `"web"`; `name` the source in words ("Mark's email",
"Lease 2026.pdf"); `detail` a line more about it, or `null`; `text` the passage read
(someone else's words: plain text, never HTML); `ref` the item it is (`{"kind", "id"}`,
as the apps name items) or `null`; `url` a web page's address or `null`; `cited` whether
the text marks it. Each source is sent once. The cited ones come first, in the order the
text first marks them, then the rest in the order the turn read them. A tag whose number
the turn did not read names nothing: no source is made of it. A turn that read nothing
sends no `sources` (its `Turn` has `[]`); a turn waiting on a question has none until the
stream of its answer ends, with what all its parts read, and one the chat moved on from
has none. The page numbers the cited sources 1, 2, … in their
order: a marker of one of them is drawn as that number, any other marker is not drawn,
and while the answer is still being written none is; the number is drawn after the
punctuation that follows the marker. The text is recorded as the model wrote it, markers
included; Copy copies it without them. A press on a marker or on any source's tag, cited
or not, opens the source's panel: its `name`, its `detail`, and its `text` as plain text
under "What Splash read" (none when `text` is empty), then Open: a source with `ref` opens
that item in the chat's island ("Open in Mail" for an email; "Open in Knowledge" for a
memory, a person or a file), one with an `http` or `https` `url` opens that page in a new
tab ("Open page"), any other has no Open.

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
| `model_error` | The model did not answer. |
| `model_in_use` | Another Splash on this Mac is using the model: there is room for it once. |
| `model_missing` | The model's file is not on this Mac. |
| `context_overflow` | The chat is too long to read. |
| `taken_back` | The message was taken back. The chat holds nothing of the turn. |
| `max_steps`, `working_room` | It ran out of steps or room and answered with what it had. |
| `needs_decision` | It asks before changing something (the `decision` just before). Answering continues the turn. |
| `busy` | Another part of the assistant held this chat for too long. Nothing was recorded, the message included: the screen keeps the message and offers to send it again. |
| `unsupported` | The message carries pictures and the model can not see them (see "Pictures"). The message is recorded; no model was asked. The stream's one `delta` with `"ending": true` holds the sentence to show. |

A turn that ended with `needs_decision` reads back with that code (`Turn.stopped`) while
its question waits, which is until it is answered or the next message is sent. Once it is
answered, the turn reads back with how it ended after the answer. Every other code reads
back as it was sent, except `busy`, which leaves no turn.

## Pictures

A message can carry up to 4 pictures. Each is uploaded to the chat first
(`POST /v0/threads/{id}/attachments`, the file's bytes as the body), and its `id` is then
sent in the message's `attachments`. A picture is JPEG, PNG or WebP, at most 5 MB; the
backend reads what it is from the file's own first bytes, and the `Content-Type` must
name the same type (anything else, SVG included, is `415`, and so is a file that can not
be opened as a picture or has more than 100 million pixels). A picture is read back with
`GET /v0/threads/{id}/attachments/{attachment_id}` (served `inline`, never sniffed as
another type, and never stored by the browser, so a deleted chat's pictures are not left
in its cache). Storage can remove even an upload that was never sent. Deleting or
expiring a chat removes its files except those explicitly marked Keep.

The model is sent the pictures with the message, on this turn and on every later turn of
the chat, so it can be asked about a picture again. What it gets is a copy made at the
upload: upright, on white where the picture is transparent, no larger than about a
million pixels, and without the data of the photo (place, camera). The copy is deleted
with the picture. The page shows the picture as it was sent, and editing uses it.

A picture is read as soon as it is uploaded, when nothing runs in the chat, so the answer
waits only for the words. It is quickest when the message carries the pictures in the
order their uploads ended, and none was taken out again.

- **With a model that does not see pictures**, a message with pictures gets no model
  call: the turn ends at once with `stopped: "unsupported"` and one `delta` with
  `"ending": true`, written by the backend: `"I can't see pictures yet."` The message is
  kept. Read back, the turn has `stopped: "unsupported"`, no parts, and the same sentence
  as its `ending`. On later turns the model is told, in words, that a picture was there.
- **A picture whose file is gone** (removed from the disk by hand) does not stop the
  chat: it is left out of what the model is sent, and the message it came with
  is followed by the line `[A picture the user attached here is no longer available.]`.
- In the chat list, a first message of pictures alone is titled `[picture]`.

## Editing a picture

With Pictures enabled, an edit can run directly from a chat using a text-only
model. Send `edit: true` on a message with instructions and one to four
`attachments`. The first id identifies the original or an earlier version
in this thread. Extra ids are ordered references. An optional `region` is
`[left, top, right, bottom]` in fractions of the upright picture dimensions
from 0 to 1, with positive area. Invalid bounds, an explicit edit without a
picture or instructions, or a region without edit mode give HTTP 422.
Explicit edit and region fields are kept on the turn for retry.

Direct requests also work without the flag. A follow-up can use an unambiguous
picture from the preceding turn. The `edit_picture` approval includes ordered
`source_ids` and the selected region when present. The server checks that the
files still match at approval and execution. Each approved edit uses the usual
picture job events and cancellation. Edit jobs include `source_ids` and return
a new PNG attachment on success. Following the first source back through earlier
jobs gives the revision history. Generated and uploaded pictures are both valid
sources. Deleting a chat removes its revisions except those explicitly marked Keep.

When Pictures is installed, `GET /v0/features` distinguishes `pictures.generation` and `pictures.editing`
for the generative editing engine. Simple adjustments can still run locally
when it is unavailable. The shared Pictures switch controls both kinds.

The standard local installation uses the eight-step Turbo adapter for generative
edits when compatible. A fallback to the regular engine can update an edit's
`steps` to 40 during setup. Read the current job for progress. Exact adjustments
run in one step. While a generative edit holds the chat model, `/v0/status`
reports `away.kind` as `"picture"`. Messages wait in the same way as during video.

## Animating a picture

When a video engine is installed, `GET /v0/features` includes
`"video": {"installed": true}`. Send `animate: true` with a single
attachment and a description of the motion. An explicit animation cannot
also be an edit or specify a region. Bad combinations give HTTP 422.
The turn stores the explicit flag for retry. The `animate_picture` approval
and video job have one `source_ids` entry, the first-frame reference.
Animation uses the video engine independently of the Pictures switch.
Normal video job progress, cancellation, playback and download apply.

## Making and animating a picture together

With Pictures on and video installed, a request to draw a new picture and
animate it uses `make_and_animate_picture`. The approval card has `kind`
`"picture"` and five rows for Picture, Size, Quality, Motion and Length.
It asks once before starting either job. Declining starts neither.

An approved request emits two `job` events after the same `outcome`.
The picture comes first. The video carries `source_job_id` equal to the
picture job's `id`. Until the picture is ready, the video waits without
`source_ids`. When the picture succeeds, the queued video gets that picture's
attachment as its sole `source_ids` entry. It uses the attachment as its
first frame. Both jobs stay on the same turn with separate progress, prompts
and results. Each successful attachment also appears in `reply_attachments`.

Cancelling a pending picture cancels its dependent video. If the picture
fails, the video cannot start. Cancelling the video alone leaves the
picture intact. Cancelling an already completed job leaves it unchanged.

## Making a picture

The person asks for a picture in the chat ("draw me a fox in the snow"); the assistant
asks for it with its tool, and **a job draws it in the background**. There is no
predicted time: how long a picture takes is not known in advance, so the backend and the
page say where a job is (in line, or the step it is on), never when it will be done. In
the chat, the assistant can say which step a picture is on, how long its finished steps
took and how long the current one has been running. The turn does not wait for it. A
picture **always asks first**, with the usual `decision` (`kind` `"picture"`, "Make this
picture?", the description, the size and the quality, and no `note`). A yes: the
answer's stream is `tool_call`, `outcome` (`"done"`), one `job` event with the Job, then
`done`; the backend writes no words for it, so the turn's words are whatever the
assistant wrote itself (or the sentence before its card, below), and the Job says
whether it is under way or waits behind others. A no: `outcome` (`"declined"`), and no
job is started. While pictures are switched off (see "Switching voice and pictures"),
the same request starts no job and asks nothing: the reply is `"Pictures are off. You
can turn them on in Settings, under Pictures."` One picture is drawn at a time; the
others wait in the order they were asked for. When the assistant asks for a picture or a video with no words of its own, in a
turn that has shown none, the backend says one sentence before the card, as `delta`
text and as that reply's text (read back as a `text` part before the `decision`, and
read by the model on later turns): one of a few, such as `"I wrote a prompt for your
picture. Have a look before I draw it."`, or for a video `"I wrote a prompt for your
video. Have a look before I make it."`, not the one the chat was told last. Words the
assistant wrote itself take its place. The page follows the job with
`GET /v0/jobs/{job_id}` (or by reading the chat again); once it is `done`, its picture
is in `attachment`, read like any picture of the chat
(`GET /v0/threads/{id}/attachments/{attachment_id}`), and also in its turn's
`reply_attachments`. The assistant can make pictures only when the backend's machine
file installs a picture engine (`[pictures]`, see `docs/machine.example.toml`) that can
be run.

**The order.** A job does not start while the turn that asked for it still runs (the
answer, and the work the backend does after it: the chat's summary and its name), nor
while the answer of the chat's latest turn is still being spoken. Until then it waits,
first in line, with `held` saying what it waits for; jobs behind it wait behind it. The
page says when a spoken answer finished playing or was stopped
(`POST /v0/threads/{id}/speech/played`); without that word, the backend takes the answer
as played once its whole sound could have played after its stream ended, and 3 s more
(at most 60 s after that end), and at once when nobody read it. When the machine file
says so (`put_away = true` in `[pictures]`), Splash is then away while the picture is
drawn, as for a video (see "Making a video", `away` with `kind` `"picture"`); otherwise
nothing is put away for a picture.

**What Splash says once it ended.** A job that ended `done` or `failed` has `said`, a
sentence written by the backend: once `done`, one of a few for its kind, such as
`"Your picture is ready."` or `"Your video is ready."` (not the one said last of the
chat's job of that kind, and the same one on every read); once `failed`,
`"I couldn't draw that picture: <its error, from a small letter unless it starts with
Splash>"` or `"I couldn't make that video: <its error>"`; a cancelled job has none. The
backend also keeps the sentence in the chat as a reply of the turn that asked for the
job, after whatever the chat holds by then (it waits for a turn running there to end,
and for a question waiting there to be answered), so the assistant reads it
in later turns; it is not one of that turn's `parts`. The page shows it under the job's
line and what the job made. Chats recorded before the backend stopped writing words for a
job hold a holding sentence as the turn's text (`"I'm on it."`, `"Your picture is in line
behind another one."`, `"Your picture is in line behind 2 others."`); the page leaves it
out once the turn's jobs have ended. In a chat whose answers are read aloud, the page has it read aloud when
it sees the job end (`POST /v0/jobs/{job_id}/speech`), unless something is being said;
the backend refuses it while a turn runs in the chat.

### Job

```json
{
  "id": "5f0c9e...",
  "kind": "picture",
  "state": "working",
  "step": 4,
  "steps": 8,
  "elapsed_s": 35.6,
  "ahead": 0,
  "size": "medium",
  "description": "a red fox asleep in the snow, watercolour",
  "attachment": null,
  "error": null,
  "held": null,
  "said": null
}
```

- `state`: `"waiting"` (in line), `"working"` (being drawn), `"done"`, `"failed"` or
  `"cancelled"`.
- `step` of `steps`: how many steps are finished (0 until the first ends; `steps` when
  done). `steps` is 4 for a quick picture and 8 for a normal one. While it works, the
  step being drawn is one more than `step`, at most `steps`: the page and the assistant
  both name that one ("Step 5 of 8" once 4 are finished).
- `elapsed_s`: seconds since it started being drawn, to its end once it has ended;
  `null` before it started.
- `ahead`: how many jobs are before it while it waits; `0` otherwise.
- `size`: `"small"`, `"medium"` or `"large"`. `description`: what is drawn, as the
  assistant asked for it.
- `attachment`: the picture, an Attachment `{"id", "kind": "image", "media_type"}`, only
  when `done`; else `null`.
- `error`: a sentence for the person, only when `failed`, else `null`:
  `"The picture could not be made."`, `"There was not enough memory to make the
  picture."`, `"The picture took too long and was stopped."` (after 10 minutes), or
  `"Splash was restarted before the picture was finished."`.
- `held`: while it waits first in line, what it waits for before it starts (see "The
  order"): `"turn"` (the page says "Starting after Splash finishes answering") or
  `"speech"` ("Starting after Splash finishes speaking"); else `null`.
- `said`: what Splash says of it once it ended `done` or `failed` (see "What Splash says
  once it ended"); else `null`.
- Deleting a chat cancels its jobs and removes them: they then read as `404`.

## Making a video

The person asks for a video in the chat ("make a video of an otter floating"); the
assistant asks for it with its tool, which **always asks first**, and a job makes it in
the background, in the same line as the pictures (one job at a time, in the order asked).
The assistant can make videos only when the backend's machine file installs a video
engine (`[video]`) that can be run; there is no switch for it.

- **The question** is a Decision with `kind` `"video"`, `title` "Make this video?",
  `action` "Make video", `rows` `[{"label": "Video", "value": <the whole description>},
  {"label": "Length", "value": "<n> seconds"}]`, `note` "Splash pauses everything else
  until it's done.", `done` "Video started", `not_done` "No video", `failed` "Couldn't
  start the video". `warning` follows the usual rule (it is `null` for a video: making
  one sends nothing, removes nothing and changes no trust). To change the length the
  person says so ("make it 8 seconds"): the assistant asks again, with `replaces` and
  `was`.
- **The length** is one of the lengths this Mac offers (this Mac: 4, 8, 15 or 30
  seconds): a length the person names is taken to the nearest offered one (a tie goes to
  the longer); with none named, 15 seconds.
- **A yes**: the answer's stream is `tool_call`, `outcome` (`"done"`), one `job` event
  with the Job, then `done`. There is **no reply text**: the job is the answer. A no:
  `outcome` (`"declined"`), then the assistant goes on as after any no.
- **The Job** of a video has `kind` `"video"`, and besides the picture's fields:
  `stage` (`"waiting"`, `"reading"` the description, `"drawing"` a piece, `"sharpening"`
  it, `"sound"` making its sound and its file, `"joining"` the pieces), `length_s` (its
  length in seconds; `size` holds the same number as text), and the piece being made,
  `piece` (from 1) of `pieces`. A video is made in 4-second pieces of 11 steps each, so
  `steps` is 11 for each piece, counted across the pieces. Once `done`, `attachment` is
  `{"id", "kind": "video", "media_type": "video/mp4"}`, read like any file of the chat
  (with `Range`, as a video player asks). Its `error` sentences: `"The video could not be
  made."`, `"There was not enough memory to make the video."`, `"Splash was restarted
  before the video was finished."`.

**While a video is made, Splash is away.** The answering model and the voice need the
memory the video takes, so from the moment the worker takes the video job until it ends
(done, failed or cancelled, its chat deleted, or the backend stopping):

- `GET /v0/status` has `away` `{"job_id", "thread_id", "kind": "video"}` (else `null`);
  `kind` is `"picture"` for a picture drawn with `put_away` (see "Making a picture").
- A new message (`POST /v0/threads/{id}/messages`), the answer to a question
  (`POST /v0/threads/{id}/decisions/{request_id}`) are refused with `409`
  `{"error": "away"}`. Rejoining a
  turn (the same `client_id` again) is not refused. The voice and pictures switches
  (`PUT /v0/features/...`) still answer: a voice switch made meanwhile applies when the
  voice comes back.
- The backend first waits for the turns that are running to end, then unloads the
  answering model and puts the voice away (`state` `"away"` in `/v0/features`), then
  makes the video. Its background work (saving idle chats to memory, Mail's fetch ahead,
  the model's reading ahead) waits.
- When the video ends in any way, the voice comes back, the model is loaded again
  in the background (`model` reads `"waking"`, then `"ready"`), and `away` is `null`.
- Cancelling the job (`POST /v0/jobs/{job_id}/cancel`) or deleting its chat ends it, also
  while the backend still waits for the turns to end.

## Changes: made at once, or asked about first

The assistant works with all of its tools. A change to what Splash keeps on this Mac and can
put back exactly (a reminder, a calendar event, a person, a draft: added, changed or deleted)
is **made at once**. The stream sends its `change` when it is made, and the turn goes on. Its
receipt says what was done, and offers Undo.

Any other change **asks first**: one to something outside this Mac (an email archived or
labelled, a web search that would send something of the person's), and a picture or a video.
So does every change in a turn that has text written by someone else in view (an email, a web
page, a file, read in this turn, or in an earlier one and still there in full), and every
change in a private chat. The turn's stream sends a `decision` and ends with `done` and
`needs_decision`; nothing has changed, and the question waits in the record, through a reload
or a restart. A yes applies only to this change.

Only the person can send a saved draft, using the separate Send action in Mail.

### Decision

The words of a change, for its question and for its receipt. A change made at once has the
same: those of the question it did not ask.

```json
{
  "request_id": "call_3",
  "kind": "reminder",
  "title": "Add this reminder?",
  "action": "Add reminder",
  "rows": [
    {"label": "Reminder", "value": "Submit the receipt", "was": null},
    {"label": "When", "value": "Thursday, December 10 at 5:00 PM", "was": "4:00 PM",
     "said": "Thursday at 5 PM"}
  ],
  "note": null,
  "warning": null,
  "needs_press": false,
  "done": "Reminder added",
  "not_done": "Not added",
  "failed": "Couldn't add the reminder",
  "replaces": "call_1",
  "refs": []
}
```

- **The words are written by the tool**, by code, from the very values it will run with,
  never by the model. They are kept with the question when it is asked, so a chat read
  back later shows what was asked, even when the thing it named has changed since.
- `kind`: `"reminder"`, `"event"`, `"person"`, `"draft"`, `"file"`, `"email"` (a change to
  the user's mail in Gmail: archive, add or remove a label), `"picture"` (see "Making a
  picture"), `"video"` (see "Making a video") or `"other"` (another tool of an outside
  service). It picks the card's icon; a kind the page does not know yet shows
  the generic icon.
- `title`: the question. `action`: the words of the yes button.
- `rows`: the change in plain words. **Every value that changes something is there**, as
  it will be saved: text exactly as written, dates and times in words ("Thursday,
  December 10 at 4:00 PM"; the year only when it is not this year), and a thing named by its
  number (a reminder, an event, a person) shown as what it is. Nothing is cut. A reminder
  that is only ticked off has its own words ("Mark this reminder done?", "Marked done") and
  no row for it. `was` is
  what the value was before, trimmed to the words that differ: for a change to something
  that exists, what it is now; for a corrected question, what the question before it
  said. `null` when it is new or unchanged. `said` is how the voice says the value, on a
  row it says in other words: a day and a time as a person says them ("tomorrow at 9 AM",
  "Friday from 1 to 3 PM"). It is for the voice: the page does not draw it.
- `note`: one plain sentence about the consequence, or `null`: "This can't be undone." for
  a change that removes or overwrites for good (nothing with an Undo says so); who receives
  something that is sent; whose
  mail an address will count as; the outside service a tool runs on.
- `warning`: set when the assistant has text written by someone else in view (an email,
  a web page, a file, read in this turn, or in an earlier one and still there in full)
  and this change sends something, removes something for good, or changes who is
  trusted: "Splash read an email before asking this. Emails can carry hidden
  instructions, so check this is what you asked for." (the source is named: an email, a
  web page, a file, or someone else's text). Set as well for a web search, or a page to
  read, that would send something of the person's they have not said in this chat: "This
  would send something to the web that you have not said in this chat: “Lumen”,
  “Studio”." `null` otherwise.
- `needs_press`: whether only the card's button says yes. Set with every `warning`, which is
  there to be read, and for what can not be taken back here: a change that deletes for good,
  sends something or happens at an outside service. The question then ends, aloud, with
  "Press the button for this one." When it is `false`, a yes in words will do (see
  "Answering").
- `done`, `not_done`, `failed`: the words of the receipt (below).
- `replaces`: the `request_id` of the question this one takes the place of (a correction),
  or `null`.
- `refs`: the items the change acts on (see "The island's apps"), fixed when the card is
  made: a yes binds to them. Always there; `[]` for a change to nothing that exists yet
  (the add above). A delete: `"refs": [{"kind": "reminder", "id": "reminder-42"}]`. While the
  question waits, those items are locked wherever they show.

### Outcome

What became of a question, in a `decision` part of a turn. A `change` part is `"done"`, or
`"uncertain"` when Splash stopped while making it (`"doing"` in a turn that is running):

| `outcome` | What happened | The receipt that takes the card's place |
|---|---|---|
| `"waiting"` | Not answered yet. Only the chat's last turn can have one. | (the card itself) |
| `"doing"` | Answered yes; the change is being made. | (the card, with the working line) |
| `"done"` | Answered yes; the change was made. | `done` · the rows' values, joined by ", " |
| `"failed"` | Answered yes; the change could not be made. | `failed` + "." |
| `"uncertain"` | Answered yes, and Splash stopped before the change recorded its result: it may or may not have happened. | "This may not have happened: Splash stopped while doing it. Check before asking again." |
| `"declined"` | Answered no. | `not_done` + "." |
| `"left"` | A message was sent instead of an answer. | `not_done` + ": you sent a message instead." |
| `"replaced"` | A message was sent instead, and the assistant asked again with a change (a later decision's `replaces`). | `not_done` + ": you changed it." |

### Answering

`POST /v0/threads/{id}/decisions/{request_id}` with `{"answer": "yes"}` or
`{"answer": "no"}` continues the turn. Its event stream is the rest of that turn: for a
yes, `tool_call` (the label says the change: "Adding the reminder \"buy milk\"…"), then
`outcome`, and no `tool_result`: the change is its receipt's, never a step; for
a no, `outcome` (`"declined"`) at once; then whatever the assistant does next (its text,
a look-up, another `decision`), then `done`. After a yes whose change was made, what is
next may be nothing: when nothing is left of the request, no text follows the `outcome`
and the stream ends with `done`; the receipt is the confirmation. When the assistant says
more than the receipt does (more than a short sentence, a question, or an answer from the
web), its text comes from the moment that is certain: what it has written so far in one
`delta`, then the rest as it is written. Anything shorter comes only with its next step (a
look-up, a change of the screen, another `decision`). Like a turn started by a message, it belongs to the backend: closing the
page does not stop it, and `events?after={n}` joins it.

- **A yes or a no in words**, said or typed, is read by the page, by fixed rules and never by
  the model (`core/cardAnswer.ts`; web/DESIGN.md, "The question card"), and sent here as a
  press is, with a `client_id` when it was said. The page sends no yes in words for a
  question that `needs_press`.
- A question is answered once. A second answer (two clicks, two tabs) is refused with
  `409` `{"error": "decided"}` and changes nothing: the screen reads the chat again.
- `409` `{"error": "busy"}` while a turn runs in the chat or it is held for a save or a
  delete. If another part of the assistant holds the chat for too long, the stream ends
  with `done` and `busy`, and the question is still waiting.
- **A message sent while a question waits answers it**: the question's outcome becomes
  `"left"`, and the assistant reads the message with the question beside it. If the
  message corrects the question ("Actually, make it five"), the assistant asks again: the
  new decision names the old one in `replaces` and carries `was` on each value that
  changed, and the old one's outcome reads `"replaced"`.
- If one reply asks about two changes, the questions come one at a time: the stream of the
  first answer brings the second `decision`.
- A message that corrects a question may be followed by a change made at once: it names the
  question in `replaces` all the same.

### Undo

`Undo`, beside every `outcome`: `"open"` the change can be taken back; `"done"` it was;
`null` it can not: it never could (what is outside this Mac), it was not made, or what it
changed was changed again since, or is gone, and stays as it is. It is read anew with the
chat. Also a change made after a yes has it.

- **By the receipt's button**: `POST /v0/threads/{id}/changes/{request_id}/undo`. Everything
  is as it was before the change, or nothing is done. `undo` in the answer is what the
  receipt offers from now on. `line` says what came of it: "Removed again: Call the bank,
  Thursday, December 24 at 9:00 AM." (an add), "Back as it was: …" (a change), "Back again:
  …" (a delete), or, with `null`, "… was changed since, so I left it as it is." and "… is not
  there any more.". A second press of one undone answers as the first did. `changed` names
  the items to read again. The model reads, in front of the next message, that the person
  took it back.
- **In words**: a message that says nothing else ("undo that", "take it back", "no, not that
  one") is answered by code, without the model. The turn's stream has an `undone` for each
  change, `changed`, and the lines as its text. It means the changes of the last turn that
  made any and still has them, "the last one" the newest alone; said again, the ones before
  those.
- **By naming the right one**: "No, I meant the bank." right after the dentist's reminder was
  deleted deletes the bank's, and the dentist's comes back first: its `undone` and `changed`
  are sent before the `change`. It takes the same change of another item, the only one like
  it that the turn before made, and words that call that one wrong ("I meant …", "not the …",
  "wrong one", or a no to begin with when Splash had asked nothing); not "too", "also",
  "both" and the like.
- What Undo needs is kept with the chat, and goes with it.

## The island's apps

**The page owns the screen; the backend owns the truth.** Which app is open in a chat's
island, its tab, its search words, the email open and where the list is scrolled are the
page's alone: opening, closing, going back, a tab, a search and scrolling send nothing,
and a reload loses them. The page reads the lists and keeps them; the backend says what
is in them, says what the assistant showed and changed, and is told what is on the
screen with each message.

A **Ref** names one item: `{"kind": "mail" | "draft" | "reminder" | "event" | "memory" |
"person" | "file" | "space", "id": "<string>"}`. A reminder's id and an event's are the
kind and the number in its store: `{"kind": "reminder", "id": "reminder-42"}`,
`{"kind": "event", "id": "event-7"}`. A **Row** is an item as a list shows it, with its
`ref` and its `pos`, its position on that list counting from 1 (the number the row shows,
the number the person says).

### `GET /v0/apps`

The apps the island can hold, in the order the page lists them. The first tab is where an
app opens. `kinds`: the kinds of its items' refs; `kind` is the first of them (Calendar
holds two kinds, Knowledge four). `search`: takes `q`. `open`: has `GET .../items/{id}`.
`actions`: what `.../act` takes. No refusals.

```json
{
  "apps": [
    {"app": "mail", "title": "Mail", "kind": "mail", "kinds": ["mail", "draft"],
     "search": true, "open": true, "actions": ["edit", "delete", "send", "send_answer"],
     "tabs": [{"id": "all", "label": "All"}, {"id": "unread", "label": "Unread"},
              {"id": "starred", "label": "Starred"}, {"id": "drafts", "label": "Drafts"}]},
    {"app": "reminders", "title": "Reminders", "kind": "reminder", "kinds": ["reminder"],
     "search": false, "open": false, "actions": ["done", "undone", "edit", "delete"],
     "tabs": [{"id": "today", "label": "Today"}, {"id": "week", "label": "This week"},
              {"id": "later", "label": "Later"}, {"id": "done", "label": "Done"}]},
    {"app": "calendar", "title": "Calendar", "kind": "event",
     "kinds": ["event", "reminder"], "search": false, "open": false,
     "actions": ["done", "undone", "edit", "delete"],
     "tabs": [{"id": "today", "label": "Today"}, {"id": "tomorrow", "label": "Tomorrow"},
              {"id": "week", "label": "This week"}, {"id": "later", "label": "Later"}]},
    {"app": "clock", "title": "Clock", "kind": "reminder", "kinds": ["reminder"],
     "search": false, "open": false, "actions": [], "tabs": []},
    {"app": "knowledge", "title": "Knowledge", "kind": "memory",
     "kinds": ["memory", "person", "file", "space"], "search": true, "open": true,
     "actions": ["correct", "erase", "edit", "archive", "restore", "delete", "file",
                 "unfile"],
     "tabs": [{"id": "all", "label": "All"}, {"id": "spaces", "label": "Spaces"},
              {"id": "memories", "label": "Memories"}, {"id": "people", "label": "People"},
              {"id": "files", "label": "Files"}]}
  ]
}
```

**Knowledge** is what Splash keeps about the person: their memories, the people they
know and their files, all of them on its first tab (`all`) and each kind on a tab of its
own (`memories`, `people`, `files`). The notes about the person (`GET /v0/owner`) are
memories like the others here. They stand in About me too, under their headings, with what
Splash calls the person. The page alone opens that tab: the assistant is not told of it,
has no tool that lists or opens it, and reads a message sent while it is open as one sent
with no app open (see `screen`). An item's id is its kind and its store's id:
`memory-12`, `person-3`, `file-<doc id>`, `space-4`, and its ref carries that id:
`{"kind": "memory", "id": "memory-12"}`.

**Spaces** (the `spaces` tab) are the person's areas of life ("Health", "Moving house"),
each a name and what it is for, made by hand (`POST /v0/apps/knowledge/spaces`). Memories,
people and files are filed into a space by hand (`act`'s `file`, `unfile`); a thing may be
in several spaces or none; a chat is never filed. A space holds its name, what it is for,
whether it is archived, and its links, never a copy of what is filed: what is filed stays
where it is kept, and a space deleted takes only itself and its links. A thing erased or
deleted (a memory erased, a person or a file removed) leaves the spaces it was in. A space
is not in `all` or its search: `all` is what Splash keeps.

**Calendar** lists the events and the reminders not done, on each of its tabs, in one order:
by day, then time, a reminder with no time first on its day, an event before a reminder at
the same time. The overdue reminders are on Today, before the rest, and on no other tab. A
reminder marked done leaves the list; Reminders still holds it on Done.

**Mail's Drafts tab** (`drafts`) lists the person's drafts, the ones Splash wrote for them
and kept in this Mac's store (not Gmail's drafts), most recently changed first. A draft's
id is `draft-<its store id>`: `{"kind": "draft", "id": "draft-4"}`. The tab is read from
the store alone, so it answers while Gmail is not connected too; a search (`q`) is of
emails only, whatever tab it is made from. A draft is opened, and edited, deleted or
sent by hand (`.../act`): a draft is sent only by the person's own press on the page,
never by the assistant, which has no tool that sends. The assistant moves to Mail's other tabs
(its `screen` tool) but not to this one; while it is on the screen, the assistant is told
the drafts on it, as for any list.

### `GET /v0/apps/{app}/items?tab=&q=&cursor=`

At most one of `tab` and `q`, but on Knowledge's `spaces` tab, whose search reads the
spaces alone (below); with neither, the app's first tab. `cursor` is the previous
answer's `next`, sent with the same `tab` / `q`. A batch is 25 rows (Clock: all, at most
20); the page stops at 200 rows. `"next": null` at the list's end. A search may be slow
(it goes to Gmail): the page shows its waiting state until the answer comes.

`GET /v0/apps/mail/items?tab=unread`

```json
{
  "rows": [
    {"ref": {"kind": "mail", "id": "18c2f4a9b7e01d55"}, "pos": 1, "sender": "Mara Quinn, me",
     "subject": "Re: Saturday hike", "when": "9:27 AM", "count": 3, "unread": true,
     "starred": false, "draft": true},
    {"ref": {"kind": "mail", "id": "18c2e0b13c4f9a20"}, "pos": 2, "sender": "Northwind Books",
     "subject": "Your order has shipped", "when": "Yesterday", "count": 1, "unread": true,
     "starred": true, "draft": false}
  ],
  "next": "bTp1bnJlYWQ6MjU",
  "what": "unread emails"
}
```

A Mail row is one conversation. `sender` names its people as Gmail's list does: the
others who wrote in it, in the order they first wrote (each by name, else address), then
`me` when the owner wrote too ("Mara Quinn, me"); a single email, its sender; a
conversation of only the owner's messages, who it was sent to ("To: Sarah Baker").
`subject` and `when` are its newest message's, and `count` is how many messages it has (1
for a single email). `unread` and `starred` are true while any message in it is, or while
the Unread or Starred tab holds it; the Unread tab holds a conversation while any message
in it is unread. Until the copy kept on this Mac holds a conversation's text, its row
knows only the newest message: `sender` comes from it alone, and `unread` and `starred`
from it and the tabs that hold the conversation. A row of a search (`q`), or of a list
past the copy's end, comes straight from Gmail and knows only its newest message. `draft`
is true while a draft of the Drafts tab answers the conversation: the page says "Draft",
quietly, after its people, as Gmail's list does.

A row of the Drafts tab: `{"ref", "pos", "to", "subject", "preview", "when"}`, `to` the
address it is to, `preview` the first words of its text (at most 120 characters, its
lines joined by spaces), `when` when it was last changed, written as a Mail row's.

The status field `reminder_alerts` reports whether timed alerts are configured on
the host Mac. While `away` is set, checks wait. The flag says nothing about macOS
permissions or delivery. Older servers omit it.

The rows of the other apps: Reminders
`{"ref", "pos", "text", "when", "date", "time", "done", "overdue", "note"}` (`date` the
day as stored, `YYYY-MM-DD`, and `time` the time of day, `HH:MM` on a 24-hour clock or
`null`: what the row's form starts from; `when` is the two as the person reads them;
`note` the reminder's notes, its extra details, or `null` for none); Calendar's are of
two shapes, told apart by the ref's `kind`: a reminder's is its row on Reminders, an event's
`{"ref", "pos", "title", "when", "date", "start", "end", "where", "invited_by"}` (`date`
the day it starts as stored, `YYYY-MM-DD`, and `start` and `end` its times of day, `HH:MM`
on a 24-hour clock: what the row's form starts from; `where` may be `null`; `invited_by`
is the address of who sent an invitation, `null` for the person's own event).
An optional `origin` is `demo` for imported samples and `local` for events created
in Splash. Existing events without an origin keep it unknown. Clock (still to come today, no tabs) `{"ref", "pos", "text", "when"}`.

Knowledge's rows have one shape whatever their kind:
`{"ref", "pos", "kind", "title", "line", "date", "progress"}`, newest first by `date` (two
of one moment: by kind, then by id). A tab of one kind is the same list holding that kind
only, in the same order, batches and cursor. `kind` is the ref's. `title`: a memory's text, a
person's name, a file's name. `line`, one muted line (possibly `""`):

- a memory, where it came from: `From the chat <the chat's title>` (`From a chat` while
  that chat has no title), `From a chat that was deleted`, `From <file name>`, `From a file
  that is no longer here`, or, from anywhere else, `Saved <day>`;
- a person: their first label, then `a change waits for your yes` while a change Splash
  proposed about them waits for a yes: `My dentist, a change waits for your yes`,
  `A change waits for your yes`, `My dentist`, or `""`;
- a file: while it is being read, the stage in words and which of 4:
  `Waiting to be read, stage 1 of 4`, `Reading it, stage 2 of 4`, `Indexing it, stage 3
  of 4`, `Saving it, stage 4 of 4`; else `Added <day>`.

A `<day>` is written as the person's Mac writes days ("Tuesday, December 1"). `date` is an
ISO moment in UTC (a memory: when it was observed, or last corrected; a person: when they
were last changed; a file: when it was added), `null` when the store has none.
`progress` is `{"done", "of"}` while a file is being read (`of` is `0` until the number of
its passages is known), else `null`. While any row of a Knowledge list the page shows has
`progress`, the page reads that list again every 2 seconds, and stops once none has. A
search (`q`) keeps the items of every kind whose words hold the
search words, in any case: a memory's text; a person's name, other names and labels,
addresses and current notes; a file's name and title. It reads the words alone (no model
call, nothing by meaning). `what` is the tab's label in lower case (`"all"`, `"spaces"`,
`"memories"`, `"people"`, `"files"`), or for a search
`items matching "<the search words>"`.

The `spaces` tab holds the spaces alone, of the same row shape with one key more,
`archived` (`true` or `false`; no other row has it): the active spaces, the most
recently changed first, then the archived ones, the same way. `title` is the space's
name; `line` says `Archived` when it is, how many things are filed in it (`Nothing
filed`, `1 thing`, `<n> things`), and what it is for on one line, joined by ` · `
(`Archived · 3 things · Check-ups and the 10K`, `Nothing filed`); `date` when it last
changed (made, edited, archived, brought back, or something filed into it or taken out);
`progress` `null`. A search on it (`?tab=spaces&q=`) keeps the spaces whose name or what
they are for holds the words, in any case, with `what` `spaces matching "<the search
words>"`; it is the one tab that takes `q` with it. A search with no tab, or with another
tab, reads what Splash keeps, never a space.

| Case | Answer |
|---|---|
| no such app | `404` `{"error": "not_found"}` |
| `tab` not one of this app's tabs (any `tab` for Clock) | `422` `{"error": "tab"}` |
| `q` to an app with no search, `q` empty after trimming, or both `tab` and `q` (but Knowledge's `spaces`) | `422` `{"error": "query"}` |
| `cursor` this backend did not make for this `tab` / `q` | `422` `{"error": "cursor"}` |
| Gmail not reached (a search, or past the copy's end) | `502` `{"error": "unreachable"}` |
| Mail with neither Gmail nor the demo mailbox connected, Gmail signed out, or its sign-in not readable (never the Drafts tab) | `409` `{"error": "not_connected"}` |

A Mail list refused `not_connected` is not an empty mailbox: the page says why in the list's
place, by Gmail's entry in `GET /v0/connections` ("Gmail isn't connected." with
**Connect Gmail**, "You're signed out of Gmail." with **Sign in**, or "Finishing the Gmail
sign-in…" while one runs), each button opening Settings on Connections. The tabs stay, and
the Drafts tab is read as ever. The demo mailbox counts as connected.

### `GET /v0/apps/{app}/items/{id}`

The open item. Mail and Knowledge have one. A Mail item's text is someone else's: shown
as plain text only.

```json
{
  "ref": {"kind": "mail", "id": "18c2f4a9b7e01d55"},
  "subject": "Saturday hike",
  "messages": [
    {"who": "Mara Quinn", "when": "Thursday, December 10 at 9:27 AM",
     "text": "Perfect. See you at 8 at the trailhead lot.", "unread": true},
    {"who": "Jon Avery", "when": "Wednesday, December 9 at 7:40 PM",
     "text": "Yes! You drive, I'll bring the map. Meet at 8?", "unread": false},
    {"who": "Mara Quinn", "when": "Wednesday, December 9 at 6:12 PM",
     "text": "Are we still on for Saturday? I can drive if you bring the map.",
     "unread": false}
  ],
  "drafts": [
    {"ref": {"kind": "draft", "id": "draft-4"}, "to": "mara.quinn@example.com",
     "subject": "Re: Saturday hike", "body": "8 at the trailhead works. I'll bring the map.",
     "when": "9:41 AM",
     "reply": {"ref": {"kind": "mail", "id": "18c2f4a9b7e01d55"}, "subject": "Saturday hike"}}
  ]
}
```

`messages` are the conversation's, newest first; `unread` says whether that message is
unread. `subject` is the conversation's first message's. `drafts` are the drafts that
answer it, oldest first, each as a draft opened (below): a reply lives in its
conversation, as in Gmail. The page shows them at the conversation's end, after its last
message, each marked "Draft" with its own foot (Edit in place, Delete, Send). What the
model reads of an email open is its messages alone.

`404` `{"error": "not_found"}` for no such app, an app with no open item, or no such
item; `502` `{"error": "unreachable"}` when Gmail is not reached for a text not yet in the
copy; `409` `{"error": "not_connected"}` as for the list.

A draft opened (`GET /v0/apps/mail/items/draft-4`) is the person's own text, as stored:

```json
{
  "ref": {"kind": "draft", "id": "draft-4"},
  "to": "mara.quinn@example.com",
  "subject": "Re: Saturday hike",
  "body": "8 at the trailhead works. I'll bring the map.",
  "when": "9:27 AM",
  "confirms": false,
  "reply": {"ref": {"kind": "mail", "id": "18c2f4a9b7e01d55"}, "subject": "Saturday hike"}
}
```

A draft can also have `sending: true` while a send is active, or `unconfirmed` with
an opaque attempt ID when Gmail may have accepted a message. These states also apply
inside a conversation. Hide Send, Edit and Delete. The person can check an active
send by refreshing the draft. After checking Sent in Gmail, they can unlock an
uncertain draft with `action: "acknowledge_send"` and its exact attempt ID in `text`.
Success returns the draft ref in `changed` and a null `line`. This action never sends
a message. A stale acknowledgement cannot release another attempt.

`confirms` says whether Gmail asks its own confirmation of a send (its connection's send
is marked so, and it has not stopped asking): the page then skips its own question, and
puts Gmail's to the person when it comes (`send`, below). `false` when Gmail is not
connected.

`reply` is `null` for a draft that answers no email; for a reply, the conversation it
answers: its ref, and its subject (its first message's), read from the copy kept on this
Mac (`"subject": null` when the copy does not hold it). That email's text is never sent
with the draft. A draft opens while Gmail is not connected too. A reply opened from the
Drafts tab opens its conversation (`reply.ref`), the draft at its end taking the focus;
the way back returns to the Drafts tab, the focus on the draft's row. When that
conversation can not be read (not connected, gone) or does not hold the draft, the draft
opens alone, with the line "A reply to “…”" ("A reply to an email" without its subject).
A draft that answers no email opens alone.

A Knowledge item opened has one shape whatever its kind, so the page draws it without
knowing the kind:

```json
{
  "ref": {"kind": "memory", "id": "memory-12"},
  "kind": "memory",
  "title": "Dee and the user share the bank statement",
  "subtitle": null,
  "sections": [
    {"heading": "Came from", "count": null,
     "blocks": [{"type": "chat", "thread_id": "c8a1f0e2", "title": "Bank errands",
                 "date": "2026-12-01T12:00:00.000000+00:00", "exists": true}]},
    {"heading": "Linked", "count": 2,
     "blocks": [{"type": "links", "items": [
       {"ref": {"kind": "person", "id": "person-3"}, "title": "Dana Whitfield",
        "line": "My sister"},
       {"ref": {"kind": "file", "id": "file-9f2c"}, "title": "statement.pdf",
        "line": "Added Monday, November 30"}]}]},
    {"heading": "Spaces", "count": 0, "blocks": []}
  ],
  "actions": ["correct", "erase", "file", "unfile", "spaces"]
}
```

`subtitle` may be `null`. `actions`: what `.../act` takes for this item. A section with
nothing to show is left out, but for "Spaces" on a memory, a person or a file and "In
this space" on a space, which are always there (the page draws the card's heading row
and its action alone). `count`: how many rows the section shows (each link, line, chat
and text one), the number the page puts after its heading; `null` for a section the page
draws with no number ("Came from", "How to reach them", "What it's for"). The blocks, a
closed set (the page leaves out a block of a type it does not know):

- `{"type": "text", "text"}`: plain words, shown as plain text.
- `{"type": "lines", "rows": [{"label", "value", "state"}]}`: label and value rows, such
  as an address and whether it is confirmed; `state` is a few words or `null`.
- `{"type": "links", "items": [{"ref", "title", "line"}]}`: other Knowledge items, each
  opened by its ref's id; `line` as the item's row has it, or how it is related.
- `{"type": "chat", "thread_id", "title", "date", "exists"}`: the chat a memory came from.
  `exists` false: that chat was deleted (a deleted chat leaves its memories), and `title`
  and `date` are `null`; else `date` is the moment of the chat's last message.

What each kind shows:

- **A memory**: `title` its text; `subtitle` `Saved <day>` only when "Came from" shows no
  day of its own (a chat still there, or a file still there, has one), else `null`.
  "Came from": a `chat` block, or for one from a file a `links` block to it (a `text`
  block `From a file that is no longer here` when it is gone); a memory of any other
  origin has no such section. "Linked": a `links` block of the people whose name or
  another of their names is in its text as a whole word, in any case ("Ann" is not in
  "Anna"), then the files it points to, but for the file "Came from" shows. "Spaces"
  (below). Actions `correct`, `erase`, `file`, `unfile` and `spaces`.
- **A person**: `title` their name; `subtitle` their labels, joined by commas, or `null`.
  "How to reach them": a `lines` block, each address `{"label": "Email" | "Phone",
  "value", "state": "Confirmed" | "Not confirmed"}`. "Notes": a `text` block for each
  current note, then a `lines` block of the notes Splash proposed that wait for a yes
  (`{"label": "New note", "value", "state": "Waiting for your yes"}`). "Memories that
  mention them": a `links` block (the same rule for names). "Related": a `links` block to
  each person linked to them, `line` saying how ("Mark is Dana's manager"). "Spaces"
  (below). Actions `file`, `unfile` and `spaces`.
- **A file**: `title` its name; `subtitle` `Added <day>`, then ` · <state>` when it is
  not ready, the state one of `Being read`, `Could not be read`, `Held for your review`,
  `Replaced by a newer version`. "Memories from it": a `links` block of the memories it
  is the source of or that point to it. No passage of the file is sent: its text comes by
  `GET .../items/{id}/text` (below). "Spaces" (below). Actions `file`, `unfile` and
  `spaces`.
- **A space**: `title` its name; `subtitle` `Archived` while it is, else `null`. "What
  it's for": a `text` block of what it is for, as the person wrote it (lines kept); none
  when it is empty. "In this space": one `links` block of what is filed in it, the people
  first, then the memories, then the files, each the most recently filed first, `line`
  as the thing's row has it; no block with nothing filed. Actions `edit`, `archive` and
  `delete`, and `add` (`edit`, `restore` and `delete` while it is archived).

"Spaces", last on a memory, a person or a file opened: a `links` block of the spaces it
is filed in, in the `spaces` tab's order, `line` as the space's row has it; no block when
it is in none. A link whose thing is gone is not shown (and is taken away when it is
met).

What the model reads of an item opened is unchanged by `count` and by the page's
subtitles: a memory's `Saved <day>` and a file's state always, an empty space's
`Nothing is filed here yet.`, and no "Spaces" for a thing in none. Two changes in what
it reads of a memory opened, since these pages: the heading of where it came from is
"Came from" (it was "Where it came from"), and "Linked" no longer repeats the file it
came from, so a memory whose only link was its source file has no "Linked" section.

### `GET /v0/apps/knowledge/items/{id}/text?limit=`

The text Splash read from a file, for the page alone (the model never reads it here):

```json
{"text": "Lease summary\n\nThis is the lease for the flat on Alder Street.", "cut": true}
```

The file's bytes are read again by the reader that read the file (Docling), whole and in
reading order, its paragraphs apart by an empty line: its stored passages are not used,
since each begins with the headings above it and they are kept in no order. Plain text,
shown as plain text. The file is read once per version: the text is kept in the app's
database at the first request. Each file keeps one row for its current version, up
to the first 200,001 characters so the page can tell when there is more. Later
requests read the row (a second request while the first reads waits for that row). A new
version of the file is read again; the kept text goes with the file when it is deleted
or erased. `limit` (optional, a whole number from 1, at most 7 digits): the first
`limit` characters, cut back to the end of a word, with `cut` true when there is more;
without it, the whole text. Whole or not, at most 200,000 characters are sent, cut back
to the end of a word with `cut` true (the page ends such a text with "Cut here. The
original has the rest."). A file with no words in it (an image-only file) answers
`{"text": "", "cut": false}`, not an error (the page says "No text in this file.").

| Case | Answer |
|---|---|
| no such file (a memory, a person, a space) | `404` `{"error": "not_found"}` |
| the file's bytes are gone | `404` `{"error": "not_found"}` |
| `limit` not a whole number from 1, or more than 7 digits | `422` `{"error": "limit"}` |
| the file is being read | `409` `{"error": "being_read"}` |
| its reading failed, or it can not be read again now | `409` `{"error": "not_read"}` |

### `GET /v0/apps/knowledge/items/{id}/original`

The file's bytes as they were added, to be saved: `application/octet-stream`,
`X-Content-Type-Options: nosniff`, and `Content-Disposition: attachment` with the file's
name (`filename*` in UTF-8, and a plain `filename` of letters, figures, `.`, `-` and `_`
for an older reader; no folder, quote or line break of the name reaches the header). The
page links it with `download` ("Download original"). `404` `{"error": "not_found"}` as for
the text.

### `POST /v0/apps/{app}/items/{id}/act`

A change made by hand. `thread_id` (optional) names the chat on the screen, where the
quiet line is written. `text` (optional) is the person's new words, for an action that
takes them (Knowledge's `correct`; Mail's `send_answer` takes the id of the question it
answers); `fields` (optional) an object of strings, the item's new field values, for an
edit (Mail's `edit` of a draft, Reminders' and Calendar's `edit`), for Mail's `send`
(the draft as the page showed it) or its `send_answer` (the answer); `items` (optional) a
list of at most 50 ids of other items the change acts with (Knowledge's `add` and
`spaces`); other actions leave them unread. A change that waits on the person's answer to a question its source asks
answers `{"asks": {...}}` instead (Mail's `send`, below), and a change made may carry a
`note`, a line for the person about how it went.

`POST /v0/apps/reminders/items/reminder-42/act` with `{"action": "done", "thread_id": "c8a1f0e2"}`:

```json
{
  "changed": [{"kind": "reminder", "id": "reminder-42"}],
  "line": "You marked \"Call the bank\" done."
}
```

`{"action": "undone"}` is the same with `"You marked \"Call the bank\" not done."`. `line`
is the quiet line as written into the chat, or `null` when none was (no `thread_id`, an
unknown chat, a chat being deleted, or a chat with no turn yet); the page draws it at
once. Marking an item as it already is answers the same `200` and still writes the line.

| Case | Answer |
|---|---|
| no such app or item | `404` `{"error": "not_found"}` |
| `action` not one of this app's `actions` | `422` `{"error": "action"}` |
| `thread_id` present and not a string | `422` `{"error": "thread_id"}` |
| `text` present and not a string | `422` `{"error": "text"}` |
| `fields` present and not an object of strings | `422` `{"error": "fields"}` |
| `items` present and not a list of at most 50 strings | `422` `{"error": "items"}` |
| a question waits on this item or on one of `items` (its ref is in a waiting decision's `refs`) | `409` `{"error": "waiting"}` |
| a turn runs in the chat `thread_id` names | `409` `{"error": "busy"}` |
| Splash is away making a video | `409` `{"error": "away"}` |

The page says each of the three refusals in a plain sentence where the island says what
failed: "Splash is asking about this one. Answer its question first.", "Splash is busy.
Try again in a moment.", "Splash is away making a video. Try again once it's done."

The quiet line is recorded under the chat's latest turn and reads back as that turn's last
part: `{"type": "hand", "line": "You marked \"Call the bank\" done.", "refs":
[{"kind": "reminder", "id": "reminder-42"}]}`. The page draws it as one muted line, no bubble.

Knowledge corrects and erases a memory, changes a space, files a memory, a person or a
file into a space, adds several things to a space at once, and sets the spaces a thing is
in (an action of another kind of item is a `422` `{"error": "action"}`: `correct` of a
person, `archive` of a memory, `file` or `spaces` of a space, `add` of a memory). The
call does not ask: the page asks the person first.

- `{"action": "erase"}` erases the memory: `{"changed": [{"kind": "memory", "id":
  "memory-12"}], "line": "You erased a memory."}`. Its words are overwritten in the
  database file (and its write-ahead log). When it came from a chat the person still
  has, that chat's write-up (the document Splash wrote from it, with its passages and
  the memory that points at it) is erased with it, and the chat keeps a mark with no
  words: a later saving of that chat does not learn the memory again and writes no
  write-up. Another chat that says it may teach it again. The chat itself stays; the
  mark goes when the chat is deleted. When that chat was already deleted, its write-up
  (which outlives it) is erased all the same, and no mark is kept. The page's confirm
  says: "Splash will stop using it and will not learn it again from that chat. The chat
  itself stays."
- `{"action": "correct", "text": "The user lives in York"}` puts the words, trimmed, in
  the memory's place (the same ref; its `date` becomes now, so it moves to the top of the
  list), the old words overwritten in the database file: `"line": "You corrected a
  memory."`. The new words are read into the memory's search index by one call to the
  model server's embedding model, which has a slot of its own: a turn running elsewhere
  does not wait on it. When the memory came from a chat the person still has, that chat
  will not teach the old words again: it keeps a mark with no words, as an erase leaves,
  and its write-up goes. When that chat was already deleted, its write-up goes all the
  same, and no mark is kept.

No line names the memory's text. Besides the refusals above:

| Case | Answer |
|---|---|
| `correct` with no `text`, `text` empty after trimming, or over 2,000 characters | `422` `{"error": "text"}` |
| `correct` with the memory's own words | `422` `{"error": "unchanged"}` |
| the memory changed since the call read it (Splash rewrote it meanwhile) | `409` `{"error": "changed"}` |
| `correct` with words another memory already says | `409` `{"error": "exists"}` |
| `correct` while the model server is not reached | `502` `{"error": "unreachable"}` |

A space, by its ref (`space-4`). The line names the space by its name, as the person
wrote it:

- `{"action": "edit", "fields": {"name": "Fitness", "description": "Running and the
  gym"}}` puts either or both, checked as a space made checks them, in its place:
  `"line": "You renamed Health to Fitness."` when the name changed, else `"You changed
  what Health is about."`.
- `{"action": "archive"}`: `"line": "You archived Health."`. An archived space keeps
  what is filed in it, is listed after the active ones, and takes no new filing; a thing
  is still taken out of it. `{"action": "restore"}` brings it back: `"line": "You
  brought Health back."`.
- `{"action": "delete"}` deletes the space and its links; what was filed in it stays in
  Knowledge: `"line": "You deleted the space Health."`. Its name and what it was for are
  overwritten in the database file (and its write-ahead log), as a memory's erase
  overwrites. The page asks first: "Delete Health? Its 5 things stay in
  Knowledge."

A memory, a person or a file, by its ref, with the space's id as `text`
(`{"action": "file", "text": "space-4"}`): filed into it by the person, or taken out
(`unfile`). `changed` is the thing's ref, then the space's: `{"changed": [{"kind":
"memory", "id": "memory-12"}, {"kind": "space", "id": "space-4"}], "line": "You added a
memory to Health."}`. The lines: `You added a memory to Health.`, `You added Dr. Okoye
to Health.`, `You added 10K plan.pdf to Health.`, and `You took a memory out of
Health.` (`You took Dr. Okoye out of Health.`, and for a file the same); a person by
their name, a file by its name, a memory never by its text.

Several things into a space at once, by the space's ref, with the things' ids as `items`
(`{"action": "add", "items": ["memory-12", "person-3", "file-9f2c"]}`, from 1 to 50 of
them): each filed into it by the person, in one change; one in it already is passed
over. `changed` is the space's ref, then each thing filed: `"line": "You added 2 things
to Health."`. When one thing alone is filed, it is that thing's `file`: its ref, then the
space's, with its line (`"You added Dr. Okoye to Health."`), and the chat's note records
it as `file`. Nothing is filed when it is refused.

To set a memory, person or file's spaces, submit the full set the chooser opened
with in `before`, including archived spaces, and the new set in `items`. For example,
`{"action": "spaces", "before": ["space-4"], "items": ["space-4", "space-7"]}`
adds the item to space 7. The original set stays fixed across background refreshes.
The store compares it against the current set in the same transaction as the write,
ignoring order. If the sets differ, nothing changes and the page refreshes the item
for review. A new attempt starts with the latest set. An empty `items` removes all
memberships. An archived space it is in stays when named and is left when omitted. `changed` is the thing's ref, then each space filed into, then each taken
out of: `"line": "You changed which spaces Dr. Okoye is in."` (`"You changed which spaces
a memory is in."`). One filing alone is that `file`, one taking out alone that `unfile`,
with its line and its note. Nothing changes when it is refused.

| Case | Answer |
|---|---|
| `edit` with no `fields`, or a field other than `name` and `description` | `422` `{"error": "fields"}` |
| `edit` with a name or what it is for that a space made can not take (see `POST /v0/apps/knowledge/spaces`) | `422` `{"error": "text"}` |
| `edit` with both as they are | `422` `{"error": "unchanged"}` |
| `edit` with a name another space has, in any case | `409` `{"error": "exists"}` |
| `archive` of an archived space, `restore` of an active one, or the space changed since the call read it | `409` `{"error": "changed"}` |
| `file` or `unfile` whose `text` is not a space's id (`space-<n>`) | `422` `{"error": "text"}` |
| `file` into a space that is gone or archived, or that holds the thing already; `unfile` from one that is gone or does not hold it | `409` `{"error": "changed"}` |
| `add` with no `items`, none, or over 50 | `422` `{"error": "items"}` |
| `add` with an id that names no memory, person or file there | `404` `{"error": "not_found"}` |
| `add` to an archived space | `409` `{"error": "changed"}` |
| `add` of things all in the space already | `409` `{"error": "unchanged"}` |
| `spaces` with no `items`, over 50, or an id that is not a space's (`space-<n>`) | `422` `{"error": "items"}` |
| `spaces` with no `before`, over 50 original ids, or an invalid original space id | `422` `{"error": "before"}` |
| `spaces` with a stale `before` set, or naming a space that is gone, or archived and not holding the thing | `409` `{"error": "changed"}` |
| `spaces` naming the spaces the thing is in already | `409` `{"error": "unchanged"}` |

The page says `exists` under the form ("There's already a space with that name."),
`text` there too ("A space needs a name." / "That's too long."), `changed` where the
island says what failed ("This space just changed. Look at it again."), and closes a
form refused `unchanged`, saying nothing.

Mail changes a draft only (an action on an email is a `422` `{"error": "action"}`), with
the same checks Splash's own `update_draft` makes. The call does not ask: the page asks
the person before a delete.

For edits, the page includes the three original values in `fields` as
`before_to`, `before_subject` and `before_body`, captured when editing begins.
For deletion the page sends `to`, `subject` and `body` as shown at confirmation.
The examples below omit the originals for older API clients. If supplied,
they must be complete and match the saved draft.

- `{"action": "edit", "fields": {"to": "mara.quinn@example.com", "subject": "Re:
  Saturday hike", "body": "8 works. I'll bring the map."}}` puts the three fields, all of
  them, in the draft's place (the same ref; it moves to the top of the Drafts tab):
  `"line": "You edited the draft to mara.quinn@example.com."`. `to` holds an email
  address (`Mara Quinn <mara.quinn@example.com>` too) and is kept as given; the subject
  and text are kept with their end spaces cut. As in Gmail, a reply keeps its
  conversation when its recipients change, and becomes a new email when its subject
  changes to one that is not the conversation's (compared without "Re:", "Fwd:" and
  "Fw:", spaces and case): its `reply` is then `null`. The form says so under the Subject
  field before Save: "A new subject sends this as a new email." Splash's own
  `update_draft` follows the same rule for a changed subject.
- `{"action": "delete"}` deletes the draft: `"line": "You deleted the draft to
  mara.quinn@example.com."`.
- `{"action": "send", "fields": {"to": ..., "subject": ..., "body": ...}}` sends the
  draft through the person's Gmail, its `fields` the draft's own three as the page showed
  it (so what is sent is what the person saw): to the addresses in `to` (a display name is
  left out), its subject and its plain text. A reply (an open draft's `reply` is not
  null) is sent inside the conversation it answers, which the draft keeps by its Gmail
  conversation id: code links it when Splash writes the draft, to the email it answers
  among those in front of the chat (open on the screen, opened, or on the list) whose
  sender it is to. The page's question before a send shows "Send to …" with the subject
  after it, muted, and is said as "Send this reply to …?" for a reply, else "Send this
  email to …?". Sent, the draft is deleted (the same ref in `changed`): `"line": "You
  sent the email to mara.quinn@example.com."`. The call is made once: never tried
  again by itself. Refused, nothing is sent and the draft is kept. The page asks first,
  in the draft's foot, unless the draft's `confirms` is true.
- When Gmail asks its own confirmation of the send (`confirms`), the call waits on the
  person's answer: it answers `200` `{"asks": {"id": "Xq3…", "text": "Send this email to
  mara.quinn@example.com?", "choices": null}}` and nothing is written into the chat. `text` is Gmail's
  question as one line, at most 300 characters, text from outside for the person alone:
  the page shows it in the draft's foot as "Gmail asks: <text>", under "Send to <to>"
  and the subject, with Cancel and Send. It is not written into the chat, and the model
  never reads it. Google asks a send as an approval, one choice among a few options (seen
  on a real mailbox, 14 December 2026): `choices` is then the options in Gmail's order,
  each `{"label": "<Gmail's own words, at most 80 characters>"}` (two to six of them;
  `null` for a plain yes or no), and the page shows one button per option, all of one
  weight, with Cancel, and no Send of its own: Splash does not know which option sends. The draft is held meanwhile: another `send`, an `edit` or a `delete` is
  `409` `{"error": "sending"}`.
- `{"action": "send_answer", "text": "<the question's id>", "fields": {"answer": "send"}}`
  (or `"cancel"`) answers it; a choice is answered with the position of the option
  picked, in figures (`{"answer": "0"}` for the first), or `"cancel"`. Gmail is answered
  with that option, and what it then does is its own (an option that does not allow the
  send ends as `not_sent`, with Gmail's words). Send goes on with the send, and its answer is the send's
  (the line is the send's, `changed`, or a refusal of the table below); Cancel is `409`
  `{"error": "declined"}`, nothing sent, and the page closes the question saying nothing.
  A Send answered after the draft changed or went is a Cancel to Gmail, and answers
  `changed`. The question is declined, nothing sent, when it is not answered within 120
  seconds (the page sends Cancel then, and as the person leaves the draft, closes the
  island or the page goes away). Only a question Gmail asks during the person's own send
  is ever put to them; one Splash can't answer here (not a plain yes or no, nor one choice
  among two to six options; or a second question in the same send) is declined.
- A draft sent when Gmail was marked to ask and did not answers its `200` with a `note`
  for the person, shown once in the island's line: "Sent. Gmail didn't ask to confirm
  this time, so Splash will ask you itself before the next send." From then on, until
  the backend restarts, the draft's `confirms` is false and the page asks first.

No line names a draft's subject or text. A question Splash asks about a draft (to change
or delete it) waits on its ref, so the draft is not changed by hand meanwhile (`waiting`).
Besides the refusals above:

| Case | Answer |
|---|---|
| `edit` or `delete` with incomplete originals, or `edit` missing `to`, `subject` or `body` | `422` `{"error": "fields"}` |
| `edit` with a `to` that holds no email address | `422` `{"error": "to"}` |
| `edit` with a `subject` empty after trimming | `422` `{"error": "subject"}` |
| `edit` with a `body` empty after trimming | `422` `{"error": "body"}` |
| `edit` with the draft's own fields | `422` `{"error": "unchanged"}` |
| the saved draft differs from the supplied originals or changed during the request | `409` `{"error": "changed"}` |
| `send` with no `fields`, or not exactly the three strings | `422` `{"error": "fields"}` |
| `send` with `fields` that are not the draft as it is stored | `409` `{"error": "changed"}` |
| `send` of a draft whose `to` holds no email address | `422` `{"error": "to"}` |
| `send` of a draft with no text | `422` `{"error": "body"}` |
| `send` of a draft that is being sent already | `409` `{"error": "sending"}` |
| `send` of a draft sent or changed since the call read it | `409` `{"error": "changed"}` (`404` when it is gone) |
| `send` with neither the person's Gmail nor the demo mailbox, Gmail not connected, or its sign-in not readable | `409` `{"error": "not_connected"}` |
| `send` or `send_answer` when the Gmail sign-in changed before handoff or confirmation | `409` `{"error": "mailbox_changed"}` |
| `send` while Gmail's sign-in does not permit sending | `409` `{"error": "sign_in"}` |
| `send` of a reply whose conversation Gmail no longer holds | `409` `{"error": "reply"}`, with `"detail"` when Gmail said why |
| `send` of a reply whose conversation could not be looked up | `502` `{"error": "unreachable"}`, with `"detail"` when Gmail said why |
| `send` that Gmail refused or failed | `409` `{"error": "not_sent"}`, with `"detail"` when Gmail said why |
| `send` whose outcome is not known (Gmail did not answer in time, its answer was lost, gave no reason, could not be read, or lacked a message ID) | `409` `{"error": "unconfirmed"}` |
| `edit` or `delete` while Gmail's question about the draft's send waits | `409` `{"error": "sending"}` |
| `send_answer` with `fields` other than `{"answer": "send"}` or `{"answer": "cancel"}` (for a choice: other than the position of one of its options, or `"cancel"`) | `422` `{"error": "answer"}` |
| `acknowledge_send` with an outdated attempt ID | `409` `{"error":"changed"}` |
| A change while a previous send needs review, including a stale `send_answer` for it | `409` `{"error":"unconfirmed"}` |
| `send_answer` with no question waiting and no uncertain send, or another question's id | `409` `{"error": "unanswered"}` |
| `send_answer` of Cancel | `409` `{"error": "declined"}` |
| `send` (or its `send_answer`) whose question was not answered in time | `409` `{"error": "unanswered"}` |
| `send` (or its `send_answer`) refused by Gmail for being asked too often (HTTP 429): nothing was sent | `409` `{"error": "limited"}` |
| `send` (or its `send_answer`) where Gmail asked something Splash can't answer here, or asked again | `409` `{"error": "unanswerable"}` |

The page says a refusal under the draft's form, the field it is about taking the focus:
"That isn't an email address.", "A draft needs a subject.", "A draft needs some text.";
`changed` closes the form with "This draft just changed. Look at it again.", and a draft
gone (`404`) with "This draft is no longer there.". A refusal of a send closes its
question and says, under the draft's actions: "This draft has no email address. Edit it
first." (`to`), "This draft has no text. Edit it first." (`body`), "This email is already
being sent." (`sending`), "Gmail isn't connected, so nothing was sent." (`not_connected`),
"Gmail's sign-in doesn't allow sending, so nothing was sent." (`sign_in`),
"The email this answers is no longer in Gmail, so nothing was sent." (`reply`), "Couldn't
reach Gmail. Nothing was sent." (`unreachable`), "Gmail didn't send it. The draft is
kept." (`not_sent`), "Not sent: the confirmation wasn't answered." (`unanswered`),
"Gmail asked for something Splash can't answer here. Nothing was sent."
(`unanswerable`), nothing for `declined`, and, for `unconfirmed` and anything else (the
backend not reached too), "Couldn't confirm it was sent. Check Gmail before sending
again."

`detail` is what Gmail itself said of the refusal (`"Invalid To header"`): its words as
one line, spaces squeezed, control characters taken out, at most 300 characters. It is
there only when Gmail gave words of its own; a send whose outcome is not known
(`unconfirmed`) never has it, since those words are Splash's. It is text from outside, for
the person alone: the page shows it under the refusal's line as a second, quieter line,
"Gmail said: <detail>", as plain text (no links), wrapping. It is not written into the
chat, and the model never reads it; the backend logs it with the draft's id.

Reminders, besides a tick, edits a reminder or deletes it, with the same checks Splash's
own `update_reminder` makes. The call does not ask: the page asks the person before a
delete.

- `{"action": "edit", "fields": {"text": "Call the bank about the card", "date":
  "2024-05-16", "time": "17:00", "note": "Ask for the new card's PIN."}}` puts the three
  fields, all of them, and `note` when it is given, in the reminder's place (the same
  ref; it moves to its place by day and time, on its tab or onto another): `"line": "You
  changed the reminder \"Call the bank about the card\"."`. The text is kept with its end
  spaces cut; `date` is a day, `YYYY-MM-DD`; `time` a time of day as Splash reads one
  (`17:00`, `5 PM`), or `""` for none; `note` is kept with its end spaces cut, `""`
  removes it, and left out it stays as it is. Whether it is done is left as it is.
- `{"action": "delete"}` deletes the reminder: `"line": "You deleted the reminder \"Call
  the bank\"."`.

A line names the reminder by its text, as a tick's does: as it is after an edit, as it was
for a delete. A question Splash asks about a reminder waits on its ref, so it is not changed
by hand meanwhile (`waiting`). Besides the refusals above:

| Case | Answer |
|---|---|
| `edit` with `fields` that are not exactly `text`, `date` and `time` (and `note`, optional) | `422` `{"error": "fields"}` |
| `edit` with a `text` empty after trimming | `422` `{"error": "text"}` |
| `edit` with a `date` that is not a day `YYYY-MM-DD` | `422` `{"error": "date"}` |
| `edit` with a `time` that is not a time of day (and not `""`) | `422` `{"error": "time"}` |
| `edit` with the reminder's own text, day and time | `422` `{"error": "unchanged"}` |
| the reminder changed since the call read it (Splash changed it meanwhile) | `409` `{"error": "changed"}` |

The page says a refusal under the row's form, the field it is about taking the focus:
"A reminder needs some text.", "That isn't a date.", "That isn't a time."; `unchanged`
closes the form, saying nothing; `changed` closes it with "This reminder just changed.
Look at it again." where the island says what failed, and a reminder gone (`404`) with
"This reminder is no longer there.".

Calendar takes the same four actions for a reminder, by its id
(`POST /v0/apps/calendar/items/reminder-42/act`), with the same checks, lines and refusals.
An event is not ticked: `done` and `undone` of one are a `422` `{"error": "action"}`.

Calendar edits an event or deletes it, an invitation too, with the same checks Splash's
own `update_event` makes. The call does not ask: the page asks the person before a delete
("Delete this event?"; for an invitation "Delete this invitation from
dana@northwind.example?").

- `{"action": "edit", "fields": {"title": "Dentist, cleaning", "date": "2024-05-16",
  "start": "14:00", "end": "15:00"}}` puts the four fields, all of them, in the event's
  place (the same ref; it moves to its place by its time, on its tab or onto another):
  `"line": "You changed the event \"Dentist, cleaning\"."`. The title is kept with its end
  spaces cut; `date` is the day it starts, `YYYY-MM-DD`; `start` and `end` are times of
  day as Splash reads one (`14:00`, `2 PM`), the end after the start. An event that ends
  on a later day than it starts keeps that many days between them. Who invited, and
  whether the event is text others wrote, are left as they are: a title typed by hand is
  the person's own.
- `{"action": "delete"}` deletes the event: `"line": "You deleted the event \"Dentist\"."`.

A line names the person's own event by its title, as it is after an edit, as it was for
a delete. An event whose text others wrote is never named by its title: an invitation is
`"You changed an invitation."` / `"You deleted an invitation."`, and an event whose
title Splash may have taken from someone else's text `"You changed an event."` / `"You
deleted an event."`. A question Splash asks about an event waits on its ref, so it is
not changed by hand meanwhile (`waiting`). Besides the refusals above:

| Case | Answer |
|---|---|
| `edit` with `fields` that are not exactly `title`, `date`, `start` and `end` | `422` `{"error": "fields"}` |
| `edit` with a `title` empty after trimming | `422` `{"error": "title"}` |
| `edit` with a `date` that is not a day `YYYY-MM-DD` | `422` `{"error": "date"}` |
| `edit` with a `start` that is not a time of day | `422` `{"error": "start"}` |
| `edit` with an `end` that is not a time of day, or not after the start | `422` `{"error": "end"}` |
| `edit` with the event's own title, day and times | `422` `{"error": "unchanged"}` |
| the event changed since the call read it (Splash changed it meanwhile) | `409` `{"error": "changed"}` |

The page says a refusal under the row's form, the field it is about taking the focus:
"An event needs a title.", "That isn't a date.", "That isn't a time.", "The end needs to
be a time after the start."; `unchanged` closes the form, saying nothing; `changed`
closes it with "This event just changed. Look at it again." where the island says what
failed, and an event gone (`404`) with "This event is no longer there.".

### `POST /v0/apps/knowledge/files`

A file added to Knowledge by hand, from its "Add a file". The body is a multipart form
(`multipart/form-data`) of one file, its part named `file`, and an optional `thread_id`
field naming the chat on the screen, where the quiet line is written, as `act` writes
one. The file is handed to the reading of files and the call answers at once:

```json
{"changed": [{"kind": "file", "id": "file-3f9c0a7d2e8b4c61"}], "line": "You added a file."}
```

`line` is `null` as for `act` (no `thread_id`, an unknown chat, a chat being deleted, or a
chat with no turn yet). The line names no file. The file's row is then at the top of
Knowledge's `all` and `files` tabs (it was added just now), its `line` `Waiting to be read, stage 1 of 4`
and its `progress` `{"done": 0, "of": 0}`, and it goes through the four stages as it is
read; read, its row's line is `Added <day>`, and its item opened says `Ready` or `Could not
be read` (or `Held for your review` when it looks like a file already there).

The file's name is the name its part carries, without any folder (what follows the last
`/` or `\`), kept as words: it is never a path. The kinds Knowledge takes, by the end of
the name, in any case: `.pdf`, `.md`, `.txt` (the page's picker offers these alone). At
most 20 MB (20 × 1024 × 1024 bytes).

| Case | Answer |
|---|---|
| the body is not a form of one `file` part, with at most a `thread_id` of words | `422` `{"error": "file"}` |
| the name holds a control character | `422` `{"error": "name"}` |
| a name that does not end in `.pdf`, `.md` or `.txt` | `415` `{"error": "type"}` |
| over 20 MB | `413` `{"error": "too_big"}` |
| no bytes | `422` `{"error": "empty"}` |
| the same bytes, by any name, are a file already read or being read | `409` `{"error": "exists"}` |
| a turn runs in the chat `thread_id` names, or it is being saved | `409` `{"error": "busy"}` |
| Splash is away making a video | `409` `{"error": "away"}` |

The same bytes as a file whose reading failed are read again (`201`), under the name that
file has. The page says each refusal in the island's line: "Splash can't read that kind
of file.", "That file is too big.", "That file is empty.", "That file is already here.",
the two sentences of `act` for `busy` and `away`, and "Couldn't add that file." for
anything else. As a file of the list the page shows ends being read (its `progress` gone),
the page reads its item and says, politely and once, "<name> is ready." or "<name> could
not be read." (nothing for another state).

### `POST /v0/apps/knowledge/spaces`

A space made by hand, from the Spaces tab's "New space" or the New space screen ("New
space…" on a thing's Spaces screen, which ticks it there; the thing is filed only by that
screen's Save). The body: `name`, what it is for (`description`, optional; none is
`""`), and the optional `thread_id` naming the chat on
the screen, where the quiet line is written, as `act` writes one:

```json
{"changed": [{"kind": "space", "id": "space-4"}], "line": "You made the space Health."}
```

`line` is `null` as for `act`. The space is at the top of the `spaces` tab, with nothing
filed. Its name is kept trimmed, 1 to 60 characters on one line (no control character);
no two spaces have one name, in any case ("health" is "Health"). What it is for is kept
trimmed, at most 500 characters, its lines kept (no other control character). Both are
the person's own words: the assistant reads them as the person's.

| Case | Answer |
|---|---|
| `thread_id` present and not a string | `422` `{"error": "thread_id"}` |
| a name that is not words, empty after trimming, over 60 characters or of two lines; what it is for not words, over 500 characters, or holding a control character | `422` `{"error": "text"}` |
| a name another space has, in any case | `409` `{"error": "exists"}` |
| a turn runs in the chat `thread_id` names, or it is being saved | `409` `{"error": "busy"}` |
| Splash is away making a video | `409` `{"error": "away"}` |

### `GET /v0/waiting`

The questions waiting across all chats, oldest first. A question about nothing that
exists yet (an add, a video) has `"refs": []`. The page locks the rows of those refs
wherever they show, with a line that says a question is waiting and a way to its chat. It
reads this as it opens, on focus, after each turn and when a change is refused as
`waiting`.

```json
{
  "waiting": [
    {"thread_id": "c8a1f0e2", "request_id": "call_3", "title": "Delete this reminder?",
     "thread_title": "Bank errands", "refs": [{"kind": "reminder", "id": "reminder-42"}]}
  ]
}
```

`title` is the question's; `thread_title` the chat's.

### What is on the screen: `screen`

The first message from a Today detail in the app or product demo can carry
`{"app":"today","view":"<morning.view_id>","kind":"item","indices":[2]}` in `screen`.
The view is a server-issued fingerprint of the dated, ordered data. Positions are
zero-based in the original arrays. An `item`, `idea` or `finding` selects one
position in `items`, `ideas` or `findings`. A `transfer` or `overlap` selects two
items in order. An `opening` uses an empty list and the server recomputes the gaps.
No title, note or question is accepted inside this reference. An invalid structure
returns 422. A changed view asks the user to reopen the detail. The selected
data is untrusted context for one turn. An app in front takes precedence.

With a message (`POST /v0/threads/{id}/messages`), while an app is open:

```json
{
  "text": "open the second one",
  "client_id": "m-7f3c",
  "attachments": [],
  "screen": {
    "app": "mail",
    "what": {"tab": "unread"},
    "rows": [
      {"ref": {"kind": "mail", "id": "18c2f4a9b7e01d55"}, "pos": 1},
      {"ref": {"kind": "mail", "id": "18c2e0b13c4f9a20"}, "pos": 2}
    ],
    "open": null
  }
}
```

- `what` is exactly one of `{"tab": "<id>"}`, `{"q": "<the person's words>"}`, or, for a
  list that came from a `show` and is neither, `{"shown": "<that show's id>"}`. An app with
  no tabs and no search (Clock) sends `{"tab": null}`. The page draws the Clock's time
  only, none of its list, so no row of it is in sight:
  `{"app": "clock", "what": {"tab": null}, "rows": [], "open": null}`.
- `rows`: the rows in sight, 0 to 20, in order, each `{ref, pos}`. None while an email is
  open (the list is not on the screen) or while a new list is on its way. `open`: the
  item open, by its ref, or `null`.
- The page always sends the key: `"screen": null` when no app is open (a number then names
  a row of the newest list still in view of the model, else Splash asks which list is
  meant); a message with no `screen` key at all comes from a surface with no
  screen (Terminal, a test harness). A message sent again with the same `client_id` sends the
  same `screen`; a message that waits in line (see "Making a video") sends the screen as it
  was when it was typed.
- A ref the backend can not find is dropped, and the model is told that item is gone.
- While Knowledge is open, the page sends its screen as for any app (`"what": {"tab":
  "all"}`, another of its tabs, or `{"q": ...}`, a search of the Spaces tab too, its rows'
  refs of any of its kinds, a space's too). It is checked the same,
  then read as `"screen": null`: the assistant is told nothing of Knowledge, and nothing
  is kept.
- `422` `{"error": "screen"}` (nothing is started) when `screen` is not that shape: an
  unknown `app`; more than 20 rows; a `kind` that is not one of that app's; a `pos` that is not a
  whole number from 1, or twice; `what` with no key, two keys, an unknown tab, `q` to an
  app with no search, or an unknown `shown` id; `open` to an app with no open item.

### `show` and `changed`

A **Show**, in a `show` event: a mail list the assistant made ("any mail from Northwind?"):

```json
{
  "id": "s_9d41",
  "app": "mail",
  "what": {"tab": null, "q": null, "label": "emails from Northwind Books"},
  "rows": [
    {"ref": {"kind": "mail", "id": "18c2e0b13c4f9a20"}, "pos": 1, "sender": "Northwind Books",
     "subject": "Your order has shipped", "when": "Yesterday", "count": 1, "unread": true,
     "starred": true, "draft": false},
    {"ref": {"kind": "mail", "id": "18b977c02d1e4f63"}, "pos": 2, "sender": "Northwind Books",
     "subject": "Order confirmation", "when": "Dec 2", "count": 1, "unread": false,
     "starred": false, "draft": false}
  ],
  "next": null,
  "open": null
}
```

An email opened ("open the second one") carries the list it was opened from and, in
`open`, the item in full (as `GET .../items/{id}` gives it). `id` is sent back in a later
`screen` as `{"shown": id}`. `next` is a cursor for `GET .../items` with `what`'s `tab` or
`q`; `null` for a list that is neither. An item opened with no list before it has
`"rows": []` and `"what": null`. A list that holds nothing ("what's on Sunday?" on a day
with nothing on) is still a Show, with `"rows": []` and `"open": null`: the island opens on
it and says in the app's own words that it is empty.

Asked to move the island ("go back", "close it", "go to unread"), the assistant does what
the person's own presses do, and says so with a `show` too:

- Back from the open email: a Show of the list it is on, `"open": null`. Its rows are the
  rows the message's `screen` sent, else the tab's first batch, else the rows of that list
  the chat was last shown, else `[]`. The page goes back to the list as it holds it (its rows, the row
  that was open brought into sight) and takes the show's rows only when they differ from
  the rows it holds at those positions.
- A tab: a Show of that tab's list, its first batch, as a list the assistant made. A tab is
  named as a person names it ("unread", "the unread tab", "unread emails").
- An app opened by its name ("open the clock", "open mail"), whatever is open: a Show of
  its first tab's first batch; Clock's is its one list, `"what": {"tab": null, "q": null,
  "label": "still to come today"}`.
- Closed: the island closes. No `id`, `what`, `rows` or `next`, and no part of its turn
  (nothing to open again); the next message from the page carries `"screen": null`:

```json
{"app": null, "open": null}
```

- **The page draws a `show` in the island only when it arrives live for the chat on the
  screen**: on a stream the page opened itself (a message, an answer), or joined again
  after that stream broke, while that chat is the one shown. A `show` on a turn joined
  from its start (`events?after=0`, after a reload), or for a chat not on the screen, is
  not drawn: it is opened again from Open on its turn's line.
- Every `show` but the island closed is also a part of its turn, `{"type": "shown", "show", "count"}`, where its
  result is; read back, its rows are resolved at read time (an item gone since is left out;
  `count` keeps how many were shown) and its `open` is the ref only (the page reads the
  item when Open is pressed):

```json
{
  "type": "shown",
  "show": {"id": "s_9d41", "app": "mail",
           "what": {"tab": null, "q": null, "label": "emails from Northwind Books"},
           "rows": [{"ref": {"kind": "mail", "id": "18c2e0b13c4f9a20"}, "pos": 1, "sender": "Northwind Books",
                     "subject": "Your order has shipped", "when": "Yesterday", "count": 1, "unread": false,
                     "starred": true, "draft": false}],
           "next": null, "open": null},
  "count": 2
}
```

- `changed`, after "Mark Call the bank done" and a yes:
  `{"refs": [{"kind": "reminder", "id": "reminder-42"}]}`. An item just added has its new ref. The
  page reads again every list of an app of those kinds, and those items.
- **What was saved opens by itself.** When a turn the person spoke (`voice_input`) made a
  change, with their yes or at once, the page opens the island where the first of the `refs`
  lives, on the first tab whose list holds it: an event in Calendar, a reminder in
  Reminders, a person or a memory in Knowledge, its row in sight and lit once; a draft in
  Mail, open.
  Only live, for the chat on the screen, as a `show`, and only when the island is closed,
  on that app already, or on an app that opened by itself the same way and is untouched: it
  never takes the place of one the person or a `show` opened. Nothing opens after a typed
  turn, for an item no tab lists (one just deleted, an event before today) or for any
  other kind. The focus stays where it is, and the next message's `screen`
  says what is open, as for any app. The app closes again when the microphone goes off,
  unless the person touched it or a `show` drew something there since.

### The lists the page keeps

The page reads each app's first tab as it opens, and every list it shows when it is
shown; each again every 5 minutes, when the window takes the focus, and when a `changed`
(or a change made by hand, a file added among them) names one of its kinds; a Knowledge
list every 2 seconds while a file in it is being read. Opening an app shows the rows it kept
at once, then reads them again. Mail's rows and open emails are forgotten when a Gmail
sign-out succeeds and whenever a Mail read answers `409` `not_connected`.

## Voice and Settings

| Call | Does | Returns |
|---|---|---|
| `GET /v0/features` | Voice and pictures: installed on this Mac, switched on, and where voice is (see "Switching voice and pictures"). | `{"voice": {"installed": bool, "on": bool, "state": "off" \| "loading" \| "ready" \| "away" \| "failed"}, "pictures": {"installed": bool, "on": bool}}` |
| `PUT /v0/features/voice`, `PUT /v0/features/pictures` | Switches the feature on or off. Body exactly `{"on": true \| false}`. Kept across restarts. | The features, as `GET` gives them. `409` `{"error": "busy"}` while a turn runs or a chat is being saved or deleted (nothing is saved); `422` `{"error": "not_installed"}` for `{"on": true}` when this Mac does not install it (`{"on": false}` is a `200` that changes nothing); `422` `{"error": "features"}` for any other body; `404` another feature |
| `GET /v0/voice` | What the backend can do by voice at the moment. | `{"listen": bool, "speak": bool, "streaming"?: true, "state", "sample_rate": int \| null, "voices": [{"name", "label"}], "styles": [name], "paces": [name]}` |
| `GET /v0/settings` | What the page applies itself, and the voice answers are read in. | `{"spoken_replies": "spoken" \| "always" \| "never", "review_voice"?: bool, "expressive"?: bool, "voice", "voice_style", "voice_pace": null \| "slow" \| "fast"}` |
| `PUT /v0/settings` | Changes some of them: a body with any subset of those keys. Kept across restarts. | The full settings, as `GET` gives them. `422` `{"error": "settings"}` for a key or a value it does not know, and nothing changes |
| `POST /v0/voice/listen/{stream_id}?mode=hold&seq=0` | Push mono 16 kHz signed little-endian PCM, up to 16,000 bytes. See streaming input below. | `{candidate, hearing, partial, certain, reopened, pending, final}` |
| `DELETE /v0/voice/listen/{stream_id}` | Cancel this capture and forget its audio. | `204` |
| `POST /v0/voice/preview` | Plays the saved voice. Use `?playful=true` for an expressive sample. No body. | A speech stream (below). `404` when this Mac has no speech-out engine; `409` `{"error": "voice_off"}` while voice is not switched on or its engines are not loaded (`state` is not `"ready"`) |
| `GET /v0/threads/{id}/speech?client_id={c}` | The answer of the turn that the spoken message `client_id` started, read aloud. | A speech stream. `404` when that turn is not known or was not spoken; `409` `{"error": "taken"}` when it has a reader already |
| `POST /v0/threads/{id}/speech/played?client_id={c}` | The page finished playing that answer, or stopped it: a picture or a video waiting for it may start (see "Making a picture"). No body. | `204`; `404` when that turn is not known or was not spoken |
| `POST /v0/voice/timings` | The page's stopwatch of a spoken turn, kept beside the database. | `204`; `422` for a field it does not know or a value of the wrong kind |
| `GET /v0/connections` | The outside services this copy's connections settings define, and where each stands (see "Connections"). | `{"connections": [{"name", "service", "state", "detail"?, "client_kept"?, "wait_seconds"?, "lacks"?, "allow"?, "note"?}]}` |
| `POST /v0/connections/{name}/signin` | Starts a sign-in in the browser: with no body, with the client kept for it, for one signed out or to widen one connected (it stays connected, and in use, until the new sign-in is granted); with the body `{"client_id", "client_secret"}` (both text, trimmed, not blank), while no sign-in is kept, with that client, kept first in place of any kept before (see "Connections"). | `202` and the connection (`"signing_in"`). `400` `{"error": "client"}` with no client kept and none given, or for any other body; `404` `{"error": "not_found"}` for a name this copy does not define; `422` `{"error": "no_sign_in"}` for one that needs none; `409` `{"error": "signing_in"}` while one runs, `{"error": "signed_in"}` for a client given while a sign-in is kept (nothing is written), `{"error": "keychain"}` when the Keychain can not be read or written, `{"error": "busy"}` while a turn runs or a chat is being saved or deleted |
| `POST /v0/connections/{name}/signin/again` | Sends the browser to the sign-in page of the sign-in under way again (the same page, the same wait). | `200` and the connection. `409` `{"error": "not_signing_in"}` when none waits on the browser; `404`, `422` as for a sign-in |
| `POST /v0/connections/{name}/signin/cancel` | Ends the sign-in under way at once; nothing the service gave is kept. | `200` and the connection as it was before the sign-in (`"signed_out"` when a client was given with it). `409` `{"error": "not_signing_in"}` when none is under way; `404`, `422` as for a sign-in |
| `POST /v0/connections/{name}/signout` | Signs out: revokes the sign-in at the service as far as it can, and forgets it; the client stays kept, so the connection is `"signed_out"` and signs in again from the page; for Gmail, the copy of the mailbox is erased. | `200` and the connection. `404`, `422` and `409` `{"error": "busy"}` as for a sign-in, and `409` `{"error": "signing_in"}` while one runs |

- **`listen`** and **`speak`** are true only while voice is switched on and its engines
  are loaded (`state` `"ready"`, as in `/v0/features`): the page shows the microphone and
  reads answers aloud only then. A spoken message's answer is read aloud only when
  `speak` is true as its turn starts.
- **`voices`, `styles`, `paces`** are what the speech engine offers, in its own order: a
  voice by `name` (shown as its `label`), a named style, and a pace. They, and
  `sample_rate`, are given whenever this Mac has a speech-out engine, switched on or
  not; all three are `[]` (and `sample_rate` `null`) when it has none.
- **The voice settings** are one of those: `voice` (default `"nina"`), `voice_style`
  (default `"warm"`) and `voice_pace` (default `null`, the voice's own pace). They can be
  chosen while voice is switched off. When this Mac has no speech-out engine, any
  `voice*` key in a `PUT` is a `422`. The switches are not settings: `voice_on` or
  `pictures_on` in a `PUT /v0/settings` is a `422`.
- When picture generation is available, `GET /v0/settings` also includes
  `picture_quality`. Set it to `normal` (default) or `quick` in a PUT.
  An explicit choice in the request takes precedence and the approval
  shows the resolved value. Generative edits follow the installed editor.
- A spoken answer is read in the voice saved when its turn started; a change during the
  turn applies from the next one.
- **One preview at a time**: a new preview ends the one before it (its stream ends with
  `end`). A preview does not touch a turn's speech.

### Connections

- **`state`**: `"connected"`, `"signed_out"` (a client kept, no sign-in), `"needs_setup"`
  (nothing kept: the first sign-in gives the client), `"signing_in"`, or `"problem"` with
  its sentence in `detail`. A service that needs no sign-in is `"connected"`, or
  `"problem"` while it can not be reached.
- **The client** (the OAuth client registered with the service, from Google Cloud
  Console → APIs & Services → Credentials) is given with the first sign-in, in
  `signin`'s body, and kept in the Keychain before the browser opens, as
  `connections login` keeps it. It stays kept however the sign-in ends: cancelled or
  unfinished, the connection is `"signed_out"` and signs in again with no body; failed,
  it is `"problem"` with **`client_kept`** `true`, and signs in again with that client
  or another. While no sign-in is kept (`"signed_out"`, or `client_kept`) another client
  can be given the same way, in place of the kept one. Neither value is ever said back:
  not in an answer, a refusal, the connections' state or the log.
- **`wait_seconds`**, while it signs in: how long the sign-in waits for the browser at
  most (300). When the wait ends the connection goes back to where it was, with `note`
  "The sign-in wasn't finished."
- **`lacks`** and **`allow`**, both or neither, on a connection whose sign-in grants less
  than this copy's settings ask for: what it can't do yet, in the person's words
  ("send email", "change labels", "read mail"; joined with "or"), and what a new sign-in
  asks for ("sending"; "more access" for several, or for a permission with no words). The
  page reads "Connected · can't send email yet" and offers **Allow sending**, which is
  `signin`. No scope's name reaches the page.
- **`note`**: one line about the last sign-in, when it ended unfinished or did not go
  through while an earlier sign-in stays kept ("The sign-in didn't go through, so the
  earlier one is kept."). Gone at the next sign-in or sign-out.
- **Taken up at once.** What a sign-in, a widening or a sign-out changes, the running app
  uses without a restart: it connects to the service again at the first moment no turn
  runs and no chat is held. A new Gmail sign-in, which may be another account's, erases
  the copy of the mailbox, which is read again under it.
- **A cancel** gives back the state from before at once; a browser that comes back after
  it is not taken.

### Switching voice and pictures

Each feature has three layers. **Installed**: this Mac's machine file has it (read at
the start). **On**: the person's switch, kept with the settings; an installed feature
starts off except on a fresh personal desktop with both voice engines installed.
There, voice is on in a new profile. Recording still requires a microphone gesture. **Loaded**, for voice: its speech engines are in
memory, about 3 GB, so they are loaded only while voice is on.

- **Voice on** answers at once with `state` `"loading"`; the engines load in the
  background, and `state` turns `"ready"` (or `"failed"`: switch off and on to try
  again). **Voice off** stops anything being read aloud (its speech stream ends with
  `end`) and unloads the engines.
- **`state`** of voice: `"off"` when it is not installed or not switched on; `"away"`
  when it is on but put away for a while (a video being made needs the memory: the
  engines are unloaded, and load again by themselves after); else `"loading"`,
  `"ready"` or `"failed"`. A switch made while voice is away is kept and applies when it
  comes back.
- **Pictures on** puts the picture tool on the menu the model reads; **pictures off**
  puts a stand-in in its place, which ends a turn that asks for a picture with "Pictures
  are off. You can turn them on in Settings, under Pictures." Pictures already asked
  for are still drawn and still shown.
- A switch waits for a quiet moment: `409` `{"error": "busy"}`
  while a turn runs or a chat is being saved or deleted. A switch to where it already is
  changes nothing.
- `POST /v0/voice/transcribe` is `409` `{"error": "voice_off"}` while `state` is not
  `"ready"`, and `503` `{"error": "unavailable"}` when this Mac has no speech-in engine.

### Streaming input

Check `listen` and `speak` separately. Each can remain available when the other fails. Use `/v0/voice/transcribe` for a WAV clip if `streaming` is absent. With streaming, generate a fresh 16–64 character URL-safe identifier and send ordered chunks numbered from zero using either `mode=hold` or `mode=handsfree`. Append `finish=true` on explicit release. Poll with empty numbered chunks while waiting for the final result. Send DELETE on stop, error or navigation. Abandoned sessions expire after 15 seconds of inactivity on the next cleanup sweep.

Hands-free, a pause ends what the person says. Send `patience` with each chunk. With `patience=open` (the message can be taken back) a pause of 448 ms ends it, or 1,248 ms when the words sound unfinished. With `patience=closed`, the default, a pause of 1,248 ms does. Use `closed` while a question waits (a "yes" may go on with "but make it ten"), a draft stands in the field or the person reads their words over before sending. In `mode=hold` only `finish=true` ends it.

When the person goes on after a pause, send `reopen=true` with one chunk while they are being heard. The sound of the turn that ended last is put in front of what is heard, and both are recognized as one: `partial` and `final.text` then begin with the words of the earlier part, and `reopened` says so, on the answer for `partial` and in `final` for its `text`. That sound is kept for 6 seconds in memory, until another turn ends or the stream is closed. When it is gone, or nothing is being heard any more, `reopen` changes nothing. Join the two texts with a space then.

`certain` is the words at the start of `partial` that the recognition before it had too, word for word as they are written; `""` until a turn was recognized twice, and while `reopened`. It is for `POST /v0/ahead`, never for a message.

Only `final` can become a chat message: `{text, reopened, ms, endpoint_ms, clear, error}`. A nonempty `error` prevents submission. Words the recognizer is unsure of are sent like any others. `clear` says whether the sound was clearly speech and every word was recognized with certainty. The recognizer writes many a cough, sneeze or laugh as "Yeah."; almost none of those is `clear`, and almost every word of a person's is. It matters for the answer to a question only. Private capture requires the same private token as its chat and expires with that session. Audio and tentative words stay in memory.

`review_voice` defaults to false and opens an editable transcript before sending when enabled. `expressive` defaults to true and enables optional vocal cues in supported voices. The CPU preset `pocket-alba` has a fixed voice style and pace.

Send `voice_input` on every message. Use `true` for speech, including a
reviewed transcript, and `false` for typing. The assistant is told
which it was, in a line in front of the message (typed when the field is
absent), and answers speech in a sentence or two. The independent `speak` flag requests audio for
either kind of message. Answering a pending approval continues the original
turn's input mode, even after a restart. Its optional `client_id` controls
playback. The thread keeps the input flag and the submitted text. Audio
stays out of the record.

### The speech stream

`text/event-stream`, an `audio` message per piece of sound as it is made, then `end`
(`data` `{}`). However the stream ends, the speech stops.

| `audio` field | |
|---|---|
| `seq` | From 1. |
| `sample_rate` | Of `pcm`. |
| `pcm` | The samples: base64 of little-endian int16, mono. |
| `text` | The item of speech this piece begins: a sentence, or the first part of the answer's opening sentence up to a comma, a semicolon, a colon or a dash. On its first piece; `""` on later ones. |
| `audio_ms` | The piece's length. |
| `synth_ms` | The time it took to make: an item's first piece from the item being taken up, a later one from the piece before it. |
| `since_start_ms` | From the turn's start (a preview: from the request) to the piece being ready. |
| `event_id` | Only on the first piece of the words a message of the turn's event stream started: that message's `id`. Those messages are the first `delta` with text of the turn and after each `naming` and `tool_call`. The backend's own lines (below) are no message's words and carry none. A turn's speech only. |

A spoken turn's words start on one beat with their sound: the page holds the turn's first
text, and its first after a step was named or began, until the piece with that message's
`event_id` starts playing. It waits at most 1.2 s for that piece, and not at all once the
speech stream has ended or could not be opened. A `naming`, a `tool_call`, a `change` or a
question gives out a text that is held: those words led there and are not the answer. Everything
else is drawn as it comes, a `show` too.

The voice also says what the backend knows before the assistant has written it, so it is
not silent while Splash works. These are the backend's own short lines, and are no part of
the turn's text:

- When the assistant names a tool, the words it wrote before that are spoken at once. If it
  wrote none, the backend says a line for that tool: "Let me check your calendar.", "Let me
  look that up.", "Okay." for a change. The first line of a turn comes at once. Once
  anything was said, a line waits until the voice has been silent for three seconds; it is
  dropped when other words come first, and a newer line takes its place.
- A turn that has said nothing and named no tool for three seconds says "Let me think.", or
  "One moment, I'm just waking up." while the model is still starting.
- What a look-up on the web brought takes the assistant a while to read: "Let me read through
  it.", when the voice has been silent for three seconds.
- When the same work goes on after its line (an email being written, a long page read), five
  seconds of silence are filled with "Just a moment." or "Still on it.", each once.
- A question is asked at the end of the turn: for a reminder or an event with what it is and
  when (its first two `rows`, each by its `said` where it has one), then its `title`.
- A change made after a yes is confirmed at once with the beginning of its `outcome`'s
  `spoken`, up to the colon: "Added.". The rest is on the card.
- A change made without asking is said at once with what nobody had said before: its `done`
  and, for a reminder, an event or a person, its first two `rows`: "Reminder added: Call the
  bank, tomorrow at 9 AM.". One taken back in words is said by the turn's text.

No line is said twice in a turn, nor after a `decision`, `done` or a stop.

Of a list, or a table's rows, the voice says the first three, and the fourth and fifth when
the list ends there. After the third of a longer one it says how many are left: "And nine
more, on your screen." Headings and a table's column names are not said. The turn's text
keeps all of it.

Playback uses the audio clock. Fast packets start immediately. When synthesis
approaches real time, the player can hold up to 160 ms before the first sound
to cover the growing packet sizes. Contiguous packets retain their exact
offsets. After running dry, the player may rebuild a reserve within a 120 ms
budget including elapsed silence. A longer stall resumes immediately. The
stopwatch counts the full audible gap, including any recovery delay.

### The stopwatch

`POST /v0/voice/timings` takes an object of these fields, all optional, in ms unless named
otherwise, measured on the page's clock from the release of the microphone:
`press_to_capture_ms`, `held_ms`, `release_to_words_ms`, `stt_ms`,
`first_partial_ms`, `endpoint_ms`, `interrupt_ms`, `release_to_agent_ms`,
`release_to_tool_ms`, `release_to_result_ms`,
`release_to_first_text_ms`, `release_to_first_audio_ms`, `release_to_first_sound_ms`,
`first_synth_ms`, `first_piece_ms` (the length of sound of the first piece),
`first_sentence_chars`, `output_latency_ms`, and:

| Field | |
|---|---|
| `warm` | bool: the microphone was already open at the press. |
| `preroll_ms` | Sound kept from before the press. |
| `noise_suppression` | bool: what the browser reports for the microphone track. |
| `gaps` | int: times the sound ran dry inside a sentence. |
| `waits` | int: times the sound had ended before a new sentence's first piece came. |
| `longest_gap_ms` | The longest time the sound ran dry. |
| `first_gap_piece` | int: the `seq` of the first piece that came late inside a sentence. |

## Private sessions

Start before uploading, recording or composing a private message. A successful
`POST /v0/private` returns 201 and `{thread_id, token}`. Keep both in this
tab's memory. Send the token only as `X-Splash-Private` on requests to the
local API. Never put it in a URL or retry without it. A stale token returns
410. An endpoint outside its scope returns 403. Private responses use
`Cache-Control: no-store`.

The token permits the matching thread's messages, take-back, decisions, Undo, events, stop,
uploads and media, private jobs, speech and transcription, and read-only
status, settings, features and voice. A private thread has no profile route,
title generation, transcript traces, model call records, voice timings,
indexing, memory extraction or Keep. Conversation entries and media job
records live in an in-memory SQLite connection. Media and temporary audio
can require local files under the profile's restricted `.private` directory.
The installed private renderers read prompts from scoped files instead of
process arguments. Their temporary directories are scoped to the job.
Generation disables prompt metadata. Private mode does not guarantee
anonymity or forensic erasure.

- `PATCH /v0/private` with `{"knowledge": true}` permits read-only Knowledge
  lookups for this session. The default is false. Revoking access stops future
  lookups. End the chat to discard facts already present in the conversation.
- `DELETE /v0/private` invalidates the session and requests disposal. A 204
  confirms cleanup. A 503 indicates that a reader has not finished releasing
  files yet. End the session on page exit, including navigation to another chat.
- The server also closes abandoned sessions after 30 minutes since the last
  action. Status and job polling cannot extend this deadline. Shutdown disposes
  live sessions. Startup cleans abandoned scratch left by a previous process.

External searches, page visits, connected services and changes that survive
the chat require review. Downloads, approved actions and copies held by the
other services can survive the session. Regular history and learned memories
are independent of these sessions.
