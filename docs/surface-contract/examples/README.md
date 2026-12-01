# Recorded examples

Real event streams of the turn loop, recorded on 1 December 2026 with the local model, on
the demo persona's data ("Emma"), with the date pinned to Wednesday 15 May 2024 and the web
tools served from saved pages. Nothing in here is anyone's real mail, calendar or files.

Use them to build and test a surface without the backend running.

These recordings predate two fields every `tool_result` now carries, `ok` and `untrusted`
([contract](../README.md), section 3.1). Until they are recorded again, read a recorded
result as failed when its `ms` is null or its text begins "Error:" or "Blocked:".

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
| `00-first-message-nothing-read-ahead` | The first message when the model has not yet read the instructions and the tool menu. | 9.6 s before the first sign. The app reads ahead at start-up to avoid this; it still happens after the model was unloaded. Also: a plain request that searched the library first. |
| `01-plain-answer` | A reply with no tool. | First word after 0.2 s. Only `delta`s and `done`. |
| `02-lookup-calendar` | One read tool, then the answer. | `tool_call` at 0.76 s is the first sign; the first word at 1.4 s. |
| `03-answer-with-sources` | A library search that misses, a search through everything that hits, an answer, sources. | Ten sources for an answer that used one file. The `.thread.json` has the text and no sources. |
| `04a-write-waits-for-approval` → `04b-write-approved` | A reminder: the decision card, then the approved write and the closing sentence. | The card is the only event of the first part and arrives after 1 s. `04a….thread.json` is the card as read back after a reload. |
| `05a-write-waits-for-approval` → `05b-write-declined` | The same, declined. | `tool_result` with `"ms": null`: it did not run. |
| `06a-reading-mail` → `06b-reply-waits-for-approval` → `06c-reply-approved` | Reading the unread mail; a reply proposed after mail was read in that turn; the draft saved. | `06b`: `"tainted": true` and a warning on the card. `06c`: "saved to the outbox", and a blank-line `delta` before the closing sentence because the turn had already shown text. |
| `07-web-lookup` | A web search and an answer with page URLs as sources. | The pages are saved fixtures on `.example` addresses. |
| `08-exact-calculation` | Two exact tools in one step. | Two `tool_call` / `tool_result` pairs back to back. |
| `09-stopped-by-the-user` → `10-next-message-after-a-stop` | A long answer stopped after 40 pieces of text; then the next message in the same thread. | `done` with `"stopped": "cancelled"` came 3 ms after the stop was asked. The thread keeps the text that had arrived. The next message is answered normally. |
| `11a-two-requests-in-one-message` → `11b-two-requests-approved` | "Show my reminders, and add one…": a read, text, then a card; then the approved write. | Both halves were carried out in this recording. Not guaranteed (limit L12). |
| `12a-reminder-asked` → `12b-corrected-before-deciding` → `12c-approved-once` | The handoff's own case: "remind me Thursday at four…", then "actually, five" instead of a decision, then one approval. | **It goes wrong, and that is why it is here.** "At four" is in neither proposed reminder (a reminder has no time). "Actually, five" produced a new card with the **date** moved one day. The closing sentence then says "at four". One reminder was written, on the wrong day. A second approval of the same card was refused, as it should be. Limits L4 and L20. |

## The Inbox examples

| File | Shows | Worth noticing |
|---|---|---|
| `13a-inbox-with-a-suggestion-waiting` (`.inbox.json`, `.thread.json`) | The Inbox after the mail scan found one dated commitment: a suggestion waiting for a decision, and its thread. | `about` holds the email and the words the day was worked out from: "Saturday 18th", in an email sent on Monday 13 May 2024, is 18 May. `tainted` is true with no warning sentence: the surface has to show that outside text was read. The email also says "8 AM"; the reminder has no time of day (limit L4). |
| `13b-inbox-suggestion-approved` | The decision: the write runs at once, then a closing sentence. | The `tool_result` arrives within milliseconds of the yes; the sentence a second later. |
| `13c-inbox-after-the-decision` (`.inbox.json`) | The same item afterwards. | `decisions` holds what was approved and the action's own result, with `ok`. |
| `14a-inbox-brief-run` | The morning brief's turn: three reads made by the job, then the model writes. | The three reads take 50 ms together; the first word comes at 4 s, the brief is done at 6.5 s. No tool is offered to the model in this turn. |
| `14b-inbox-with-the-brief` (`.inbox.json`) | The Inbox with that brief as an item. | `answer` is the brief's text. |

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
layer, together with a test that replays these files through that layer.
