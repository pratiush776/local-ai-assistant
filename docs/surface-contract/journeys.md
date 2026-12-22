# The handoff's journeys, answered one by one

The handoff ([`FRONTEND_PRODUCT_HANDOFF.md`](../../FRONTEND_PRODUCT_HANDOFF.md)) asked:
"For each journey touched, give the frontend one replayable conversation, the visible
result, what survived reload, and any limitation that changes the promise we can make on
screen or aloud."

This file does that for every journey in it, touched or not, so the frontend knows which
ones it can build now. The marks (**Works**, **Planned**, **Not yet**) and the
limit numbers (L1 to L22) are those of the [contract](README.md). The replays are the files
in [`examples/`](examples/): real event streams of the turn loop on the demo persona's data
with the date pinned to 15 May 2024, and beside each the thread as a surface reads it back
afterwards (`*.thread.json`: "what survived reload").

## Where each journey stands

| Journey | Build the screen now? | In one line |
|---|---|---|
| Chat, calculate, search the web | **Yes** | Works end to end. |
| Continue a conversation | **Yes**, except re-joining live text | New chat, reload during a decision and reopening after a restart work. Re-joining a turn that is still streaming is planned. |
| Review an approval | **Yes** | The decision card, taken once, surviving restarts: works. |
| Manage reminders | **Partly** | Add with a time of day, list by day or range, change, mark done and delete, each write with approval; a correction before deciding is tied to the proposal it replaces (example `12`). No alert at the time, no time zone. |
| Review a suggestion; receive a morning brief | **Yes, against section 6.3** | Inbox conversations, on the turn loop since 1 December. A suggestion is an Inbox ask (today a People harvest ask); nothing is suggested from mail: the brief lists the unread mail. |
| Read and reply to email | **Partly** | Demo mailbox, read in two steps: previews, then one email by its id; a reply is a draft the user sends themselves; drafts can be listed, revised and deleted. |
| Manage a calendar | **Partly** | Read by day, range or title; add, move and cancel with approval, each event named by its number. No invitations, no participants on an existing event. |
| Attach, search, compare | **Partly** | A file can be added and searched. It is not tied to the question; no open, next passage or compare. |
| Verify an answer | **Not yet as asked** | Sources are live only and list what was looked at. |
| Review a revised file | **Partly** | A look-alike upload is held for a choice (keep both, replace, cancel). No "what changed". |
| Remember a preference | **Not yet as asked** | Memory is written hours later, with no confirmation. The memory list is real. |
| Keep a directory of people | **Yes, backend; the view is the frontend's** | Directory, profiles, notes with history, free-text links, one approved write path. Built and test-pinned (section 6.6); no HTTP for it yet, and no wider untrusted directory. |
| Learn about people from chats | **Yes, against section 6.6** | A fact about a curated contact is saved silently only under a strict same-message rule, else an Inbox ask that shows its source, else kept as memory. Every silent save is in the next brief. |
| Ask Claude | **Yes, untested live** | Explicit, per message; what is sent is fixed and small. |
| Voice on the Mac | **Yes** | The app listens and speaks, and stops when spoken to ([`web/API.md`](../../web/API.md), Voice and Settings). |

---

## The first walkthrough

### Step 1. Drop a revised travel policy and ask about it

*Asked:* the assistant answers from the attachment and names it; while reading takes time
it shows which file it is waiting for; a parsing failure can be retried.

*Today:*

- The file is stored and queued; a worker reads it in the background, with a stage and a
  count; a failure is kept with its error and can be retried. **Works.**
- **With an older policy already in the library, the revised one is held**: it resembles an
  existing document, so it is not searchable until the user chooses keep both, replace or
  cancel. **Works**, and it changes this walkthrough: until that choice, a question about
  "this version" is answered from the old policy, the only one the search can see.
- The turn does not know a file was just dropped and does not wait for it. **Not yet**
  (L9).

*What the screen can promise now:* show the file's own state beside the composer
(reading, ready, **needs your choice: looks like "Travel policy 2025"**, failed with
Retry), and hold the question until the file is ready, or say plainly that the answer comes
from the library as it is now. Do not write "answering from this file".

*Replay:* none for the file part (no file tool takes part in a turn). The search itself:
`03-answer-with-sources`.

*To make it work as asked* (W6): a turn takes a list of attached documents; the loop waits
for them (or says which one it is waiting for) and searches them first; a held file asks
its question in the conversation.

### Step 2. "What does the next paragraph say?", then come back tomorrow

*Asked:* open the cited passage; a new chat and a day later the original answer still opens
that passage, from the version used; an unavailable original is marked.

*Today:* **Not yet.** There is no tool that reads on from a passage (L10). Sources are sent
with the live answer and not stored, so the reopened answer has none (L6). A source names a
document or a page, not the place in it or the version (L8).

*What the screen can promise now:* sources under a fresh answer, captioned as what was
looked at; nothing about tomorrow.

*Replay:* `03-answer-with-sources` (ten sources for an answer that used one file: L7), and
its `.thread.json`, which has the text and no sources.

### Step 3. "Remind me Thursday at four", corrected to five, approved once

*Asked:* one reminder for five in the user's time zone after reopening; its status says
whether a notification will arrive; a timed delivery is actually received.

*Today:*

- The request becomes a decision card for `add_reminder` with a text, a day and the time
  of day ("16:00"); the card's `preview` gives the weekday the date falls on
  ("2024-05-16 (Thursday) at 16:00"). **Works.**
- Correcting before approving: the new message cancels the open question, and the assistant
  proposes again with only the time changed. The new card carries what differs from the
  one it replaces (`replaces`: "time 16:00 → 17:00"), worked out by the backend from the
  two requests. Approving once writes once, whatever is clicked twice. After a reload or
  a restart the card, and later the outcome, are still there. **Works:** in 18 runs of
  this exact case 17 ended with one reminder at five; in the other the new proposal kept
  four, and its card said that nothing had changed (L20).
- Changing it later ("move it to Friday at ten", "make it 5pm", "I've done it") is a
  decision card for `update_reminder` that shows the reminder as it is; the result says
  what changed ("time 16:00 → 17:00"). **Works** (3 of 3 runs each).
- Nothing rings at five, and there is no time zone. **Not yet** (L4, L19).

*What the screen can promise now:* "Reminder set for Thursday 16 May at 17:00" with the
text as written. Not "I'll remind you at five".

*Replay:* `04a-write-waits-for-approval` → `04b-write-approved` (and `04a….thread.json`:
the card as it is read back after a reload); `05a` → `05b` for a decline.

**The walkthrough itself, recorded**: `12a-reminder-asked` →
`12b-corrected-before-deciding` → `12c-approved-once`, on the code of 1 December
evening. Before that day "at four" was in neither proposal, the correction moved the
date, and the closing sentence said "at four" all the same.

*Still to make it work as asked* (W7): a time zone; an alert that is really delivered,
with its state readable.

---

## The journeys

### Attach, search, compare

| | |
|---|---|
| Works | Add a file; its reading state; retry; search the library; a slower search through everything. |
| Not yet | The file kept attached to the question; open a named document; adjacent passages; compare two versions (L9, L10). |
| Promise now | "Added to your library", its state, and library-wide answers. |
| Survives reload | The library and every file's state. Nothing ties a file to a message. |
| Replay | `03-answer-with-sources` |

### Verify an answer

| | |
|---|---|
| Works | A live list of sources with a readable name, the kind (document, conversation, memory, web), an excerpt, and a handle to open (a document id or a URL). The answer's text cites `[source]` tags or URLs when the model follows its instruction. |
| Not yet | Sources kept with the answer (L6); only the sources the answer used, without duplicates (L7); the passage and the version (L8); "this is related, not an answer" as a state. |
| Promise now | "Looked at:" under a fresh answer. |
| Survives reload | The answer's text. Not its sources. |
| Replay | `03-answer-with-sources`, `07-web-lookup` |

### Review a revised file

| | |
|---|---|
| Works | An upload that resembles one or more documents is held, with which ones and how similar. Three choices: keep both; replace (the matched document keeps its identity and gets the new content, other copies it matched are superseded); cancel. |
| Not yet | "What changed" with an excerpt from each version; replacing one of two matches and keeping the other; telling the conversation when the replacement is searchable. |
| Promise now | "This looks like *name*. Keep both, replace it, or cancel?" |
| Survives reload | The held upload and the open choice. |
| Replay | none (not part of a turn) |

### Continue a conversation

| | |
|---|---|
| Works | One call opens a fresh thread: every "New chat" control uses it. A turn belongs to the thread it was sent in; switching threads can not move it. A reload during a decision and a reopening after a restart return the same conversation, the same card, and afterwards the outcome. A decision is taken once. |
| Planned | Joining a turn that is still streaming again after a reload or a tab switch (contract section 7.4). Until then the text reappears when the turn ends (L15). |
| Promise now | "Your conversation is where you left it", including an open decision. |
| Survives reload | Everything that was shown, and the open decision. |
| Replay | `04a….thread.json` (a card read back), `09-stopped-by-the-user` and `10-next-message-after-a-stop` (a stopped turn keeps its text, and the next message is answered) |

### Remember a preference

| | |
|---|---|
| Works | Memories exist, are listed with their text and date (and the chat message each came from, when its trace is still there), and can be edited and forgotten. A chat turn finds them by search. |
| Not yet | Saving on request with a confirmation; using it in a fresh thread at once; "actually, afternoons" updating that memory; an always-present profile (L11). Today the sentence is answered conversationally, and a memory may be written hours later. |
| Promise now | The memory page. No "Saved" on a chat request. |
| Survives reload | The memory list. |
| Replay | none |

### Manage reminders

| | |
|---|---|
| Works | List what is not done, one day, a range, or what is done; add (text, day, optional time of day); change one (day, time, text, done); delete one. Each write has a decision card: a new one shows the weekday its date falls on, a change shows the reminder as it is. A date or a time that can not be read is answered in a plain sentence and no card appears. In the test conversations: 48 of 48 runs right (12 of 48 before 1 December). |
| Not yet | An alert at its time; a time zone (L4, L19). A correction sent instead of a decision is right in 17 of 18 runs, and the card says what it changed (L20). Two-part requests are not guaranteed (L12). |
| Promise now | "Reminder set for *day* at *time*", "changed", "marked done", "deleted". A dated list item, never a scheduled notification. |
| Survives reload | The reminder, the card, the outcome. |
| Replay | `04a` → `04b`, `05a` → `05b`, `11a-two-requests-in-one-message` → `11b-two-requests-approved`, `12a-reminder-asked` → `12b-corrected-before-deciding` → `12c-approved-once` |

### Manage a calendar

| | |
|---|---|
| Works | Events on a day or over a range of up to 31 days, each with its number; find an event by a word of its title; add an entry; create an event with participants; move or change one (day, time, length, title) and cancel one, by its number, each with a decision card that shows the event as it is and how many people are on it. All on demo data plus the user's own added entries. |
| Not yet | Old and new time with a time zone; invitations (participants are stored, nothing is delivered) (L5, L19). An event's note is read as the user's own text, also when somebody else wrote it. |
| Promise now | "Added to your calendar (local)", "moved", "cancelled". No invitation wording. |
| Survives reload | The entry, the card, the outcome. |
| Replay | `02-lookup-calendar` |

### Read and reply to email

| | |
|---|---|
| Works | Search and unread give a preview of each email (its id, the sender, subject and first lines); one email is opened by that id for its full text. The results are JSON. The demo mailbox is served by a stand-in for Google's Gmail server, a local process (contract section 3.4). A reply is written as a **draft** with no card — the assistant never sends. Drafts can be listed, revised and deleted; deleting one (or changing one in a turn that read outside text) shows a card, and the card after reading mail carries the outside-text warning. A draft left untouched for two weeks is asked about once in the Inbox. A read-only Drafts tab shows each draft in full to read and copy. |
| Not yet | A real mailbox (a Gmail account, connected through the same door); sending; reply threading (L1, L2). |
| Promise now | "Draft saved, not sent" — the user copies the draft into their own mail client. Drafts are on the Drafts tab. Label the mailbox as demo data. |
| Survives reload | The drafts; and a card and its outcome. |
| Replay | `06a-reading-mail` → `06b-reply-saved-as-draft` → `06c-delete-draft-waits-for-approval` → `06d-delete-draft-approved` (recorded again on 2026-12-03 with the two-step reading; `06b` writes its reply from a preview, and no recording yet shows an email being opened) |

### Review a suggestion or approval

| | |
|---|---|
| Works | The decision itself (contract section 3.3). |
| Works | A suggestion is an Inbox ask, an Inbox conversation paused on the write it proposes. Today that is a People harvest ask: where the fact came from (`about`: the conversation and the user's own sentence) beside the note it wants to add; each decision listed with what actually happened, including "approved, result unknown" after an interruption; the conversation is deleted 30 days after its last activity. |
| Not yet | Suggestions from mail: nothing proposes a reminder from an email. The morning brief lists the unread mail, and the user asks from there. |
| Promise now | Build against contract section 6.3, and show the ask's origin (`about.evidence`, the user's own sentence) beside the card. |
| Survives reload | The ask, the decision, the outcome. |
| Replay | `16a-inbox-with-a-people-ask-waiting`. The decision is the ordinary card (`04a` → `04b`); the Inbox's own after-decision example is recorded with the mail work that follows. |

### Receive a morning brief

| | |
|---|---|
| Works | The brief is an Inbox conversation. Calendar, reminders and unread mail are read by the job itself, the unread mail as previews (sender, subject, first lines: the brief can not open an email); a read that failed is given to the model as an error and the brief says "Couldn't check." for that part; "Run now" leaves the daily schedule in place. |
| Planned | The Inbox item lists each of the three reads with its own success or failure (A5), so "nothing due" can be shown only beside a read that worked. The next run time and "the app must stay open" from `GET /v0/jobs`. |
| Not yet | A brief missed because the Mac was asleep is not made up later (L13; proposed as A11). |
| History | The brief was not delivered on 29 and 30 November and 1 December: on the old loop the model wrote it without reading anything, and the guard withheld it. That is the reason for the rebuild. |
| Rehearsed | On the demo data with the real model, the rebuilt brief was written from its three reads five times out of five, in 5 to 9 s, with the day's schedule right every time. The one unread email from a real person was listed under "Needs your attention" in two of the five: that section is the model's judgement, not a guarantee. On 1 December it also ran once in the real app, from its three reads, the first brief delivered since 28 November. |
| Replay | `14a-inbox-brief-run`, `14b-inbox-with-the-brief` |

### Keep a directory of people

| | |
|---|---|
| Works | A paged directory (names in order, each with its labels and how many addresses and notes) and a full profile: every name and label, every address or number with a confirmed flag, notes newest-first with their history, and free-text links read from both ends in their stored words. One approved write path adds or removes a detail, renames, or links two people; a note correction keeps the old text; adding a contact or an address is a decision whose card says it changes who is trusted. Removing a contact clears their card, notes, addresses, links and any pending ask about them. |
| Not yet | The view itself (the frontend's to build) and any of it over HTTP (section 7 does not serve People). A wider directory searched but not trusted (Gmail connected). |
| Promise now | A real, editable people list and profile, built against section 6.6. "Removed from People" — not "forgotten everywhere": a past conversation that named them is still searchable. |
| Survives reload | Everything; it is all stored. |
| Replay | A directory read or an edit is a tool call inside a chat turn, not a standalone stream; the approval shape is the ordinary decision card (`04a`/`04b`). A harvest ask waiting in the Inbox is `16a-inbox-with-a-people-ask-waiting`. |

### Learn about people from conversations

| | |
|---|---|
| Works | A fact about a person in a filed conversation is **saved silently** only when the conversation read no outside text, its exact sentence is in one of the user's own messages, the subject is exactly one curated person by whole name, and that person's confirmed address is in that same message; **otherwise asked** in the Inbox when the person is curated, with its origin (the conversation and the user's sentence) on the card; **otherwise kept as memory**, with no contact created or changed. Every silent save is in the next brief's "What I learned". |
| Not yet | A fact the conversation framed around the user, not the person, stays in memory and does not reach the card (L22). The wider untrusted directory. |
| Promise now | Build the ask against section 6.3 — `about` carries the conversation (`source_thread`) and the user's sentence (`evidence`), with `tainted` when the source read outside text. Show "What I learned" in the brief exactly as given; it is where a wrong silent save is caught. |
| Survives reload | The ask, its decision and outcome; a silent save as a People note. |
| Replay | `16a-inbox-with-a-people-ask-waiting`: a harvest ask waiting, with its `about`. Still to record: the ask after its decision (with the mail work that follows) and a brief whose fourth section lists a silent save; until then build the brief against `14`. |

### Chat, calculate, search the web, or ask Claude

| | |
|---|---|
| Works | A casual question is answered directly (the model sometimes searches the library first: about one plain turn in four uses a tool it did not need). Arithmetic and date sums use exact tools. A public fact is searched on the web and the page's URL comes back as a source. The paid model answers one message when asked, with a fixed, small payload (contract section 6.4). |
| Not yet | A file or tools for the paid model: it gets neither. |
| Promise now | All of it; mark a paid answer; say what is sent before the first one. |
| Survives reload | The conversation, including which model wrote a paid answer (in the record; returned with the thread once A2 is built). |
| Replay | `01-plain-answer`, `08-exact-calculation`, `07-web-lookup`, `00-first-message-nothing-read-ahead` (what a first message costs when nothing was read ahead) |

---

## Voice on the Mac

Nothing listens and nothing speaks yet (L18). What the loop already gives a voice surface,
and what it still needs:

| The handoff asks | Today |
|---|---|
| Interrupt with "Actually, five": playback stops promptly. | Stop ends the turn; the stream's last event is `done`, and nothing follows it, so a late look-up can not speak over the correction. **Works.** How fast the model stops is not measured yet (L16); the surface should stop its own audio at once and not wait for `done`. |
| Keep what the listener actually heard for the next turn. | The record keeps what was **sent** to the surface before the stop. Audio lags text, so what was heard is less than what was sent. A voice surface has to report how far playback got, and the record has to take that. **Not yet**; it needs one new call. |
| Read back the corrected commitment, ask for approval, one outcome across a restart. | The card and "taken once" are the same as in text. **Works.** A spoken yes is the surface's to verify. |
| First progress signal, first useful audio and the answer measured separately; 0.7 s and 1.5 s; 300 ms to cancel. | The measuring kit reports the first signal and the first answer word separately for text (0.8 s and 1.9 s; 1.2 s and 2.8 s). Audio is not measured. |
| A short answer with the source on screen. | In front of every message the model is told whether it was spoken or typed, and it answers a spoken one in one or two short sentences, without lists or formatting. **Works.** |

Run the scenario in text first, as the handoff says: every step except the reminder's time
of day can be driven today.
