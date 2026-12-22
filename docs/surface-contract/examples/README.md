# Recorded examples

Real event streams of the turn loop, recorded on the evening of 1 December 2026 (after the
reminder, calendar and correction changes of that day) with the local model, on
the demo persona's data ("Emma"), with the date pinned to Wednesday 15 May 2024 and the web
tools served from saved pages. Nothing in here is anyone's real mail, calendar or files.
The mail examples (`06a` to `06d`, `14a` with `14b`, and `15`) were recorded again on
3 December 2026, after mail moved behind the door (contract section 3.4): the same
messages on the same day, with mail read from the stand-in for Gmail over the demo
mailbox.

Use them to build and test a surface without the backend running.

## The two kinds of file

**`<name>.jsonl`**: one part of a turn. One event per line, in order:

```json
{"t": 0.757, "kind": "tool_call", "text": "list_events", "data": {"args": {"date": "2024-05-15"}}}
```

`t` is seconds since the message (or the decision) was sent. `kind`, `text` and `data` are
exactly what the loop handed out; the [contract](../README.md), section 3.1, says what each
kind means. The trace-only `model_call` events are left out, as the HTTP interface will
leave them out. Replay a file with its timing to see the turn as a user would.

**`<name>.thread.json`**: the thread as a surface reads it back right after that part:
the conversation as shown (`messages`) and the decision it is waiting on (`waiting`, or
null). This is "what survives a reload". For a thread a background job started it also
holds `job_id`, and its first message is the job's own instruction, not the user's words.

**`<name>.inbox.json`**: the Inbox at that moment: `{"items": [...]}`, each item as
the contract's section 6.3 describes it. `created_at` and `last_at` are real clock times
of the recording; only the persona's own date is pinned.

## The examples

| File | Shows | Worth noticing |
|---|---|---|
| `00-first-message-nothing-read-ahead` | The first message when the model has not yet read the instructions and the tool menu. Kept from the recording made earlier the same evening: the later run found the model already warm. | 9.7 s before the first sign. The app avoids this: what every chat begins with is read once and kept in a file, which is loaded in a moment. It still happens with the first message ever, and when the model, its instructions or its menu have changed. |
| `01-plain-answer` | A reply with no tool. | First word after 0.2 s. Only `delta`s and `done`. |
| `02-lookup-calendar` | One read tool, then the answer. | `tool_call` at 0.76 s is the first sign; the first word at 1.5 s. The result names the day with its weekday and gives each event its number (`#6`). `ok` true, `untrusted` false. |
| `03-answer-with-sources` | A library search that misses, a search through everything that hits, an answer, sources. | Ten sources for an answer that used one file. The `.thread.json` has the text and no sources. |
| `04a-write-waits-for-approval` → `04b-write-approved` | A reminder: the decision card, then the approved write and the closing sentence. | The card is the only event of the first part and arrives after 1 s; its `preview` is the weekday the date falls on. The result names the reminder (`#1`). `04a….thread.json` is the card as read back after a reload. |
| `05a-write-waits-for-approval` → `05b-write-declined` | The same, declined. | `tool_result` with `"ms": null` and `"ok": false`: it did not run. |
| `06a-reading-mail` → `06b-reply-saved-as-draft` → `06c-delete-draft-waits-for-approval` → `06d-delete-draft-approved` | Reading the unread mail; a reply, which saves a **draft with no card** (the assistant never sends); then deleting that draft, which **asks first**. | Every mail `tool_call` carries `"source": "gmail"` (the other tools' calls carry none), and every mail result has `"untrusted": true`. A mail result is compact JSON: `{"threads": [{"id", "messageCount", "messages": [{"snippet", "subject", "sender", "toRecipients", "date", "labelIds"}]}], "resultCountEstimate"}`, one preview per email with its 16-hex `id`, at most six. `06a`: one `get_unread_emails` (six previews), and the answer is written from the previews alone; no email is opened. `06b`: `find_people` (no saved person), then `search_emails` (four previews), then `draft_email` runs with **no `approval_request`** — its result is the whole draft ("Draft #1 saved, not sent…"). The reply is written from the preview of Mark's email; no `get_email`. `06c`: a single `approval_request` for `delete_draft`, its `preview` the draft `06b` wrote. `06d`: the approved delete runs and the draft is gone. |
| `07-web-lookup` | A web search and an answer with page URLs as sources. | The pages are saved fixtures on `.example` addresses. |
| `08-exact-calculation` | Two exact tools in one step. | Two `tool_call` / `tool_result` pairs back to back. |
| `09-stopped-by-the-user` → `10-next-message-after-a-stop` | A long answer stopped after 40 pieces of text; then the next message in the same thread. | `done` with `"stopped": "cancelled"` came 7 ms after the stop was asked. The thread keeps the text that had arrived. The next message is answered normally. |
| `11a-two-requests-in-one-message` → `11b-two-requests-approved` | "Show my reminders, and add one…": a read, text, then a card; then the approved write. | Both halves were carried out in this recording. The list is shown in `11a`, before the card: a surface that clears the text when the card is answered loses it. Not guaranteed (limit L12). |
| `12a-reminder-asked` → `12b-corrected-before-deciding` → `12c-approved-once` | The handoff's own case: "remind me Thursday at four…", then "actually, five" instead of a decision, then one approval. | The first card has the time (`"time": "16:00"`) and `"replaces": null`. The first card is settled as not run when the correction arrives. The second card changes only the time, and says so itself: its `replaces` holds the first card's id and arguments and `"changes": {"time": {"from": "16:00", "to": "17:00"}}` (also in `12b….thread.json`, the card as read back). One reminder is written, and the closing sentence says 17:00. In 18 runs of this conversation 17 ended like this; in the other the second card kept 16:00 and its `changes` was empty (limit L20). |
| `15-a-read-that-failed` | "Open the email with id 99999": a tool that ran and failed, and what the model does next. | `get_email` is called with `"threadId": "99999"` and `"source": "gmail"`. Its `tool_result` has `"ok": false` with `ms` set: the tool ran and could not do what was asked (compare `05b`, where `ms` is null: it did not run). Its text is the server's own sentence, "Requested entity was not found." `untrusted` is true on it all the same: it says which tool answered, not what came back. The model reads nothing else and says no such email exists, quoting that sentence. |

## The Inbox examples

| File | Shows | Worth noticing |
|---|---|---|
| `14a-inbox-brief-run` | The morning brief's turn: four reads made by the job (`list_events`, `list_reminders`, `get_unread_emails`, `recent_people_notes`), then the model writes. | The four reads take 53 ms together; only the mail read carries `"source": "gmail"`, and it gives the six unread previews. The first word comes at 5.1 s, the brief is done at 11.2 s. No tool is offered to the model in this turn. The brief has four sections; "What I learned" says there is nothing (no note was saved). The `.thread.json`'s first message is the job's own instruction. |
| `14b-inbox-with-the-brief` (`.inbox.json`) | The Inbox with that brief as an item, from the same recording. | `answer` is the brief's text. |
| `16a-inbox-with-a-people-ask-waiting` (`.inbox.json`, `.thread.json`) | The Inbox with a People harvest ask waiting for a decision, and its thread: a fact about Mark Davies from one of the user's conversations, to be added as a note on his card. Recorded on 3 December 2026 from the harvest's own code against a scratch database; the ask is opened by code and pauses before any model call, so the Inbox holds this item alone. | `about` holds where the fact came from: the conversation (`source_thread`), the person, the note proposed and the user's own sentence (`evidence`). `tainted` is false on the card and in `about`: nothing was read from outside, and the user's message named Mark without his address, so the fact was asked about rather than saved silently. The card's `preview` names the person. |

The decision on an Inbox ask (the approved write, then a closing sentence) and the item
afterwards are recorded with the mail work that follows the mail scan's retirement.
Deciding is the same call as deciding in a chat (`04a` → `04b`, `05a` → `05b`).

## What they are not

- **Not a promise of wording.** The model samples: the same message gives different words,
  and sometimes a different choice of tool, each time. Build on the event kinds, their order
  and their fields.
- **Not the HTTP framing.** That is planned (contract section 7.3): the same events, each
  as one server-sent message with an `id`, after a first `turn` message.

## Recording more

The recorder builds a sealed scratch copy of the measuring kit's seed data, pins the date
and drives `engine.run_turn` / `engine.resolve_approval`, writing every event as it comes.
It is a lead's script, not product code yet; it moves into the repository with the HTTP
layer, together with a test that replays these files through that layer. For the mail
examples of 3 December the scratch copy holds the demo persona's files and a fresh, empty
database, and each recording runs with the stand-in for Gmail started for it over that
copy's mailbox, on the pinned day; no one's own connections are read.
