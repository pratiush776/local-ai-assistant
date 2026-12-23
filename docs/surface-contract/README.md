# The surface contract

What the assistant's backend promises to any surface (the web app now, voice later), what
it expects of one, and where the two do not meet yet.

**Contract v0 · 1 December 2026 · from the backend lead · answers
[`FRONTEND_PRODUCT_HANDOFF.md`](../../FRONTEND_PRODUCT_HANDOFF.md)**

It describes the backend on the branch `backend-hardening`. Like the handoff it answers, it
is a starting point and not a frozen requirement list: when a section turns out wrong or
thin, change the section and say so in [section 12](#12-changes-to-this-contract).

Two companion files: [`journeys.md`](journeys.md) answers the handoff's journeys one by one
(what works, what survives a reload, what the screen can promise, which recording shows
it), and [`examples/`](examples/) holds real recorded event streams to build against.

Every statement carries one of three marks:

| Mark | Meaning |
|---|---|
| **Works** | In the backend today and pinned by tests. Build on it. |
| **Planned** | Designed in this document, not built. Build the surface against it; it can still change. |
| **Not yet** | No design. The section says what the screen has to admit instead. |

---

## 1. Read this first

1. **One loop, one record.** A surface sends a message into a conversation (a *thread*) and
   reads back a stream of events. The backend records everything a turn did. The surface
   holds nothing it could not get again: after a reload it asks for the thread and draws it,
   including a decision the user still owes. **Works.**
2. **There is no HTTP interface yet.** Today the loop is driven in-process by the test
   window and the command line. [Section 7](#7-the-http-interface-planned) defines the HTTP
   and event-stream interface the backend will serve, one-to-one with what the loop already
   emits. Build the web app against section 7 and against the recorded streams in
   [`examples/`](examples/). Building section 7 is the backend's next slice. **Planned.**
3. **The test window is not a reference design.** It is a Gradio stub for driving the
   backend. Take behaviour from this document and the examples, never from its look.
4. **Measured speed** (1 December, the default setting, 258 scripted turns, the model
   already loaded): the first sign of a response comes after 0.8 s typically and within
   1.9 s nine times in ten; the first word of the answer after 1.2 s and 2.8 s; a whole turn
   takes 5.7 s and 16 s. A plain conversational reply starts after 0.7 s. The first message
   after the app starts, or after the model was unloaded, takes several seconds more. Design
   for these numbers, and for a wait of up to two minutes on the slowest turn
   ([section 9](#9-speed-and-what-the-screen-should-do-while-waiting)).
5. **Eight facts that change what the screen may promise today**
   ([section 10](#10-limits-that-change-the-promise) has all twenty-one):

   | # | Fact | Say this, not that |
   |---|---|---|
   | 1 | The mailbox, the calendar and the drive are demo data: a test persona's files, moved onto today's date. | Label them as demo data. Not "your inbox". |
   | 2 | The assistant writes email **drafts** and never sends; the user copies a draft into their own mail client. Drafts can be listed, revised and deleted, and are shown in full on a Drafts tab. | "Draft saved, not sent". Never "Sent". |
   | 3 | A reminder is a dated list item: a date, no time of day, no alert, no edit or "done" (only add and delete). The handoff's own "Thursday at four… actually, five" goes wrong today (example `12`). | "Added to your reminders for Thursday". Not "I'll remind you at five". |
   | 4 | Sources shown under an answer are not kept. After a reload the answer has its text and no sources. They also list everything the search returned, not only what the answer used. | Show sources as "what I looked at", live only, until this is fixed. |
   | 5 | A dropped file is read in the background, and the backend does not tie a file to a question. A question sent with a file can run before the file is searchable, and it searches the whole library. | "Added to your library, reading…", then "Ready". Not "answering from this file". |
   | 6 | "Remember this" is not immediate. Memory is written by a background step once a conversation has been idle for six hours. | Do not confirm "Saved" on the spot. |
   | 7 | The calendar can be read by day or by title and added to. An event can not be moved or cancelled, and there is no range view. | Offer add; do not offer move or cancel. |
   | 8 | Background work (the morning brief, the daily sweeps) runs only while the app is open and the Mac is awake at that minute. A missed run is not made up later. | "Runs at 7:00 while the app is open". |

---

## 2. The words

| Word | What it is |
|---|---|
| **Thread** | One conversation. It has an id, a title and a record. A chat is a thread the user started; an Inbox item is a thread a background job started (section 6). |
| **Turn** | Everything from one message to the end of its answer: the model's replies, the tools it used, the decision it asked for. A turn has an id. |
| **Part** | A turn runs in one part, or in several when it pauses for a decision: the part before the pause, and one part after each decision. Each part is one event stream. |
| **Event** | One thing that happened in a part, in order: a piece of the answer, a tool starting, a tool's result, a request for a decision, the end. |
| **Request** | The model asking for a tool: a name and arguments, with an id (`<turn id>:<n>`). |
| **Approval** | A request that changes something (or is sensitive after outside text was read) waits for the user's yes or no. The question is stored; the turn carries on after the answer. |
| **Record** | The backend's append-only log of a thread. Everything a surface shows is read from it or from the live stream. Surfaces never write to it. |
| **Surface** | Whatever a person uses: the web app, the command line, a voice loop. Every surface names itself in each message it sends (`"web"`, `"voice"`). |

---

## 3. A turn, as a surface sees it

```
send a message ──► the part's events, in order ──► one of two endings

  delta*  naming  tool_call  tool_result  delta*  …   done                (the turn is over)
                                                      approval_request    (the turn waits)

answer the approval ──► a new part of the same turn ──► the same two endings
```

### 3.1 The events

Each event has a `kind`, a `text` and a `data` object. **Works** (these are the loop's own
events; the recorded examples hold real ones).

| `kind` | When | `text` | `data` | What a surface does |
|---|---|---|---|---|
| `delta` | A piece of visible answer arrived. | The piece. | `{}` | Append it to the answer being shown. Glued together, the deltas of a turn are exactly what the thread shows for that turn later. |
| `naming` | The model has named a tool and is still writing its request. At most one per reply, for its first request. | The tool's name, as the model wrote it. | `{"what"}`: what the tool is to look through or open, for a tool whose first argument is that (`find`, `open`), else null | Show or say what is starting ("Checking your calendar…"), until the `tool_call` or the question. On a turn that uses a tool this is the first sign of life. |
| `tool_call` | A tool is about to run (or was refused: then its result follows at once). | The tool's name. | `{"args": {…}}`, and `"source"` for a tool on an outside server ([section 3.4](#34-a-tool-on-an-outside-server)) | Show activity ("Checking your calendar…"). |
| `tool_result` | The tool finished, or did not run. | The tool's name. | `{"result": "<text>", "ms": <int or null>, "ok": <bool>, "untrusted": <bool>}` | End that activity line, as done or as failed. `ok` is true only when the tool ran and did what was asked: it is false for a tool that failed, and for a request that did not run. `ms` null means it did not run (refused, declined, out of scope, turn stopped). `spoken`, only with a change made after a yes: what became of it, in a sentence a voice can say at once. `untrusted` true means the result holds text written by others ([S3](#5-what-the-backend-expects-of-a-surface)); the text can be long. |
| `approval_request` | A request needs the user's decision. **The part ends here.** | The tool's name. | `{"thread_id", "request_id", "args", "preview", "warnings", "tainted", "replaces", "timing"}`, and `"source"` for a tool on an outside server | Show the decision card ([section 3.3](#33-a-decision)). |
| `citations` | Just before `done`, when the turn read evidence (a file, a memory, a person's note, a past chat, an email or a web page), in any of its parts. | `"N source(s)"` | `{"ids": […], "texts": […], "sources": [{"n", "kind", "name", "detail", "text", "ref", "url"}]}`: the ids and passages of every piece read, and the sources the answer marks by number (`[n]`), in the order it first marks them | Show sources. See limit 4 above. `kind` is `mail`, `file`, `memory`, `person`, `chat` or `web`; `ref` is the item as the apps name it (`{"kind", "id"}`) or null; `url` is a web page's address or null. The web app reads the same sources as its `sources` event (`web/API.md`). |
| `done` | The turn ended. **Exactly one per turn, always last in its part.** | The answer: what was said after the last tool step, plus the sentence the turn ended with when it did not end normally. | `{"steps", "model_ms", "tools_ms", "input_tokens", "output_tokens", "stop_reason", "cut_off"}` and, when it did not end normally, `"stopped"` (and `"error"`). | Close the turn. If `stopped` is set, mark the answer ([section 3.2](#32-how-a-turn-can-end)). |
| `compaction` | Some time after `done`, when the backend summarised the oldest part of a long conversation. | A sentence saying so. | Sizes. | Optional quiet note. Nothing the user must act on. |
| `status` | Only on an answer from the paid model: "Asking Claude…", and a warning if the answer could not be saved. | The sentence. | `{}` or `{"not_saved": true}` | Show it. |
| `model_call` | After each model call. | `""` | Timings and token counts. | Ignore. It is for traces. The HTTP interface does not send it. |

Order guarantees, all **Works**:

- A part ends with exactly one of `done` and `approval_request`. Nothing of the turn follows
  either (only a possible `compaction` after `done`).
- `tool_call` always comes before its `tool_result`. For a tool that ran, `tool_call` is
  sent before the tool starts, so a slow tool can be shown while it works.
- `delta` text is final. Nothing is retracted or rewritten.
- A turn may show text, use a tool, and show more text. Between two such stretches the
  stream carries a `delta` of two newlines.

### 3.2 How a turn can end

`done.data.stopped` is absent when the model simply answered. Otherwise:

| `stopped` | What happened | The sentence the user is shown (sent as a last `delta`, and part of the thread later) |
|---|---|---|
| `cancelled` | The user stopped it, or the surface dropped the stream. | none |
| `time` | The turn hit its time limit (120 s by default). | "This took too long, so I stopped." |
| `max_steps` | It used its eight steps; it was asked to answer with what it had. | none of its own; the answer says what it could not find |
| `working_room` | The conversation left too little room for more tool results; it was asked to answer with what it had. | none of its own; the answer says what it could not find |
| `repeat` | It asked for the same thing twice. | "I kept repeating the same step without progress, so I stopped. I couldn't complete that." |
| `cut_off` | The answer hit the length cap. | "My answer was cut off before it was finished, so it is incomplete." |
| `empty` | The model said nothing, twice. | "I could not put an answer together this time. Please try again." |
| `context_overflow` | The conversation is too long to read even after summarising. | "This conversation has grown too long for me to read in one go, … Please start a new chat and ask again." |
| `model_error` | The model server did not answer. | "The model didn't respond — the machine may be busy. Please try again in a moment." |
| `busy` | Another turn was still running in this thread after the wait. **Nothing was recorded, not even the message.** | "I am still working on your previous message. Please wait for it to finish, or stop it, and send this again." |

On 1 December, 2 of 258 scripted turns ended with a `stopped` value (both `repeat`).

### 3.3 A decision

Anything that changes something waits for the user: adding or deleting a reminder, adding a
calendar entry, deleting a draft or a file. Writing a draft does not wait (nothing is sent).
So does an outbound or destructive action in a turn that has read text written by others,
in that turn or in an earlier one whose text is still in view, including changing a draft
after reading mail. **Works.**

`approval_request.data`, and the same object when the thread is read back later:

| Field | Meaning |
|---|---|
| `thread_id`, `request_id` | What the answer must name. |
| `name` (read-back) / the event's `text` | The tool. |
| `args` | **Exactly what will run.** Show every argument as it is. This view is the authorisation. |
| `preview` | A read-only look-up of what the action touches, when the arguments alone do not say (for "delete reminder 12": its date and text). Shown beside the arguments, never in place of them. May be null. |
| `warnings` | Sentences the backend wants above the card (for example that this turn read outside text before proposing an email). Show them first. |
| `tainted` | True when the turn had read text written by others before proposing this, itself or in an earlier turn whose text is still in view. Show that on the card even when `warnings` is empty. |
| `replaces` | Set when this proposal takes the place of one the user answered with a new message instead of deciding, and it asks for the same action: `{"request_id", "args", "changes"}`, the earlier proposal's id and arguments and what differs, `changes` being argument → `{"from", "to"}` (null where the argument was not given). Null otherwise. Show the difference on the card ("time 16:00 → 17:00"), so the user sees that a correction changed what they meant and nothing else. An empty `changes` means the same request was proposed again. |

What the backend guarantees about a decision, all **Works**:

- **It survives anything.** The question is in the record. After a reload, a restart of the
  app or of the Mac, reading the thread returns it again with the same ids.
- **It is taken once.** Two clicks, two windows or two devices answering the same question
  run the tool once. The second answer gets "not waiting any more" and nothing runs.
- **Declining is recorded.** The model is told the user declined and says so.
- **A new message instead of a decision cancels the question.** The request is recorded as
  not run, and the new message is answered. The model is given the cancelled request
  again in full and told to change only what the user corrected, if the message is a
  correction. When it proposes the same action again, the new card says what differs
  from the one it replaces (`replaces`): that comparison is the backend's own, not the
  model's account of it.
- **The user's time to decide is not the turn's time.** The part after the decision has its
  own time limit.
- **An approved action whose result was never recorded is called uncertain.** If the app
  stopped between the yes and the result, the request is later recorded as "approved and
  started, may or may not have run", not as "not run".

### 3.4 A tool on an outside server

Some tools run on an outside server, reached through the backend's door (the Model
Context Protocol). Today that is mail: `search_emails`, `get_unread_emails` and
`get_email` are served by a server with Google's Gmail shape. Until a real account is
connected it is a stand-in over the demo mailbox, a local process on the Mac; with a
real account the same tools reach Google's server over the network. **Works** (the
stand-in).

- Its `tool_call` and its `approval_request` carry `source`, the server's name
  (`"gmail"`). A built-in tool's events carry no `source`.
- Its result is the server's answer as compact JSON. Mail is read in two steps.
  `search_emails` and `get_unread_emails` give previews, newest first, at most six, as
  `{"threads": [{"id", "messageCount", "messages": [{"snippet", "subject", "sender",
  "toRecipients", "date", "labelIds"}]}], "resultCountEstimate"}`: the email's `id` is
  on the thread, what is shown of it sits in `messages[0]`, and `snippet` is its first
  lines, not its full text (`06a`, `06b` and `14a` show real ones). `get_email` takes
  the `id` of a preview (as `threadId`, 16 hex characters) and gives the same shape for
  that one email, with its full text as `plaintextBody`. A search that finds nothing,
  or no unread mail, is `{}`.
- `untrusted` is true on every mail result.
- When the server can not answer, the result is failed (`ok` false, `ms` set) and its
  text is one sentence of the backend's, not the server's:

| Case | The sentence |
|---|---|
| The server is down, still connecting, or not started | "gmail is not connected right now (*reason*). Nothing was read." The reason is plain words: "still connecting", "no answer within 10 s", "the command '…' was not found", "the connection was lost", and, for a server that needs an OAuth sign-in nobody has given or that can no longer be renewed without the person, 'needs sign-in: sign in under Connections in Settings (the first time, run "connections login gmail")'. A tool that changes something says "Nothing was done." |
| The server is slow | "gmail did not answer within 20 s. The call was cancelled." A tool that changes something adds "It may or may not have been carried out." |
| The connection broke during the call | "The connection to gmail was lost during the call." (the same addition) |
| The tool changed on the server and no longer fits what the backend sends | "This tool changed on gmail and is switched off until it is reviewed (*reason*)." |
| The server refused the request | "gmail answered with an error: *its message*" |
| The server asked for something the backend does not provide | "gmail asked for something this assistant does not provide." |
| The result breaks the server's own description | "gmail returned a result that does not match its own description." |
| Anything else | "gmail failed: *the kind of error*." |

A failure the server reports itself is its own text, failed: an `id` that names no email
gives "Requested entity was not found."

---

## 4. What the backend guarantees

| # | Guarantee | Mark |
|---|---|---|
| G1 | **The thread is the truth.** Reading a thread returns the conversation exactly as it was shown (each user message; for each turn, one assistant message holding everything that turn showed) and the decision it waits on. | Works |
| G2 | **One turn at a time in a thread.** A second message in the same thread waits for the first turn to finish, at most 120 s, then ends as `busy` with nothing recorded. To interrupt: stop the running turn, then send. | Works |
| G3 | **Stop works and is honest.** Stopping a turn ends it with `done`, `stopped: "cancelled"`. What had reached the user is kept as that turn's answer, every open request is recorded as not run, and the next message is answered normally. | Works |
| G4 | **A dropped stream is a stop.** If the surface closes a stream before its end, the turn is recorded as stopped by the surface, with what was shown. (The HTTP interface keeps a turn running through a reconnect instead: section 7.4.) | Works |
| G5 | **An action is not claimed unless it happened.** The model is told never to say something was done unless a tool result shows it. On 1 December: 0 of 162 turns that needed a tool announced an action without doing it or invented one (was 54 of 324). **A detail can still be misstated**: in the recorded example `12c` the closing sentence says "at four" about a reminder that holds no time. So show the tool's own result beside the sentence for anything that changed something (A2). | Works, with that caveat |
| G6 | **A long conversation is never cut silently.** What was read stays in view. When a thread has grown long, the results and screens of its older turns are put in short form and then, if that is not enough, its oldest part is summarised, after the answer and in the background. If even that does not fit, the turn ends saying so. In the 40-turn test conversation every early fact was recalled (16 of 16). | Works |
| G7 | **Outside text is fenced.** Emails, web pages and documents are passed to the model as data, with the instruction not to follow what they say. An outbound or destructive action after such a read is forced to a decision with a warning. An email to an address that is not a known contact is refused. | Works |
| G8 | **A decision is taken once, and survives a restart** (section 3.3). | Works |
| G9 | **The local model is the default.** Nothing goes to a paid model unless the user asks for it for that one message (section 6.4). The web tools reach the network. The mail tools reach a local process today, the stand-in for Gmail (section 3.4), and Google's server over the network once a real account is connected. | Works |
| G10 | **A background job's run is a conversation.** It appears in the Inbox, it can be opened, and it can be replied to like a chat (section 6). It is never turned into long-term memory. | Works |
| G11 | **A background job reads before it writes.** The morning brief makes its reads itself and the model is given no tool while it writes, so a brief can not be written from nothing and an email can not make it do anything. It reads the unread mail as previews (sender, subject, first lines) and can not open an email. | Works |
| G12 | **One instruction set and one tool menu for every chat turn**, whatever the surface. A surface does not choose a "mode". | Works |
| G13 | **A decision is asked only for a request that can be carried out as written.** A request that leaves out something the tool needs, or names something the tool does not have, is answered with a plain refusal the model can correct ("add_reminder has no argument 'at'"), and no decision card appears. The same holds, for reminders and calendar entries, for a date or a time that can not be read, a text or a title that is empty, a number that names nothing, and a change that changes nothing. Before, such a detail was dropped without a word, or the card was shown and the write failed afterwards. | Works |

---

## 5. What the backend expects of a surface

Break one of these and the guarantees above stop holding.

| # | Rule | Why |
|---|---|---|
| S1 | **Hold nothing.** Draw a thread from what the backend returns. Keep no copy of a conversation, an approval or a setting as the truth. | A second device, a reload or a restart must show the same thing. |
| S2 | **Read a stream to its end**, or stop the turn on purpose. Do not abandon one. | A dropped stream is recorded as a stop (G4). |
| S3 | **Render every piece of model or tool text as inert.** Markdown to text and basic formatting only: no raw HTML, no scripts, no iframes, **no images loaded from a URL**, no auto-opened links. A link shows its real target and opens only on a click. Never fetch anything because the text said so. | Answers quote emails, web pages and documents written by strangers. A remote image is enough to leak what is on screen to an attacker's server. This is the surface's main security duty. |
| S4 | **Show a decision from the backend's object, completely**: every argument as it is, the preview beside it, the warnings above it, the outside-text flag. Never paraphrase, summarise or pre-fill it. | The card is what the user authorises. |
| S5 | **Answer a decision with the ids it came with**, and treat "not waiting any more" as normal (someone answered it elsewhere, or a newer message cancelled it): re-read the thread. | G8. |
| S6 | **One message at a time per thread.** Disable send, or queue locally, while a turn runs. Offer Stop. | G2. |
| S7 | **Show a turn's ending as it was.** If `stopped` is set, the answer is partial or absent: mark it, keep its text, offer to try again. Never hide a cut-off answer or retry silently. | G3, G5. |
| S8 | **Say what the backend says about wording that matters**: "Draft saved", "demo data", "couldn't check". Do not upgrade a promise on screen. | Section 10. |
| S9 | **Name yourself** in every message (`surface`), and send plain text. A file is uploaded on its own (section 6.1), never pasted into the message. | Traces, and the file's own life cycle. |
| S10 | **Expect silence.** A turn can show nothing for seconds while the model reads. Show that it is working, show the tool it is using, and keep Stop reachable (section 9). | Measured tail. |
| S11 | **Ship no third-party scripts, fonts or analytics.** Everything the page loads comes from the backend's own address. | The app is local and reads private files. |
| S12 | **Do not build on the test window's endpoints or on tool names.** Tool names will change as the tools are consolidated; show a tool by the label the backend gives ([A3](#11-what-the-backend-lead-added-to-the-handoff)) and fall back to a generic "Working…". | Section 8. |

---

## 6. Beyond chat

### 6.1 Files and the library

| Step | What the backend does | Mark |
|---|---|---|
| Add a file | Stores the original bytes, registers a document, queues it for reading. Identical content is recognised and not read twice. | Works |
| Reading | A background worker reads it: `queued` → `processing` (with a stage name and a done/total count) → `done`, or `failed` with an error. A failed one can be retried. A reading interrupted by a restart is picked up again. | Works |
| Looks like one you have | An upload that resembles a document already in the library is **held** until the user chooses: keep both, replace the old one (the old document keeps its id and gets the new content), or cancel the upload. | Works |
| Search | Every chat turn can search the whole library and memory (`search_knowledge`, then `deep_search` through everything, slower). | Works |
| A file tied to a question | The turn does not know which file was just dropped, does not wait for it, and searches everything. | Not yet |
| Open a named document, read the next passage, compare two versions | No tool for any of the three. | Not yet |
| "Replacement is now searchable" | The reading task of the replaced document reports it like any other; nothing ties that to the conversation that asked. | Not yet |

### 6.2 Memory

| What | Today | Mark |
|---|---|---|
| Where memories come from | A conversation idle for six hours is closed out; a background step then distils durable facts from it. In a personal app, what the person says of themselves is noted right after the answer instead (`GET /v0/owner`), also what they leave open for another time, and this step leaves it out. | Works |
| Reading them | Listed with their text and date, and the chat message each came from when its trace is still there; can be edited and forgotten. | Works |
| Using them | Found by the same search as files (`search_knowledge`). There is no always-present profile yet. | Works |
| "Remember that I prefer morning flights" | In a personal app it is noted within seconds, and a fresh thread started after that knows it. Elsewhere there is no explicit save: it becomes a memory hours later, if the distiller keeps it. | Works |
| Inbox threads | Never distilled into memory, whatever is said in them. | Works |
| A fact about a person | Routed to People when it is safely about a curated contact (section 6.6); otherwise kept as ordinary memory like any other fact. | Works |
| The conversation's recap | Besides the short facts, the filing step writes a plain-language recap of the whole conversation as a searchable document (it supersedes the thread's earlier recap). It can name people, and it is what lets an old conversation be found again later. It is a separate record from a person's People card (section 6.6, removing someone). | Works |

### 6.3 The Inbox

**Works** since 1 December (it replaced the old approval queue and the old briefs list;
the test window shows it).

A background job's run is a thread like any other, marked with the job that started it. The
Inbox is the list of those threads, newest first. Each item:

| Field | Meaning |
|---|---|
| `thread_id`, `job_id`, `title`, `created_at`, `last_at` | Which run. `job_id` is `morning-brief` or `people-harvest` today. A harvest ask's `title` is the backend's own ("A note about *name*", prefixed with a warning when the source read outside text). |
| `waiting` | The decision asked of the user (the object of section 3.3), or null. |
| `decisions` | Each decision already taken in it: `{"request_id", "name", "args", "approved", "result", "ok"}`. `result` null and `ok` null mean: approved, but no result was recorded (the app stopped part-way). |
| `answer` | What the run's latest turn showed (the brief's text), or "". |
| `stopped` | How that turn stopped, when not normally (the keys of section 3.2), or null. |
| `about` | The item's origin, or `{}`. For a harvest ask: `{"source_thread", "subject", "note", "evidence", "tainted"}` — the conversation it came from, the person, the note it wants to add, the user's own sentence it was grounded in, and whether that source read outside text. Read it by `job_id`. |

The backend gives facts, not a status word. A surface words them: `waiting` → "needs your
decision"; a decision with `approved: false` → "dismissed"; `ok: true` → "added";
`ok: null` → "approved, result unknown: check before doing it again"; `stopped` →
"couldn't finish".

- **Deciding** an Inbox item is the same call as deciding in a chat (thread id, request id).
  The result of the action comes back at once; a closing sentence is written afterwards.
- **Opening** an item shows its thread. The first message of a job thread is the job's own
  instruction, not the user's words: its `surface` is `job:<job id>`. Draw it as the job's
  line, or hide it.
- **Replying** in a job thread is an ordinary turn with the full tool menu. A reply sent
  instead of a decision cancels the question (section 3.3).
- **Inbox threads are deleted** 30 days after their last activity.
- **The morning brief** reads the calendar, the reminders, the unread mail and the notes
  the harvest saved to People overnight, itself, then the model writes the brief with no
  tool at hand. The unread mail comes as previews (sender, subject, first lines): whether
  an email needs a reply is judged from its preview, as a person scanning an inbox does. A read that failed reaches the model as an error and the brief says
  "Couldn't check." for that part. Each read is also in the thread's record with its own
  success or failure ([A5](#11-what-the-backend-lead-added-to-the-handoff)). The brief has a
  fourth section, "What I learned", that reproduces each silently-saved people note verbatim
  (section 6.6): it is the review surface for silent saves, so keep its wording as given.
- **Schedules**: the brief at 07:00, local time, only while the app is open and the Mac
  awake (limit 8). "Run now" starts one extra run and leaves the daily schedule in place.
  A switch pauses all background work; it is on again after a restart.
- **While a job's model call is running, a chat message waits for that call to finish**
  (the model has one slot; waiting chat calls go before waiting background calls, but a
  running call is not interrupted). Seconds, at 07:00. **Not yet**: background work that
  yields at once.

### 6.4 The paid model

One message can be answered by a paid model instead of the local one, only when the user
asks for it for that message. **Works**, with one caveat: it is pinned by tests with a
stand-in and has never been run against the real service.

What is sent, in full: the fixed system sentence, this thread **as shown** (the text of the
user's and the assistant's messages), and the new message. Not sent: tool results, files,
memories, ids, anything from another thread. The paid model has no tools: it can not read a
file, search or act. Its answer is recorded in the thread with the name of the model that
wrote it. Show all of this before the first use, and mark such an answer.

### 6.5 Settings

Thinking (`off`, `low`, `high`; default `off`, the owner's decision of 1 December: `low`
gets about five look-ups in a hundred more right and makes every answer start about four
times later). Which local model answers. The switch for background work. All take effect on
the next message. **Works** in-process; **Planned** over HTTP.

### 6.6 People

A curated list of the people the user keeps — their names and labels, addresses and phone
numbers, free-text notes, and links between them. The design target is two tiers (section
6 is built for Gmail connected): the curated people here, trusted; over a wider directory
that is searched but never trusted by its mere presence. Only the curated tier is built
today. **The backend is ready and test-pinned; the view itself is the frontend's to build.**

| What | The backend gives | Mark |
|---|---|---|
| The directory | People in display-name order, paginated, a light row each — id, name, its labels, how many addresses and current notes — and a total, enough for a list screen without loading every profile. | Works |
| One profile | A person's whole card: every name and label, every address or number with whether it is confirmed, every current note with where it came from and when, and the links touching them. | Works |
| The notes pane | A person's notes, newest first, paged, current only or including the superseded ones, with a count to size it. | Works |
| A link | One free-text relation ("Maya's husband is Sam"), stored once with a direction and read from **both** ends in the words it was stored in — never an invented inverse. | Works |
| Editing | One write path: add an address, label, note or link, rename, or remove one detail. A correction to a note keeps the old text (superseded, still in history), never a silent overwrite. Each edit is a decision the user approves (section 3.3); adding an address changes who is trusted, so its card says so. | Works |
| Adding someone | Always a decision the user approves. A contact is never created on its own, and never from an incoming email alone. | Works |
| Removing someone | Deletes them from People — their card, notes, addresses, links, and any pending harvest ask about them. It does **not** erase the conversations they were part of: a filed conversation's recap (section 6.2) is a separate record and stays searchable. Removing a contact is not forgetting that a conversation happened. | Works |
| Over HTTP | Section 7 does not serve People yet. | Planned |

**Learning about people from conversations (harvest consent).** When a filed conversation
(6.2) holds a fact about a person, a fixed rule — never the model's guess — decides what
becomes of it:

- **Saved silently** only when *all* of these hold: the conversation read no outside text;
  the fact's exact sentence is in one of the user's **own** messages (not an assistant
  line, not a pasted or quoted block); the subject is exactly one curated person by whole
  name; and a **confirmed** address for that same person sits in that same message.
- **Otherwise asked**, when the person is curated: a `people-harvest` item in the Inbox,
  paused on the write, showing the note it wants to add and — as its `about` — where it
  came from, the conversation and the user's own sentence (section 6.3). A source that read
  outside text is marked on it.
- **Otherwise** the fact is kept as ordinary memory, as before People, and no contact is
  created or changed.

Every silent save is listed next morning under "What I learned" in the brief (6.3), so a
wrong one is caught and removed. **Works.** One known edge: a header-less email *pasted*
into a message and quoting a real confirmed address can pass the silent rule; it is
surfaced in the brief like any other silent save.

---

## 7. The HTTP interface (planned)

Version `v0`. Served by the backend on the loopback address only. No sign-in in v0 (one
user, one machine); reaching it from a phone is a later unit and will add one. Every body
is JSON except an uploaded file and the event streams.

### 7.1 Conversations

| Call | Does | Returns |
|---|---|---|
| `GET /v0/threads` | The chats, newest first. | `{"threads": [{"thread_id", "title", "last_message_at", "pinned", "waiting": <bool>, "running": <bool>}]}` |
| `POST /v0/threads` | A fresh empty thread. Every "New chat" control calls this and nothing else. | `{"thread_id"}` |
| `GET /v0/threads/{id}` | The thread as shown. | `{"thread_id", "title", "job_id": <string or null>, "messages": [{"role", "content", "surface"?}], "waiting": <approval or null>, "running": <{"turn_id"} or null>}` |
| `POST /v0/threads/{id}/messages` | Starts a turn. Body `{"text", "surface", "client_id"}`; add `"answer_with": "paid"` for section 6.4. `client_id` is any unique string: the same one sent twice starts one turn. | An event stream (7.3). `409` when a turn is already running in the thread. |
| `POST /v0/threads/{id}/approvals/{request_id}` | Answers a decision. Body `{"approved": true or false}`. | An event stream: the next part of the turn. `409` with `{"error": "not_waiting"}` when that question is no longer open. |
| `POST /v0/threads/{id}/stop` | Stops the running turn. | `{"stopped": <bool>}`; the open stream then ends with `done`. |
| `GET /v0/threads/{id}/events?after={n}` | Joins the running turn's stream again after a reload (7.4). | An event stream, or `204` when no turn is running. |
| `PATCH /v0/threads/{id}`, `DELETE /v0/threads/{id}` | Pin, rename, delete. | The thread, or `204`. |

`messages[].role` is `user` or `assistant`. `content` is the text as shown. The planned
additions per assistant message are in [A2](#11-what-the-backend-lead-added-to-the-handoff).

### 7.2 Inbox, files, memory, settings

| Call | Does |
|---|---|
| `GET /v0/inbox` | `{"items": [ … ]}` as in section 6.3. A decision uses the approvals call of 7.1. |
| `GET /v0/jobs`, `POST /v0/jobs/{job_id}/run` | Each job with its schedule, its next run and `"needs_app_open": true`; one extra run now. |
| `POST /v0/files` (multipart) | Adds a file. Returns `{"doc_id", "name", "task": {"id", "status"}}`, or `"task": null` when that exact content is already in the library. |
| `GET /v0/files/tasks`, `POST /v0/files/tasks/{id}/retry` | Reading status per file: `queued`, `processing` with `stage`, `done`, `total`, then `done` or `failed` with `error`. |
| `GET /v0/files/held`, `POST /v0/files/held/{doc_id}` | Uploads held because they resemble an existing document; choose `{"choice": "keep_both" or "replace" or "cancel"}`. |
| `GET /v0/documents` | The library. |
| `GET /v0/memories`, `PATCH /v0/memories/{id}`, `DELETE /v0/memories/{id}` | List, edit, forget. |
| `GET /v0/settings`, `PATCH /v0/settings` | Section 6.5. |
| `GET /v0/status` | Is the model loaded; is a turn or background work using it; the backend's version and the contract version. |

### 7.3 An event stream

`text/event-stream`. One message per event of section 3.1 (without `model_call`):

```
id: 7
event: tool_call
data: {"text": "list_events", "data": {"args": {"date": "2024-05-15"}}}

```

- `id` counts from 1 within one turn and goes on across its parts.
- The first message of every stream is `event: turn` with
  `data: {"data": {"thread_id", "turn_id"}}`, sent as soon as the turn holds its thread:
  before the model has said anything ([A1](#11-what-the-backend-lead-added-to-the-handoff)).
- A comment line (`: waiting`) is sent every 10 s of silence so nothing in between closes
  the connection.
- The stream closes after `done` or `approval_request`. A later `compaction` is not part of
  it; `GET /v0/status` shows background work.
- The files in [`examples/`](examples/) hold one JSON object per line,
  `{"t", "kind", "text", "data"}`, where `t` is seconds since the message or the decision
  was sent. They are the loop's real events; a stream is the same sequence in the framing
  above. Replay them with their timing to build against.

### 7.4 Reload, tab switch, lost connection

A turn belongs to the backend, not to the connection. **Planned**; today's loop treats a
closed stream as a stop (G4), so this is new work in the HTTP layer:

- Closing the page or losing the connection does **not** stop the turn. The backend keeps
  reading it to its end and records it.
- `GET /v0/threads/{id}` says whether a turn is running. `GET …/events?after={n}` replays
  the events after `n` and continues live.
- So after a reload: read the thread, draw it, and if `running` is set, join its events
  from 0. If `waiting` is set, draw the card.
- Stop is always the explicit call.

### 7.5 Errors

A failure inside a turn is never an HTTP error: the stream ends with `done` and a `stopped`
value, with the sentence the user should read. HTTP errors are for calls that could not
start: `404` unknown thread, `409` busy or not waiting, `422` a body that makes no sense,
`503` the model server is not running.

---

## 8. What a turn can do today

Twenty tools on one menu, the same for every chat turn. **Names and arguments will change**
when the tools are consolidated; a surface shows a tool by its label (A3), not its name.

| Area | Reads (run at once) | Changes (wait for a decision) | Missing for the handoff's journeys |
|---|---|---|---|
| Library and memory | search; search through everything | delete a file | open a document; read the next passage; compare two; remember now |
| Calendar (demo data plus the user's own entries) | events on a date; find an event by title | add an entry; create an event with participants (stored locally, **no invitation is sent**) | a date range; move; cancel; which of two matches |
| Reminders | list all | add (text, date); delete by id | a time of day; filter by date; reschedule; mark done; an alert |
| Mail (demo mailbox, through a stand-in for Gmail: section 3.4) | search and unread, as previews; one email opened by the id of its preview; list drafts | write, revise and delete email drafts (never send) | a real mailbox; reply threading; send |
| Outside world | web search; read a page | none | none for the basic job |
| Exact answers | arithmetic; a date some days away; days between two dates | none | none |

---

## 9. Speed, and what the screen should do while waiting

Measured on 1 December on the target laptop, model loaded, default settings.

| Moment | Typical | Nine in ten within | Worst seen |
|---|---|---|---|
| First sign of a response (a first word, or a tool starting) | 0.8 s | 1.9 s | 8.7 s |
| First word of the answer | 1.2 s | 2.8 s | 9.0 s |
| First word of a plain conversational reply | 0.7 s | 1.9 s | 3.4 s |
| Whole turn | 5.7 s | 16 s | 29 s |
| First message after the app starts, when the next request was read ahead | 0.5 to 0.9 s | | |
| First message when the model had to be loaded or re-read everything | 3 to 10 s | | |

The last two rows are of an app that read everything again after a start. What every chat
begins with is kept in a file: on 22 December, with the built-in model, the first word of a
new chat, also right after a start, came after 1.6 to 2.4 s.

The target is 0.7 s typical and 1.5 s for the slow end; the backend is close and not there.

What that asks of the screen:

1. **Acknowledge at once, from a real signal.** Show the user's message immediately; show
   "working" when the `turn` message arrives (A1), not on a timer.
2. **Name the tool as soon as the model has.** "Checking your calendar…" from `naming`,
   while the request is still being written, to `tool_result`. A deep search through every
   file takes 10 to 20 s.
3. **Stream the answer** as `delta`s arrive. Do not buffer to the end.
4. **Keep Stop reachable for the whole turn**, and keep the text that had arrived.
5. **Never assume a turn has failed because it is quiet.** The backend ends every turn
   itself: a turn that will not finish ends with `time` at two minutes.
6. **With thinking on `low`** everything above starts about 2.4 s later, one turn in ten
   starts after 11 s, and one in eight makes the user wait more than 30 s for the first
   word. If the user turns it on, say that it is slower.

---

## 10. Limits that change the promise

The handoff asked for "any limitation that changes the promise we can make on screen or
aloud". All of them. **Owner** is the backend workstream that removes it
(W5 tools, W6 knowledge and memory, W7 background work, W4 this contract and the HTTP
layer).

| # | Limit today | What the screen must do until it is gone | Owner |
|---|---|---|---|
| L1 | Mailbox, calendar and drive are demo data on today's date. The mailbox is served by a stand-in for Google's Gmail server (section 3.4). | Label them. | product decision, then W5 |
| L2 | The assistant writes email drafts and never sends; the user copies a draft into their own mail client. Drafts can be listed, revised and deleted through tools and are shown on a Drafts tab; an old draft is asked about once. A real mailbox, reply threading and sending are not built. | "Draft saved, not sent". Never "Sent". | W5 |
| L3 | A draft is written to any address with no contact check, since nothing is sent (a draft reaches no one until the user sends it). The contact allowlist now floors only an event invite (`create_calendar_event`), which refuses a non-contact participant. | Do not imply a draft was delivered. Show an invite refusal as the assistant words it. | W5 |
| L4 | Reminders: nothing rings at a reminder's time, and it has no time zone (L19). A reminder has a day and an optional time of day, can be changed and marked done, and the list can be asked for a day or a range (since 1 December). | A day-and-time promise ("Thursday 16 May at 17:00"), never "you'll be notified". | W7 |
| L5 | Calendar: participants are stored and no invitation is delivered; an event has no time zone (L19). An event with participants is created by a second tool. Since 1 December a listing covers a day or up to 31 days and shows each event's number, and an event can be moved or cancelled by that number; when two events match a name the model is told to ask which one, and the card shows the event that would change. | "Added to your calendar (local)". No invitation wording. | W5 |
| L6 | Sources are sent live and not stored: gone after a reload. | Live only; do not promise "open this again tomorrow". | W6 |
| L7 | Sources list everything the search returned, not what the answer used, and the same passage can appear twice. | Caption them "looked at", not "based on". | W6 |
| L8 | A source opens a document or a URL, not the passage inside it, and not the version that was current when the answer was written. | Open the document; no passage highlight. | W6 |
| L9 | A dropped file is not tied to the question and may not be ready when the question runs. | Show the file's reading state; let the user ask when it is ready. | W6 |
| L10 | No tool reads a named document, the next passage, or compares versions. | Do not offer these as actions. | W6 |
| L11 | "Remember…" is not saved on the spot and gives no confirmation; "where did this come from" is one chat message, when its trace still exists; no always-on profile. | No "Saved" toast for chat requests. The memory list is real and editable. | W6 |
| L12 | A request with two parts ("show Thursday's reminders and add one for rent") is not guaranteed to do both: it is the model that has to ask for both. In 43 runs of that conversation the reminder was written in 42; in the other the closing text said it had been added and no request for it had been made. Where the whole reply was read (15 runs) Thursday's reminders were shown in 14; in the other the wrong day was listed. The list is usually shown **before** the decision card, and the text after the decision only confirms the write (8 of 12 runs). | Keep the text that came before a decision card on screen after the decision. Show what each tool did; do not take the closing sentence's word for it. | W5 |
| L13 | Background work needs the app open and the Mac awake at the scheduled minute; a missed run is skipped. | Show the next run time and "while the app is open". | W7 |
| L14 | A chat message sent while a job's model call runs waits for that call. | Nothing special; it resolves in seconds. | W7 |
| L15 | A reload during a turn: the thread shows the message and what was recorded so far; the live text reappears only when the turn ends. | Until 7.4 is built, read the thread again when the turn should be over. | W4 |
| L16 | Stop is honoured; how fast the model actually stops is not yet measured against the 300 ms target. | Stop the display at once; do not wait for `done` to stop showing text. | W2, W8 |
| L17 | The paid model has never been called for real. | Treat it as untested. | needs the owner's permission |
| L18 | No voice path: nothing listens, nothing speaks, no "what the listener actually heard". | Text only. | after W8 |
| L19 | Dates and times are the Mac's local time with no time zone attached. | Do not show a time zone as if it were known. | W5 |
| L20 | A correction sent instead of a decision ("actually, five") cancels the open proposal. The model is given that proposal again and told to change only what was corrected, and the new card says what differs from it (`replaces`, section 3.3). It is still the model that writes the new proposal: in the test conversations the owner's own case ended with one reminder at five in 17 of 18 runs (7 of 12 before); in the other the new proposal kept four, and its card said so (`changes` was empty). A corrected day and a corrected text were right in 6 of 6 runs each. Not measured yet: a correction of a request with a very long value (an email's body), which is pointed at and not repeated to the model. | Show the difference from `replaces` on the new card, and say it plainly when nothing changed. Do not treat a correction as a small edit applied to the open card. | W5 (mail) |
| L22 | A fact a conversation framed around the user, not the person — "my neighbour Priya is a vet", a contact's address read as the user's own — stays in memory and does not reach that person's card. It is a recall gap, not a wrong write: the fact is kept, just not filed under the person. | A person's profile may not hold every fact a conversation gave about them; the memory page can. Do not promise the People view is the whole of what is known about someone. | W6 |

---

## 11. What the backend lead added to the handoff

The handoff is the frontend's list. These are added from the backend's side of the product:
things a polished surface needs that the handoff did not ask for, each with what it changes
in the backend.

| # | Addition | Why a polished product needs it | Backend work | Mark |
|---|---|---|---|---|
| A1 | **An immediate, real acknowledgement.** The first message of every stream (`turn`) is sent the moment the turn is accepted, before the model has read anything. | The first model-made signal takes 0.8 s typically and up to 9 s. A spinner on a timer lies when the backend is in fact busy or down. | In the HTTP layer. | Planned |
| A2 | **The thread tells more about each answer when read back**: its `turn_id`, how it ended (`stopped`), which model wrote it, its sources, and what each tool did (name, label, ok or failed, time). | "Come back tomorrow and see exactly what happened" (the handoff's first line) needs more than text. Today a reopened thread has the words only. | The record has all of it except stored sources (L6); the read model has to return it. | Planned |
| A3 | **A label for every tool activity**, written once in the backend: "Checking your calendar", "Searching your files", "Reading the page". | Screen and voice must say the same thing, and tool names will change. | A small table beside the tool menu; sent on `tool_call`. | Planned |
| A4 | **`ok` and `untrusted` on every `tool_result`.** | The surface should show a failed step as failed without parsing text, and should know which results hold a stranger's words. | A tool that could not do what was asked is recorded as failed, and both facts are on the event (section 3.1; example `15-a-read-that-failed`). | Works |
| A5 | **Per-source status for a brief**: for each of calendar, reminders and mail, whether its read succeeded. | The handoff asks that "nothing due" means a read that worked. Wording by the model is not proof; the read's own result is. | Each read is a recorded step with its result; the Inbox item has to list them. | Planned (the reads themselves: Works) |
| A6 | **Uncertain is a state.** An approved action whose result was never recorded is shown as "approved, result unknown". | The handoff asks for it. Saying "not run" about something that may have run invites a duplicate. | In the loop and the Inbox. | Works |
| A7 | **A turn survives its connection** (section 7.4): reload, tab switch and a lost connection do not stop it, and its stream can be joined again. | The handoff's "continue a conversation" journey. Today a closed stream is a stop. | A per-turn event buffer in the HTTP layer. | Planned |
| A8 | **One message is one turn** (`client_id`). | A retry after a lost connection must not send the message twice. | In the HTTP layer. | Planned |
| A9 | **A status call**: model loaded, model busy with a turn or with background work, backend and contract versions. | "Why is it slow?" and "is it running?" need a true answer, and a surface must be able to refuse a backend it does not understand. | New, small. | Planned |
| A10 | **A capabilities statement**: which sources are demo data, which actions are local only, which tools exist, each with its label. | The screen should not hard-code section 10; it should ask. When a limit is removed, the screen changes without a release. | New, small. | Planned |
| A11 | **Catch-up for a missed brief**: if the Mac was asleep at 07:00, run the brief when it wakes, once. | A morning brief that silently does not exist is the worst kind of unreliable. | One scheduler setting plus a test. | Not yet (proposed) |
| A12 | **Privacy on the page**: before the first paid answer and the first web search, say what leaves the machine (section 6.4; a web search sends the query the model wrote). | Local-first is the product's promise; the two exits should be visible. | None: the facts are in this document. | Works |
| A13 | **Rendering as a security boundary** (S3) and **no third-party code** (S11). | The backend fences outside text for the model; the screen is where that text meets a browser. | None in the backend. | — |
| A14 | **Every example in this contract is recorded from the real loop** and can be replayed, so the surface is built against behaviour, not description. | Removes "works on my mock". | The recorder, and a test that keeps the examples true once section 7 exists. | Works (recorded) / Planned (the test) |

---

## 12. Changes to this contract

| Date | Change |
|---|---|
| 2026-12-01 | First version. |
| 2026-12-01 | The background jobs and the Inbox moved onto the turn loop the same day: everything that was marked "Building" is "Works", and that mark is gone. The recorded Inbox example 14 added. |
| 2026-12-01 | Every `tool_result` says whether the tool ran and did what was asked (`ok`) and whether its result holds outside text (`untrusted`): addition A4 works. A request with a missing or an unknown argument is refused in plain words before any decision is asked (G13). The recorded examples predate the two new fields; they are recorded again with the reminder and calendar changes. |
| 2026-12-01 | Reminders have a time of day, can be changed and marked done, and are listed by day or range; the calendar lists a range, numbers its events, and can move and cancel one (L4, L5, L12, L20 rewritten to what is left; G13 widened). A write's result now names what it wrote ("Reminder #4 set for 2024-05-16 (Thursday) at 17:00: …"), and a decision card's `preview` shows the weekday a new entry falls on, or the entry as it is before a change. The examples are recorded again on this code. |
| 2026-12-01 | A correction sent instead of a decision is tied to the proposal it replaces: the model is given the cancelled request again, and the new decision card carries `replaces`, the earlier request and what differs (section 3.3). L20 and L12 rewritten with the evening's measurements; the examples recorded again. |
| 2026-12-03 | People added (section 6.6): the curated directory, profiles, notes with history, free-text links read from both ends, one approved write path, and the harvest-consent floor (saved silently only under a strict same-message rule, else an Inbox ask, else memory). A harvest ask has its own `job_id` (`people-harvest`) and carries its origin as `about` — the conversation and the user's own sentence (section 6.3). The brief gains a "What I learned" section listing every silent save. Removing a contact does not erase the conversation recap that names them (separate records, section 6.2). Limit L22 added (a fact framed around the user stays in memory, not the person's card). The People-specific streams (a harvest ask, a brief with "What I learned") are still to be recorded; until then the brief is built as `14`. |
| 2026-12-03 | The nightly mail scan is retired: the morning brief lists the unread mail and the user asks from there. Its `suggest-reminders` Inbox items, their `about` (the email and its sentence) and limit L21 are gone, and so are examples 13. Example `16a-inbox-with-a-people-ask-waiting` records a People harvest ask waiting in the Inbox; the after-decision example for an Inbox ask is recorded with the mail work that follows. |
| 2026-12-03 | Mail is read through the door from a server with Google's Gmail shape, today a stand-in over the demo mailbox that runs as a local process (section 3.4). Mail is read in two steps: search and unread give previews (an `id`, the sender, subject and first lines), and `get_email` opens one by the `id` of its preview (`threadId`); the results are JSON, `{}` for nothing found. A mail `tool_call` and decision card carry `source`. The sentences of a server that is down, slow or changed are listed in section 3.4. G9 and G11 rewritten; the morning brief reads the unread mail as previews. The mail examples (`06a` to `06d`, `14a`, `14b`, `15`) were recorded again on the same day and show the new shape. |
| 2026-12-03 | A remote server can need an OAuth sign-in (Google's Gmail server does): the person signs in once with `connections login`, and until then, or when the sign-in can no longer be renewed, its tools say the server is not connected with the reason 'needs sign-in: run "connections login gmail"' (section 3.4). The backend never opens a browser by itself. |
| 2026-12-14 | The `citations` event carries `sources` (what the answer marks by number) in place of `citations`; the recorded examples `03` and `07` predate it and still show the earlier shape. A server that needs a sign-in gives the reason 'needs sign-in: sign in under Connections in Settings (the first time, run "connections login gmail")' (section 3.4): a sign-in signed out from the page signs in there again. |
