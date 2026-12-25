// A stand-in for the backend of web/API.md, for development and the browser tests.
// Node only, no dependency. Chats live in memory and start with a few examples. Turns are
// scripted and paced like the real thing (first sign after about 0.8 s, then about 35
// words a second). The message picks the script:
//   "electricity"  reads the mail, then asks to delete a reminder (with a warning)
//   "remind"       adds the reminder "Submit the receipt" on Thursday at 4:00 PM, at once:
//                  its `change` and `changed`, then one line. In a chat with an email or a
//                  web page in view (one of its scripts read or showed one, `readsOthers`)
//                  it asks first, as do the next three, and a yes adds it
//   "five"         the same at 5:00 PM; while the reminder question waits, this corrects it
//                  (`replaces`, and `was` "4:00 PM")
//   "delete reminder 2"  deletes the reminder at position 2 of the Reminders list the
//                  message's `screen` carries; where it asks, its card has the warning and
//                  binds that reminder (`refs`), so `GET /v0/waiting` lists it meanwhile
//   "mark reminder 2 done"  the same, marking that reminder done
//   "no, I meant reminder 2"  right after a turn that deleted one reminder, or marked one
//                  done, at once: that one comes back first (`undone`), then the same is
//                  done to reminder 2; after any other, a short answer
//   "undo that"    (or "take it back") puts back the changes of the last turn that has any
//                  to put back, the newest first: an `undone` and a `changed` for each,
//                  then the lines; "undo the last one", the newest alone. The receipt's
//                  button does the same for one change (`…/changes/{request_id}/undo`)
//   "open the second one"  (or "open email 2", first to tenth) opens the email at that
//                  position of the Mail list the `screen` carries: a `show` of that list
//                  with the email open, then one line
//                  For every row named by its position, a message whose `screen` is `null`
//                  (a page with nothing open) makes the assistant ask which list is meant,
//                  naming the chat's last list; a message with no `screen` key (Terminal, a
//                  harness) is read against that last list, and asks only when the chat has
//                  none; a screen of another app, or no row at that position, makes it say so.
//   "go back", "close it", "go to unread"  move the island (the `screen` tool) on the app
//                  the message's `screen` has open: back from the open email to its list (a
//                  `show` of that list, nothing open), closed (the `show` `{"app": null,
//                  "open": null}`, no part), or a tab's first batch; then one line. With
//                  nothing open, nothing back to, or no such tab, it says so. A tab is
//                  named loosely, as the backend names it ("go to unread tabs").
//   "open the clock", "open mail", "show me my reminders app"  open that app (the
//                  `screen` tool's open), whatever is on the screen: a `show` of its
//                  first tab's first batch (Clock: its own list), then one line
//   "open my calendar on the day after tomorrow"  a day with nothing on: a `show` of
//                  that day's list, empty, then the model's line saying so
//   "still open"   shows every reminder not done, a list that is neither a tab nor a
//                  search (a `show`), then one line
//   "reminders"    shows today's reminders (a `show`), then one line
//   "calendar"     a look-up (tool_call, tool_result), then the answer
//   "tides"        two steps, a web search done and a page that could not be read, then
//                  the answer: the turn's trail holds both, the second with its cross.
//                  Each step is named (`naming`) while its request is written
//   "hike"         three look-ups, then an answer that cites two of what it read ([S7],
//                  [S12], the model's tags) and its `sources` before `done`: Mark's email
//                  (Mail) and Garden plan.md (Knowledge), cited, then trails.example.org,
//                  read and not cited
//   "ferry"        a web search, then an answer that cites nothing, and its `sources`
//                  before `done`: the two pages it read, neither cited
//   "what's on"    shows today's events and reminders, or tomorrow's when the message says "tomorrow",
//                  or the next 30 days' (a long list, no tab) when it says "month", then
//                  one line
//   "time is it"   shows the Clock, then one line
//   "email"        shows the five latest emails, then one line
//   "inbox"        shows the five latest emails, then sums them up; with "then the
//                  clock", goes on to open the Clock instead, then one line
//   "draw …"       (a message that starts with "draw") says what the model says first
//                  ("Sure, I'll draw that for you."), then asks, as the backend does: a
//                  card of kind "picture" with the prompt (the rest of the message), size
//                  Medium and quality Normal. A yes sets the picture to be made and says
//                  nothing: the `job` event, then `done`. The job waits 2.5 s, then
//                  works through 9 steps, 0.7 s each, and is done with a small square
//                  picture, which the turn's `reply_attachments` then hold. "hold" in
//                  the message stops it once 4 of its 9 steps are finished (drawing step
//                  5) until it is cancelled; "fail" makes it fail as its third step
//                  ends. "paint …" is the same with no words of the model's: Splash
//                  says it wrote a prompt ("I wrote a prompt for your picture. Have a
//                  look before I draw it.", always the first of the backend's few) before
//                  the card, as the backend does. Each chat
//                  has its own line of jobs (so a job held in one test never holds up
//                  another's): a second picture asked for in a chat waits behind the first,
//                  its `ahead` saying how many. `GET /v0/jobs/{id}` reads a job and
//                  `POST /v0/jobs/{id}/cancel` cancels it; an unknown id is a 404.
//   "video …"      (a message that starts with "video") has Splash say it wrote a
//                  prompt ("I wrote a prompt for your video. Have a look before I make
//                  it."), the model writing no words, then asks: a card of kind
//                  "video" with the prompt (the message, built out long) and its length
//                  ("8 seconds" in the message, at the nearest of 4, 8, 15 and 30; else
//                  15). A yes sets the video to be made and says nothing: the `job` event,
//                  then `done`. It waits in its chat's line, like a picture; while it works
//                  Splash is away (status `away`; a message, an answer, a hand change or a
//                  model switch is refused with 409 `away`). Each 4-second piece is read,
//                  drawn (8 steps), sharpened (3) and given its sound, about 2.1 s a piece,
//                  then the pieces are joined and it is done with a video file (MP4 bytes
//                  that play nothing). "hold" stops it at piece 2's first step until it is
//                  cancelled; "fail" fails it once 5 steps are finished.
//   "policy"       a long Markdown answer with a list
//   "slow"         a long stream, to stop or reload into
//   "cut"          ends cut_off
//   "fail"         ends model_error, with no text
//   "wake"         the model is waking: status says so and the first sign takes 3 s
//   otherwise      a short answer
// The apps' data is one store for every chat, as the backend's is: the mailbox, the
// reminders, the calendar and Knowledge (people, memories and files, every name invented),
// each item with a stable id. The page reads it by reference (`GET /v0/apps`,
// `/v0/apps/{app}/items`, `/v0/apps/{mail,knowledge}/items/{id}`), in batches of 25
// rows (Clock: all, at most 20) with an opaque cursor; a batch after the first takes a
// short wait. Long lists: Mail's search for "subscribed" (240 older emails) or for "Garden
// Weekly" (30), Mail's Unread tab, Reminders' Later tab (45), and Calendar's next 30 days
// (more than 50, only through "what's on … month"), which lists the events and the
// reminders not done in the order of the day. A search for "policy" finds a long email; one
// for "unreachable" fails as Gmail not reached (502). While Gmail is not connected
// (`connections/gmail/signout`), Mail's reads are refused (409 `not_connected`). A reminder
// is ticked done or not done by hand (`…/act`): the store changes at once (every chat sees
// it), and the chat named by `thread_id` gets its quiet line as the last part of its latest
// turn. Knowledge's list (40 memories, 5 people, 5 files; two files being read, one of
// unknown size) is searched in its words; a memory is corrected or erased by hand, the
// same way, and `actOnKnowledge` lists the words that make a correction refused. Its
// Spaces tab holds Health (Dr. Okoye, three memories and 10K plan.pdf: five things, as the
// board of Knowledge's pages has it), Moving house (Lease 2026.pdf and one memory) and Old
// flat (archived, one memory), searched in their names and what they are for; a space is
// made by hand (`POST /v0/apps/knowledge/spaces`, `makeSpace`), edited, archived, brought
// back or deleted (`changeSpace`), a memory, a person or a file is filed into one or taken
// out (`fileIn`), several are added to one at once (`addToSpace`), and the spaces a thing
// is in are set at once (`placeIn`), each listing its refusals. A file's text
// (`…/items/{id}/text`) and its bytes (`…/original`) are read for the page. A file is
// added by hand (`POST /v0/apps/knowledge/files`, `addKnowledgeFile`): it goes through the
// four stages of its reading in about five seconds, then is ready; its refusals are
// scripted there. Mail's Drafts tab lists three drafts (one a reply to an email the copy
// holds, one to an email it does not), read while Gmail is not connected too; the email a
// reply answers shows it at its end, and its row says so (`draft`); a draft is
// edited or deleted by hand, and `actOnDraft` lists its refusals; so is a reminder, in its
// row, on Reminders or on Calendar, and `actOnReminder` lists its refusals, and an event, and
// `actOnEvent` lists its refusals. A message
// may carry what is on the person's screen (`screen`); it is checked (422 `screen`), its
// unknown refs dropped, and kept as the chat's latest list (Knowledge's is read as nothing
// open, and not kept).
// A turn outlives its reader: it can be joined (events?after=n) and stopped. A message sent
// `open` is taken back (`…/take-back`) until its answer asks or changes something. A question is
// answered through its decisions call, and asked aloud again (`…/speech`, silence): a yes
// makes the change (a second), then the
// assistant says it is done; a no says it will not. A message sent while a question waits
// answers it (`left`), and a correction marks it `replaced`.
// A chat is listed once the person has sent a message in it. After its first answer it is
// named (for about two seconds; the name is the first three words of its first message,
// so a chat keeps the start of its title). A chat is saved to memory and deleted by the
// tables of web/API.md; saving one (on its own or before deleting it) takes about three
// seconds, and fails for a chat whose title holds "stubborn", which is then kept as it was.
// A picture is uploaded to a chat (`POST …/attachments`: JPEG, PNG or WebP bytes of at most
// 5 MB, else 415 or 413) and read back from it (`GET …/attachments/{id}`); a message carries
// up to four by id, and may then have no text (a chat begun so is titled "[picture]"); the
// same id twice is refused. A message with pictures whose words hold "unseen" is answered as
// by a model that sees none: it ends `unsupported` with one ending delta, the sentence,
// which the chat keeps as the turn's `ending` (its parts stay empty).
// Its spoken replies and voice are kept (`/v0/settings`).
// Voice is off (`/v0/voice` is not served: a test that wants it on stands it in), but the
// sample line of Settings is spoken (`/v0/voice/preview`: about 2.4 s of silence), and so
// is the answer of a message sent with `speak` (`/v0/threads/{id}/speech`: a piece of
// silence for each message's words, `VOICE_READY_MS` after them, or `VOICE_LATE_MS` for a
// message that says "late voice"). Of the
// features (`/v0/features`), voice is not installed and pictures are installed and switched
// on; switched off, a "draw …" or "paint …" message ends with the stand-in's sentence (`PICTURES_OFF`)
// and makes no picture. A switch is refused as busy while any turn runs or any chat is being
// saved or deleted. Of its
// connections (`CONNECTIONS`) Gmail is connected, Google Calendar signed out, Google Drive
// not set up, and Google Contacts connected with less than it asks for (its "Allow"). A
// sign-in runs for about 3 s, then is connected with all it asks for; it can be opened
// again or cancelled meanwhile (a cancel gives back the state from before); a sign-out is
// at once. Google Drive's first sign-in takes a client (`{"client_id", "client_secret"}`),
// as one signed out may, and keeps it: cancelled, it is signed out. The client is kept
// nowhere here.
// It has a personal profile (`/v0/profile`) with no name, which nobody has talked to yet.
// What the person says about themselves is noted about a second after the answer (`told`):
// "I want to …", "I'm …", "I got …" each give a note, "I should … some day" one of what is
// still open, "call me …" the name, "forget that" (or "forget both") takes the newest note
// (or two) out, and "that's done" the newest one still open. The turn says so (`noted`) and
// `…/unnote` takes it back; `GET /v0/owner` lists the notes, and `POST /v0/owner/{id}` takes
// one out (`forget`), ticks one still open off (`done`) and puts it back (`undone`).
// The first meeting (`/v0/meeting`) is a chat like any other, answered by the same scripts
// and noted in the same way; its lines are the notes from it. A first message of up to three
// words after "What should I call you?" is the name. From the second message on, "good
// night" or "bye" in it ends the talk with its answer. Its first line is read aloud as
// silence.
// `POST /__reset` (the browser tests', before each test; not in web/API.md) puts all of it
// back as it starts.

import { createHash, randomUUID } from 'node:crypto'
import { createServer } from 'node:http'
import { fileURLToPath } from 'node:url'
import { crc32, deflateSync } from 'node:zlib'

const FIRST_SIGN_MS = 800
const WAKE_MS = 3000
const WORD_MS = 1000 / 35
const LOOKUP_MS = 1200
/** How long a request is written after its tool is named. */
const ASKING_MS = 600
/** How long the model reads a step's result before it writes. */
const READING_MS = 300
const JOINABLE_AFTER_END_MS = 60_000
const QUIET_MS = 10_000
const LIST_LIMIT = 100
const NAMING_MS = 2000
/** How long the next batch of a list takes. */
const MORE_MS = 400
/** A list's first batch, and each one after it. */
const BATCH = 25
/** The most rows Clock lists, all in one batch. */
const CLOCK_MOST = 20
/** The most rows a message's `screen` carries. */
const SCREEN_MOST = 20
const SAVING_MS = 3000
const WINDOW_TOKENS = 20480
/** What every chat begins with (the instructions and the tools), in tokens. */
const START_TOKENS = 2600
/** Older turns are folded into a summary once a chat has more turns than this. */
const TURNS_BEFORE_SUMMARY = 4

const CALENDAR_ANSWER =
  'Saturday is mostly open. You have the hike with Mark at **8:00 am** at the island trailhead, and nothing else until dinner with Maya at 7:30 pm.'

const POLICY_ANSWER = `Three things changed between the old policy and the new one.

- **Meals.** The daily allowance now depends on the city you travel to, replacing the single flat rate.
- **Booking.** Flights and hotels must be booked through the company portal.
- **Receipts.** You upload them with the expense claim. Paper copies are no longer accepted.

Everything else, including who approves a trip, reads the same in both versions.`

const SLOW_ANSWER = Array.from(
  { length: 8 },
  (_, i) =>
    `Part ${i + 1}. This is a long answer written slowly, so there is time to stop it or to reload the page while it is still being written. Each part says which part it is, so a doubled part would be easy to see on the screen and in a test.`,
).join('\n\n')

const CUT_ANSWER =
  'The last change on the list is about how receipts are handled once a trip is over, and it starts with the'

const SHORT_ANSWER = 'Here is a short answer from the stand-in backend. Nothing was looked up.'
const TIDES_ANSWER = 'High tide is at 4:12 PM. The tide table page could not be read, so that time is from the search.'
/** The answer that marks its sources by their tags, the model's numbers 7 and 12, which the page shows as 1 and 2. */
const HIKE_ANSWER =
  'Mark suggests meeting at 8:00 on Saturday at the island trailhead [S7]. Back by lunch leaves the afternoon for the roses, which go in the sunny bed by the fence [S12].'

/**
 * What the hike turn read: the ones its answer cites first, in the order it first marks
 * them (Mark's email, then the garden plan), then a web page it read and did not cite.
 */
function hikeSources() {
  const email = MAIL[0]
  return [
    {
      n: 7,
      kind: 'mail',
      name: "Mark's email",
      detail: email.subject,
      text: email.messages[0].text,
      ref: { kind: 'mail', id: email.id },
      url: null,
      cited: true,
    },
    {
      n: 12,
      kind: 'file',
      name: 'Garden plan.md',
      detail: null,
      text: 'The climbing roses go in the sunny bed by the fence.',
      ref: { kind: 'file', id: 'file-garden' },
      url: null,
      cited: true,
    },
    {
      n: 13,
      kind: 'web',
      name: 'trails.example.org',
      detail: 'Island trail conditions',
      text: 'Island trail conditions — The island trail is open from the trailhead to the lookout.',
      ref: null,
      url: 'https://trails.example.org/island',
      cited: false,
    },
  ]
}

/** An answer that cites none of what its turn read. */
const FERRY_ANSWER = 'The first ferry to the island leaves at 6:40 AM, and the last one back is at 9:15 PM.'

/** What the ferry turn read: two web pages, neither cited. */
const ferrySources = () => [
  {
    n: 1,
    kind: 'web',
    name: 'ferries.example.com',
    detail: 'Island ferry timetable',
    text: 'Island ferry timetable — First sailing 6:40 AM, last return 9:15 PM.',
    ref: null,
    url: 'https://ferries.example.com/island',
    cited: false,
  },
  {
    n: 2,
    kind: 'web',
    name: 'harbor.example.org',
    detail: 'Harbor news',
    text: 'Harbor news — Winter sailings run daily.',
    ref: null,
    url: 'https://harbor.example.org/news',
    cited: false,
  },
]
/** Said after the latest emails were shown, in the line's place: it says more than the line. */
const INBOX_SUMMARY =
  'Two of the five are from Maya about Saturday, and the one from the bank asks you to confirm a payment by Friday.'

/** A picture job: its steps, and the stand-in's pace through them. */
const JOB_STEPS = 9
/** How long a job first in line waits before it starts working. */
const JOB_WAIT_MS = 2500
const JOB_STEP_MS = 700
/** Where a job asked to "hold" stays, and where one asked to "fail" fails. */
const JOB_HOLD_STEP = 4
const JOB_FAIL_STEP = 3
const JOB_ERROR = 'The picture engine stopped before the picture was finished.'
/** What the model says as it asks for a picture, before its card. */
const PICTURE_SAID = "Sure, I'll draw that for you."
/** What Splash says before the card of a picture the model asked for with no words. */
const PICTURE_PROMPT_SAID = 'I wrote a prompt for your picture. Have a look before I draw it.'
/** What Splash says before the card of a video the model asked for with no words. */
const VIDEO_PROMPT_SAID = 'I wrote a prompt for your video. Have a look before I make it.'
/** What a turn that asks for a picture says while pictures are switched off. */
const PICTURES_OFF = 'Pictures are off. You can turn them on in Settings, under Pictures.'
/** The side of the pictures the stand-in makes, in pixels: they are square. */
const PICTURE_SIDE = 256

/** The lengths a video may be, in seconds, and the one taken when the message names none. */
const VIDEO_LENGTHS = [4, 8, 15, 30]
const VIDEO_LENGTH = 15
/** A video is made in pieces of this many seconds, each of 8 drawing and 3 sharpening steps. */
const PIECE_SECONDS = 4
const PIECE_STEPS = 11
/** The stand-in's pace through a video: each step, and each stage that has no steps. */
const VIDEO_STEP_MS = 120
const VIDEO_STAGE_MS = 400
/** Where a video asked to "hold" stays (piece 2's first step), and where one asked to "fail" fails. */
const VIDEO_HOLD_STEP = PIECE_STEPS
const VIDEO_FAIL_STEP = 5
const VIDEO_ERROR = 'The video could not be made.'
/** What the stand-in adds to the words of a video asked for: a prompt as long as a real one. */
const VIDEO_DETAIL =
  ', filmed as a slow, steady close-up with a shallow depth of field. Soft natural light, gentle colours and a little haze; the camera drifts a short way to the side as the scene moves. Sound: quiet ambience that fits the place, nothing louder than the scene itself.'
/** The first bytes of an MP4 file: what the stand-in keeps as a video it made (it plays nothing). */
const VIDEO_BYTES = Buffer.from([0, 0, 0, 24, 0x66, 0x74, 0x79, 0x70, 0x69, 0x73, 0x6f, 0x6d, 0, 0, 2, 0, 0x69, 0x73, 0x6f, 0x6d, 0x69, 0x73, 0x6f, 0x32])

/**
 * Older mail, read and unstarred, two a day back from November 9: newsletters and notices
 * from eight senders, 30 each. Each says why it came, so a search for "subscribed" lists
 * all 240 (past the ceiling), and a search for one sender lists 30.
 */
const ARCHIVE_SENDERS = [
  ['Garden Weekly <letters@gardenweekly.example>', 'What to plant this week'],
  ['Northwind Bank <news@northwind-bank.example>', 'Your saving tips'],
  ['City Library <events@citylibrary.example>', 'Events at the library'],
  ['Coastal Airlines <deals@coastal.example>', 'Fares from your airport'],
  ['Fitness Club <coach@fitclub.example>', 'Your training plan'],
  ['Bookshop Hollow <picks@bookshophollow.example>', 'Staff picks'],
  ['Neighbourhood Association <news@elmstreet.example>', 'Elm Street news'],
  ['Utility Co. <tips@utility.example>', 'Ways to use less energy'],
]
const ARCHIVE = Array.from({ length: 240 }, (_, k) => {
  const [sender, topic] = ARCHIVE_SENDERS[k % 8]
  const day = new Date(Date.UTC(2026, 10, 9 - Math.floor(k / 2)))
  const when = day.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' })
  const subject = `${topic}, no. ${30 - Math.floor(k / 8)}`
  return {
    sender,
    subject,
    when,
    starred: false,
    messages: [
      {
        who: sender.split(' <')[0],
        when: `${when}, 7:00 AM`,
        text: `${subject}.\n\nYou are getting this because you subscribed.`,
        unread: false,
      },
    ],
  }
})

/**
 * The mailbox, newest first, each a conversation with its messages newest first, each
 * message read or not. A sender is written as mail writes it: `Name <address>`, or only the
 * address; the sender, subject and date are the newest message's. Two are conversations:
 * the hiking trip (three messages, the newest unread) and the dinner (two); the rest are
 * single emails. The five newest are the All tab; the older ones (one of them a long email,
 * "The new travel policy, in full") are reached through the Unread tab, which then scrolls,
 * and a search; the oldest (`ARCHIVE`) through a search alone.
 */
const INBOX = [
  {
    sender: 'Mark Davies <mark.davies@example.com>',
    subject: 'Re: Hiking trip Saturday',
    when: '9:27 AM',
    starred: false,
    messages: [
      {
        who: 'Mark Davies',
        when: 'Today, 9:27 AM',
        text: 'Yes! How about 8:00 at the island trailhead?\n\nThe forecast looks clear. Map: https://maps.example.com/trailhead\n\nMark',
        unread: true,
      },
      {
        who: 'You',
        when: 'Yesterday, 8:15 PM',
        text: 'Still on for Saturday? What time should we meet?',
        unread: false,
      },
      {
        who: 'Mark Davies',
        when: 'Mon, 7:48 PM',
        text: 'Want to do the ridge loop on Saturday? It is about four hours, so we would be back by lunch.\n\nMark',
        unread: false,
      },
    ],
  },
  {
    sender: '"Sarah Chen" <sarah.chen@example.com>',
    subject: 'Dinner next week?',
    when: 'Yesterday',
    starred: true,
    messages: [
      {
        who: 'Sarah Chen',
        when: 'Yesterday, 6:02 PM',
        text: "Are you free Thursday? There's a new Thai place near the office.\n\nSarah",
        unread: true,
      },
      {
        who: 'You',
        when: 'Yesterday, 12:40 PM',
        text: 'We should have dinner soon. Which evening suits you next week?',
        unread: false,
      },
    ],
  },
  {
    sender: 'Amazon.com <shipment-tracking@amazon.example>',
    subject: 'Your order has shipped',
    when: 'Mon',
    starred: false,
    messages: [
      {
        who: 'Amazon',
        when: 'Mon, 11:40 AM',
        text: 'Your package is on its way and should arrive Wednesday.',
        unread: false,
      },
    ],
  },
  {
    sender: 'Amazon.com <shipment-tracking@amazon.example>',
    subject: 'Delivered: your package',
    when: 'Mon',
    starred: false,
    messages: [
      { who: 'Amazon', when: 'Mon, 4:12 PM', text: 'Your package was left at the front door.', unread: false },
    ],
  },
  {
    sender: 'billing@acme-accounting.example',
    subject: 'Invoice #4471 for November',
    when: 'Nov 28',
    starred: false,
    messages: [
      {
        who: 'Acme Accounting',
        when: 'Nov 28, 10:05 AM',
        text: 'Please find attached invoice #4471 for November.\nAmount due: $1,240.00 by December 15.',
        unread: true,
      },
    ],
  },
  {
    sender: 'People Team <people@northwind.example>',
    subject: 'The new travel policy, in full',
    when: 'Nov 27',
    starred: true,
    messages: [
      {
        who: 'People Team',
        when: 'Nov 27, 9:00 AM',
        text: [
          'Hi everyone,',
          'From January 1 the travel policy changes in three places: meals, booking and receipts. This email sets out the whole policy as it will stand, so you have one place to look it up. Nothing changes for trips that are already booked.',
          'Meals. The single flat daily rate goes. Instead, the daily allowance depends on the city you travel to, and the list of cities and their rates is on the intranet under Travel. Where a city is not on the list, the rate for the nearest listed city applies. The allowance covers breakfast, lunch and dinner, and drinks with a meal. It does not cover minibars or room service charges added to a hotel bill.',
          'Booking. Flights, trains and hotels are booked through the company portal, and nowhere else. The portal shows the fares that fit the policy first. If you need a fare outside the policy, for a reason such as a late change to a meeting, write the reason in the booking and your manager approves it there. Bookings made outside the portal are not refunded, except in an emergency on the road.',
          'Receipts. You upload your receipts with the expense claim, as a photo or a PDF. Paper copies are no longer accepted, and you no longer need to keep them once the claim is paid. A claim is made within 30 days of the end of the trip. Claims made later than that need a note from your manager.',
          'Who approves a trip stays the same: your manager for trips inside the country, and your manager and their director for trips abroad. Trips longer than two weeks also go to the People Team.',
          'Travel insurance stays with the company policy, which covers every trip booked through the portal. The insurance card is in the portal under My trips, and on the back of your company card.',
          'If anything here is unclear, reply to this email or come to the open session on December 12 at 3:00 PM in the large meeting room. We will walk through the portal and answer questions.',
          'Thank you,\nThe People Team',
        ].join('\n\n'),
        unread: true,
      },
    ],
  },
  ...[
    ['Maya Patel <maya.patel@example.com>', 'Pottery class on Saturday?', 'Nov 26', true],
    ['Northwind Bank <statements@northwind-bank.example>', 'Your November statement is ready', 'Nov 25', true],
    ['Dr. Lee’s office <frontdesk@lee-dental.example>', 'Appointment reminder: Thursday 3:30 PM', 'Nov 25', false],
    ['Tom Becker <tom.becker@example.com>', 'Photos from the lake', 'Nov 24', true],
    ['City Library <notices@citylibrary.example>', 'Two books are due next week', 'Nov 23', true],
    ['Priya Raman <priya.raman@example.com>', 'Notes from Tuesday’s review', 'Nov 22', true],
    ['Garden Supply Co. <orders@gardensupply.example>', 'Your compost order has shipped', 'Nov 21', false],
    ['Neighbourhood Association <hello@elmstreet.example>', 'Street clean-up on December 6', 'Nov 20', true],
    ['Alex Kim <alex.kim@example.com>', 'Re: Board game night', 'Nov 19', true],
    ['Utility Co. <billing@utility.example>', 'Your electricity bill for November', 'Nov 18', true],
    ['Sam Ortiz <sam.ortiz@example.com>', 'Lunch next Friday?', 'Nov 17', false],
    ['Coastal Airlines <trips@coastal.example>', 'Your trip to Lisbon: check-in opens soon', 'Nov 16', true],
    ['Jordan Lee <jordan.lee@example.com>', 'The recipe you asked for', 'Nov 15', true],
    ['Fitness Club <members@fitclub.example>', 'Holiday opening hours', 'Nov 14', false],
    ['Chris Nguyen <chris.nguyen@example.com>', 'Moving the 1:1 to Wednesday', 'Nov 13', true],
    ['Bookshop Hollow <news@bookshophollow.example>', 'Author evening next month', 'Nov 12', true],
    ['Elena Rossi <elena.rossi@example.com>', 'Thanks for the help!', 'Nov 11', false],
    ['Insurance Desk <policy@insure.example>', 'Your car insurance renews in January', 'Nov 10', true],
  ].map(([sender, subject, when, unread]) => ({
    sender,
    subject,
    when,
    starred: false,
    messages: [{ who: sender.split(' <')[0], when: `${when}, 8:30 AM`, text: `${subject}.`, unread }],
  })),
  ...ARCHIVE,
]

/**
 * The mailbox, each conversation with its id: sixteen hex digits, as Gmail's thread ids
 * are, fixed by its place in `INBOX`. A conversation is unread while any message in it is.
 */
const MAIL = INBOX.map((email, index) => ({
  id: `18c2${(0x4a9b7e01d55 - index * 0x1d3).toString(16).padStart(12, '0')}`,
  ...email,
  unread: email.messages.some((message) => message.unread),
}))

/**
 * A sender as a row gives it (the shapes, roadmap 09q): the name of `Name <address>`,
 * unquoted, or the address of a sender with no name.
 */
function senderName(sender) {
  const parts = /^(.*)<([^<>]*)>\s*$/.exec(sender)
  if (!parts) return sender.trim()
  return parts[1].trim().replace(/^"(.*)"$/, '$1').trim() || parts[2].trim()
}

/** The emails the All tab shows: the newest ones. */
const LATEST = 5

/** The tabs along the top of the Mail list, in order, with the words of each one's list. */
const MAIL_TABS = [
  { id: 'all', label: 'All', words: 'latest emails', keep: (_email, index) => index < LATEST },
  { id: 'unread', label: 'Unread', words: 'unread emails', keep: (email) => email.unread },
  { id: 'starred', label: 'Starred', words: 'starred emails', keep: (email) => email.starred },
  // The person's own drafts, read from the app's store, not from Gmail (`drafts`); the
  // assistant does not move to this tab (`own`), as the backend's screen tool does not.
  { id: 'drafts', label: 'Drafts', words: 'drafts', keep: null, own: true },
]

/** The tab of drafts. */
const DRAFTS_TAB = 'drafts'

/**
 * The drafts as the stand-in starts with them: their id (`draft-<n>`, as the backend's),
 * whom each is to, its subject and text, when it was last changed (`changed`, made as the
 * stand-in starts: the garden plan at noon yesterday on the Mac's clock, so its row says
 * "Yesterday" at any hour of the day), and, for a reply, the email it answers (`reply`, an
 * index into `MAIL`; one names an email the copy of the mailbox does not hold, `-1`, so its
 * subject is not known).
 */
const DRAFTS_AT_START = [
  {
    id: 'draft-3',
    to: 'mark.davies@example.com',
    subject: 'Re: Hiking trip Saturday',
    body: '8:00 at the trailhead works. I will bring the map and some coffee.\n\nSee you there,\nSam',
    changed: () => Date.now() - 12 * 60_000,
    reply: 0,
  },
  {
    id: 'draft-2',
    to: 'priya.shah@example.com',
    subject: 'Garden plan for spring',
    body: 'Hi Priya,\n\nHere is the plan for the beds by the fence: tomatoes on the left, herbs on the right, and the beans along the back.\n\nSam',
    changed: () => yesterdayAtNoon(),
    reply: null,
  },
  {
    id: 'draft-1',
    to: 'landlord@example.com',
    subject: 'Re: Boiler service',
    body: 'Thursday morning is fine for the engineer.',
    changed: () => Date.now() - 4 * 86_400_000,
    reply: -1,
  },
]

/** Noon of the day before today, on the Mac's clock. */
function yesterdayAtNoon() {
  const at = new Date()
  at.setDate(at.getDate() - 1)
  at.setHours(12, 0, 0, 0)
  return at.getTime()
}

/** A draft as the store holds it, made from one of `DRAFTS_AT_START`. */
const draftAtStart = ({ changed, ...draft }) => ({ ...draft, kind: 'draft', changed: changed() })

/** The drafts, changed by hand (`actOnDraft`); most recently changed first when listed. */
const drafts = DRAFTS_AT_START.map(draftAtStart)

/** When a draft was changed, as a row gives it: the time today, "Yesterday", or the day. */
function draftWhen(changed) {
  const at = new Date(changed)
  const day = (date) => date.toDateString()
  const now = new Date()
  if (day(at) === day(now)) return at.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })
  if (day(at) === day(new Date(now.getTime() - 86_400_000))) return 'Yesterday'
  return at.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
}

/** The first words of a draft's text, as its row shows them. */
const draftPreview = (body) => body.split(/\s+/).filter(Boolean).join(' ').slice(0, 120)

/** The id of the conversation an email the copy does not hold would have: no email has it. */
const GONE_EMAIL = '18c2000000000000'

/**
 * A draft opened (web/API.md): its fields as stored, and for a reply the conversation it
 * answers, its ref and its subject (`null`, and a ref that opens nothing, for an email the
 * copy does not hold).
 */
function draftOpen(draft) {
  const replied = draft.reply === null ? undefined : MAIL[draft.reply]
  return {
    ref: { kind: 'draft', id: draft.id },
    to: draft.to,
    subject: draft.subject,
    body: draft.body,
    when: draftWhen(draft.changed),
    confirms: gmailAsks(draft),
    reply:
      draft.reply === null ? null : { ref: { kind: 'mail', id: replied?.id ?? GONE_EMAIL }, subject: replied?.subject ?? null },
  }
}

/**
 * Whether Gmail asks its own confirmation of the draft's send, in the stand-in: a subject
 * holding "asks" (the backend's is the connection's, marked on Gmail's send).
 */
const gmailAsks = (draft) => /asks/i.test(draft.subject)

/** Gmail's questions waiting on the person's answer, by draft id: the question's id and words. */
const asked = new Map()
let lastAsk = 0

/** The draft `item` sent: gone from the store, and its quiet line. */
function sentDraft(item) {
  drafts.splice(drafts.indexOf(item), 1)
  return `You sent the email to ${item.to}.`
}

/** The drafts that answer the email `email`, oldest first (in the order they were written). */
const answering = (email) =>
  drafts
    .filter((draft) => draft.reply !== null && MAIL[draft.reply]?.id === email.id)
    .toSorted((a, b) => Number(a.id.slice('draft-'.length)) - Number(b.id.slice('draft-'.length)))

/** A subject as the backend compares it with its conversation's: no "Re:", "Fwd:" or "Fw:" starts, spaces squeezed, one case. */
const plainSubject = (subject) =>
  subject
    .replace(/^\s*((re|fwd?)\s*:\s*)+/i, '')
    .split(/\s+/)
    .filter(Boolean)
    .join(' ')
    .toLowerCase()

/**
 * The reminders as the stand-in starts with them: their id, their text, their day (in days
 * from today), the time of day if any, whether they are done, and a note when one has it.
 */
const REMINDERS_AT_START = [
  { text: 'Return the library book', day: -1, time: null, done: false },
  { text: 'Call the dentist', day: 0, time: null, done: false, note: 'Ask about moving the cleaning to the morning.' },
  { text: 'Submit the receipt', day: 0, time: '5:00 PM', done: false },
  { text: 'Pay the electricity bill', day: 2, time: '9:00 AM', done: false },
  { text: 'Book the train to Lisbon', day: 5, time: null, done: false },
  { text: 'Renew the car insurance', day: 34, time: null, done: false },
  { text: 'Water the plants', day: -2, time: null, done: true },
  { text: 'Send the photos to Tom', day: -1, time: '6:00 PM', done: true },
  // The months after: 44 more, all later than this week, so the Later tab is a long list.
  ...['January', 'February', 'March', 'April'].flatMap((month, m) =>
    [
      'Pay the water bill',
      'Book a haircut',
      'Back up the photos',
      'Check the smoke alarms',
      'Order printer ink',
      'Call Grandma',
      'Clean the gutters',
      'Renew the library card',
      'Plan the book club',
      'Service the bike',
      'Donate old clothes',
    ].map((task, t) => ({
      text: `${task} for ${month}`,
      day: 26 + m * 30 + t * 2,
      time: t % 3 === 0 ? '10:00 AM' : null,
      done: false,
    })),
  ),
].map((reminder, index) => Object.freeze({ id: `reminder-${index + 1}`, kind: 'reminder', ...reminder }))

/** The reminders as the backend keeps them: one store for every chat, changed in place. */
const reminders = REMINDERS_AT_START.map((reminder) => ({ ...reminder }))

/**
 * The Reminders tabs, in order, each with what it lists: Today (due today, and the overdue
 * ones), This week (the next 7 days, today first), Later (after them) and Done.
 */
const REMINDER_TABS = [
  { id: 'today', label: 'Today', words: 'today', keep: (r) => !r.done && r.day <= 0 },
  { id: 'week', label: 'This week', words: 'this week', keep: (r) => !r.done && r.day >= 0 && r.day <= 6 },
  { id: 'later', label: 'Later', words: 'later', keep: (r) => !r.done && r.day > 6 },
  { id: 'done', label: 'Done', words: 'done', keep: (r) => r.done },
]

/** A day as the backend writes it for a person: "Monday, December 7", with " at 4:00 PM". */
function dayInWords(day, time) {
  const date = new Date()
  date.setDate(date.getDate() + day)
  const words = date.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' })
  return time ? `${words} at ${time}` : words
}

/** The day `day` days from today as stored: "2026-12-07". */
function isoDay(day) {
  const date = new Date()
  date.setDate(date.getDate() + day)
  const two = (n) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`
}

/** The days from today of the day `iso` ("2026-12-07"); null for one that is not a day. */
function dayFrom(iso) {
  const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso)
  if (!parts) return null
  const [year, month, date] = parts.slice(1).map(Number)
  const day = new Date(year, month - 1, date)
  if (day.getFullYear() !== year || day.getMonth() !== month - 1 || day.getDate() !== date) return null
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  return Math.round((day.getTime() - today.getTime()) / 86_400_000)
}

/** A time of day as written ("5:00 PM") as stored ("17:00"). */
function clock24(time) {
  const minutes = minutesOf(time)
  return `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`
}

/** A time of day as stored ("17:00") as written ("5:00 PM"); null for one that is not a time. */
function clock12(time) {
  const parts = /^(\d{1,2}):(\d{2})$/.exec(time)
  if (!parts || Number(parts[1]) > 23 || Number(parts[2]) > 59) return null
  const hours = Number(parts[1])
  return `${hours % 12 || 12}:${parts[2]} ${hours < 12 ? 'AM' : 'PM'}`
}

/** The minutes into the day of a time of day as written ("5:00 PM"); none comes first. */
function minutesOf(time) {
  if (!time) return -1
  const [, hours, minutes, half] = /^(\d+):(\d+) (AM|PM)$/.exec(time)
  return ((Number(hours) % 12) + (half === 'PM' ? 12 : 0)) * 60 + Number(minutes)
}

/** Reminders in their list order: by day, then time (none first). */
function byDay(list) {
  return list.sort((a, b) => a.day - b.day || minutesOf(a.time) - minutesOf(b.time))
}

/** The events of the Calendar as they start, each with its id, its day (in days from today), start and end. */
const EVENTS_AT_START = [
  { title: 'Dentist', day: 0, start: '3:30 PM', end: '4:15 PM', where: "Dr. Lee's office" },
  {
    title: 'Team stand-up',
    day: 1,
    start: '9:00 AM',
    end: '9:30 AM',
    where: 'Video call',
    // A long address, so the narrowest widths show it wrapping inside its row.
    invitedBy: 'northwindengineeringstandups@calendarinvitations.example.com',
  },
  {
    title: 'Lunch with Sarah',
    day: 1,
    start: '11:30 AM',
    end: '12:30 PM',
    where: 'The Thai place near the office',
  },
  { title: 'Happy hour', day: 1, start: '5:30 PM', end: '7:00 PM', where: null },
  {
    title: 'Pottery class with Maya',
    day: 3,
    start: '10:00 AM',
    end: '12:00 PM',
    where: 'Clay Corner Studio',
    invitedBy: 'maya.chen@claycorner.example',
  },
  { title: 'Board game night', day: 5, start: '7:00 PM', end: '10:30 PM', where: "Alex's place" },
  // The weeks after: two a day from day 8 to day 29, so the next 30 days are a long list.
  ...Array.from({ length: 44 }, (_, k) => {
    const [title, start, end, where] = [
      ['Morning run with Tom', '7:00 AM', '8:00 AM', 'Lakeside path'],
      ['Piano lesson', '5:00 PM', '6:00 PM', 'Music school'],
      ['Team planning', '10:00 AM', '11:30 AM', 'Video call'],
      ['Yoga class', '6:30 PM', '7:30 PM', 'Fitness Club'],
      ['Coffee with Priya', '8:30 AM', '9:15 AM', 'The corner café'],
      ['Book club', '7:00 PM', '9:00 PM', 'City Library'],
      ['Dentist check-up', '3:30 PM', '4:15 PM', "Dr. Lee's office"],
      ['Dinner with Maya', '7:30 PM', '9:30 PM', null],
      ['Garden work', '9:00 AM', '11:00 AM', null],
      ['Call with the bank', '2:00 PM', '2:30 PM', 'Phone'],
      ['Pottery class with Maya', '10:00 AM', '12:00 PM', 'Clay Corner Studio'],
    ][k % 11]
    return { title, day: 8 + Math.floor(k / 2), start, end, where }
  }).sort((a, b) => a.day - b.day || minutesOf(a.start) - minutesOf(b.start)),
].map((event, index) => ({ id: `event-${index + 1}`, kind: 'event', ...event }))

/** The events, changed by hand (`actOnEvent`), in the order of their times. */
const EVENTS = EVENTS_AT_START.map((event) => ({ ...event }))

/** Events in calendar order: by day, then start time. */
function byTime(list) {
  return list.sort((a, b) => a.day - b.day || minutesOf(a.start) - minutesOf(b.start))
}

/**
 * The Calendar tabs, in order: Today, Tomorrow, This week (the next 7 days) and Later; of
 * each the events and the reminders not done. Today has the overdue reminders too.
 */
const CALENDAR_TABS = [
  { id: 'today', label: 'Today', words: 'today', keep: (e) => e.day === 0 || (e.kind === 'reminder' && e.day < 0) },
  { id: 'tomorrow', label: 'Tomorrow', words: 'tomorrow', keep: (e) => e.day === 1 },
  { id: 'week', label: 'This week', words: 'this week', keep: (e) => e.day >= 0 && e.day <= 6 },
  { id: 'later', label: 'Later', words: 'later', keep: (e) => e.day > 6 },
]

/** The list the assistant shows for "this month", which is no tab: the next 30 days. */
const NEXT_30_DAYS = { words: 'the next 30 days', keep: (e) => e.day >= 0 && e.day <= 30 }

/**
 * The events and the reminders not done that `keep` keeps, in the order of the day: by day,
 * then time (a reminder with none first), an event before a reminder at the same time.
 */
function agenda(keep) {
  const at = (item) => minutesOf(item.kind === 'event' ? item.start : item.time)
  return [...EVENTS, ...reminders.filter((r) => !r.done)]
    .filter(keep)
    .sort((a, b) => a.day - b.day || at(a) - at(b) || a.kind.localeCompare(b.kind))
}

/** Rows of Calendar counted by kind, as the backend counts them: "2 events and 1 reminder". */
function agendaCount(items) {
  return ['event', 'reminder']
    .map((kind) => [kind, items.filter((item) => item.kind === kind).length])
    .filter(([, n]) => n > 0)
    .map(([kind, n]) => `${n} ${kind}${n === 1 ? '' : 's'}`)
    .join(' and ')
}

/**
 * Two times of day as the backend writes them: "9:00–9:30 AM" with one AM/PM when both
 * share it, "11:30 AM–12:30 PM" when not.
 */
function span(start, end) {
  return start.slice(-2) === end.slice(-2) ? `${start.slice(0, -3)}–${end}` : `${start}–${end}`
}

/** A time of day as the backend writes it for a person: "2:30 PM". */
function timeOfDay(date) {
  return date.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })
}

/** The longest a memory's words may be (web/API.md). */
const MOST_MEMORY_CHARS = 2000

/** A day as the backend writes it for a person, from an ISO moment: "Tuesday, December 1". */
function dayOfMoment(iso) {
  return new Date(iso).toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' })
}

/** The ISO moment `days` days (and `minutes` minutes) before now. */
function momentAgo(days, minutes = 0) {
  return new Date(Date.now() - days * 86_400_000 - minutes * 60_000).toISOString()
}

/** The plants of the garden chat's memories: enough of them that Knowledge's list runs past one batch. */
const GARDEN = [
  ['climbing roses', 'sunny bed by the fence'], ['basil', 'pots on the terrace'], ['thyme', 'pots on the terrace'],
  ['rosemary', 'herb corner'], ['mint', 'tub by the door'], ['lavender', 'path edge'], ['tomatoes', 'greenhouse'],
  ['peppers', 'greenhouse'], ['courgettes', 'raised bed'], ['runner beans', 'trellis'], ['peas', 'trellis'],
  ['lettuce', 'shady bed'], ['spinach', 'shady bed'], ['carrots', 'raised bed'], ['beetroot', 'raised bed'],
  ['strawberries', 'hanging baskets'], ['blueberries', 'acid soil pots'], ['apple tree', 'back lawn'],
  ['pear tree', 'back lawn'], ['sunflowers', 'south wall'], ['dahlias', 'front border'], ['tulips', 'front border'],
  ['daffodils', 'under the apple tree'], ['ferns', 'north corner'], ['hostas', 'north corner'], ['clematis', 'arch'],
  ['honeysuckle', 'arch'], ['sweet peas', 'obelisk'], ['chives', 'herb corner'], ['parsley', 'herb corner'],
]

/**
 * What Splash keeps about the person, as the stand-in starts with it, built afresh by
 * `seed` (its memories name the example chats by title, and a chat is found by its title
 * when read, so deleting one leaves its memories "from a chat that was deleted"). People
 * have their names (the first is shown), labels, addresses, notes, notes that wait for a
 * yes, and the people they are related to; memories their words, where they came from
 * (`source`: a chat by title, a file by id, or `null`) and the files they point to; files
 * their name, title, state, and how far a file being read is; spaces their name, what
 * they are for, active or archived, when they last changed (`date`) and the things filed
 * in them (`links`, by kind and id, the most recently filed first). Every name and address
 * is invented.
 */
/** The text Splash read from the lease (`GET …/items/file-lease/text`), in reading order. */
const LEASE_TEXT = [
  'Lease summary: 18 Alder Street, second floor',
  'This is a plain summary of the tenancy agreement for the flat on Alder Street. The landlord is Mark Ostrow. The tenant signed a twelve month lease that began on the first of February and runs to the end of January.',
  'Rent and payments',
  'Monthly rent is 1,450 dollars, due on the first of each month by bank transfer. A payment more than five days late carries a flat fee of 40 dollars. The landlord sends a short receipt by email within two days of each transfer. If a receipt does not arrive, the tenant should write to Mark and attach the transfer confirmation from the bank.',
  'Deposit',
  'The security deposit is 1,450 dollars, held in a separate account. Mark agreed to return the deposit within 21 days of the tenant moving out, less any documented costs for damage beyond normal wear. Normal wear includes small nail holes, light scuffs on walls, and faded paint near windows.',
  'Notice and renewal',
  "Either side may end the lease at the end of the term by giving at least 30 days' written notice. Email counts as written notice if the other side replies to confirm.",
].join('\n\n')

function knowledgeAtStart() {
  const people = [
    {
      id: 'person-1', names: ['Mark Ostrow', 'Mark'], labels: ['My landlord'], date: momentAgo(0, 40),
      addresses: [
        { label: 'Email', value: 'mark@ostrowproperties.example', state: 'Confirmed' },
        { label: 'Phone', value: '+1 415 555 0199', state: 'Confirmed' },
        { label: 'Phone', value: '+1 415 555 0142', state: 'Not confirmed' },
      ],
      notes: ['Owns the building at 18 Alder Street, where the user rents the second-floor flat.', 'Prefers email to phone calls.'],
      proposed: ['The move-out walk-through is on January 29.'],
      related: [],
    },
    {
      id: 'person-2', names: ['Priya Lindqvist', 'Priya'], labels: ['My sister'], date: momentAgo(5),
      addresses: [{ label: 'Email', value: 'priya.lindqvist@mailbox.example', state: 'Confirmed' }],
      notes: ['Her birthday is on March 3.'], proposed: [],
      related: [{ id: 'person-3', line: 'Maya is Priya’s friend' }],
    },
    {
      id: 'person-3', names: ['Maya Ellison', 'Maya'], labels: ['My friend'], date: momentAgo(6),
      addresses: [{ label: 'Phone', value: '+1 415 555 0177', state: 'Not confirmed' }],
      notes: [], proposed: [],
      related: [{ id: 'person-2', line: 'Maya is Priya’s friend' }],
    },
    {
      id: 'person-4', names: ['Dr. Amara Okoye', 'Okoye'], labels: ['My dentist'], date: momentAgo(9),
      addresses: [{ label: 'Email', value: 'front.desk@harbordental.example', state: 'Confirmed' }],
      notes: ['At Harbor Dental, 400 Pier Road.'], proposed: [], related: [],
    },
    {
      // A long unbroken address, which wraps rather than pushing the island wider.
      id: 'person-5', names: ['Theo Vandenberghe'], labels: [], date: momentAgo(12),
      addresses: [{ label: 'Email', value: 'theodore.vandenberghe.accounts-receivable@harbourlight-holdings-international.example', state: 'Not confirmed' }],
      notes: [], proposed: [], related: [],
    },
  ]
  const files = [
    { id: 'file-guide', name: 'Tenancy deposit guide.pdf', title: 'A guide to tenancy deposits', date: momentAgo(0, 5), state: 'Being read', reading: { stage: 'Indexing it, stage 3 of 4', done: 6, of: 12 } },
    { id: 'file-quote', name: 'Bayline Movers quote.pdf', title: 'Moving quote', date: momentAgo(0, 2), state: 'Being read', reading: { stage: 'Waiting to be read, stage 1 of 4', done: 0, of: 0 } },
    { id: 'file-lease', name: 'Lease 2026.pdf', title: 'Residential lease, 18 Alder Street', date: momentAgo(40), state: 'Ready', reading: null, text: LEASE_TEXT },
    { id: 'file-garden', name: 'Garden plan.md', title: 'Garden plan', date: momentAgo(8), state: 'Ready', reading: null },
    { id: 'file-10k', name: '10K plan.pdf', title: 'Fourteen weeks to a 10K', date: momentAgo(30), state: 'Ready', reading: null },
  ]
  const memories = [
    { text: 'Your dentist is Dr. Okoye at Harbor Dental.', source: { chat: 'Dentist appointment' }, points: [], date: momentAgo(2) },
    { text: 'Maya would like to try the new pottery studio for her birthday.', source: { chat: "Ideas for Maya's birthday" }, points: [], date: momentAgo(3) },
    { text: "Priya's birthday is on March 3.", source: { chat: "Ideas for Maya's birthday" }, points: [], date: momentAgo(3, 10) },
    { text: "You'd like to be moved out before the end of February.", source: null, points: [], date: momentAgo(4) },
    { text: "The quarterly review's next goal is fewer late replies.", source: { chat: 'Quarterly review notes' }, points: [], date: momentAgo(4, 30) },
    { text: 'Mark agreed to return the deposit within 21 days of moving out.', source: { chat: 'Deposit questions', thread_id: 'c-deleted-1' }, points: ['file-lease'], date: momentAgo(20) },
    { text: "The lease asks for at least 30 days' written notice.", source: { file: 'file-lease' }, points: [], date: momentAgo(39) },
    { text: 'The old home insurance ended in June.', source: { file: 'file-gone' }, points: [], date: momentAgo(60) },
    ...GARDEN.map(([plant, spot], index) => ({
      text: `The ${plant} go in the ${spot}.`,
      source: { chat: 'Planning the garden' },
      points: index === 0 ? ['file-garden'] : [],
      date: momentAgo(5, 60 + index * 7),
    })),
    // memory-39 and memory-40, last so that the ids before them stay as they were
    { text: 'Your knee hurts at around 3 km, so runs stay at 3 km for now.', source: null, points: [], date: momentAgo(10) },
    { text: 'You want to run a 10K in April.', source: null, points: [], date: momentAgo(4, 50) },
  ].map((memory, index) => ({ id: `memory-${index + 1}`, ...memory }))
  const spaces = [
    {
      id: 'space-1', name: 'Health', description: 'Check-ups, my knee, and training for a 10K in April.',
      state: 'active', date: momentAgo(0, 20),
      links: [
        { kind: 'file', id: 'file-10k' }, { kind: 'memory', id: 'memory-39' }, { kind: 'memory', id: 'memory-40' },
        { kind: 'memory', id: 'memory-1' }, { kind: 'person', id: 'person-4' },
      ],
    },
    {
      id: 'space-2', name: 'Moving house', description: 'Leaving 18 Alder Street by the end of February.',
      state: 'active', date: momentAgo(1), links: [{ kind: 'file', id: 'file-lease' }, { kind: 'memory', id: 'memory-4' }],
    },
    {
      id: 'space-3', name: 'Old flat', description: 'The flat before this one.',
      state: 'archived', date: momentAgo(30), links: [{ kind: 'memory', id: 'memory-8' }],
    },
  ]
  return {
    people: people.map((person) => ({ kind: 'person', ...person })),
    memories: memories.map((memory) => ({ kind: 'memory', ...memory })),
    files: files.map((file) => ({ kind: 'file', ...file })),
    spaces: spaces.map((space) => ({ kind: 'space', ...space })),
  }
}

/** Knowledge's store: one for every chat, changed in place by a change by hand. */
let knowledge = { people: [], memories: [], files: [], spaces: [] }
/** The last space made; a space's id is never given again, as the backend's are not. */
let lastSpace = 3
/** A space's name and what it is for, at most, in characters (web/API.md). */
const MOST_SPACE_NAME = 60
const MOST_SPACE_ABOUT = 500

/** The kinds of file Knowledge takes, and its largest (web/API.md). */
const FILE_KINDS = ['.pdf', '.md', '.txt']
const MOST_FILE_BYTES = 20 * 1024 * 1024
/** What the form around the one file may add to its bytes, at most. */
const FORM_ROOM = 64 * 1024
/** The timers of the files being read, cleared by `reset`. */
const readingTimers = new Set()
/** The files added since the start, by their bytes' hash: the same bytes again are `exists`. */
const addedFiles = new Map()
let lastFile = 0

/** Every Knowledge item Splash keeps (no space), of any kind. */
const knowledgeItems = () => [...knowledge.memories, ...knowledge.people, ...knowledge.files]

/** What is filed in a space, the most recently filed first: a link whose thing is gone is taken away when met. */
function filedIn(space) {
  space.links = space.links.filter(({ id }) => knowledgeItems().some((item) => item.id === id))
  return space.links.map(({ id }) => knowledgeItems().find((item) => item.id === id))
}

/** The spaces a thing is in, in the Spaces tab's order. */
const spacesOf = (item) => spacesList(null).filter((space) => filedIn(space).includes(item))

/** How many things a space holds, in words. */
const filedWords = (n) => (n === 0 ? 'Nothing filed' : n === 1 ? '1 thing' : `${n} things`)

/** A space's name as kept: trimmed, 1 to 60 characters, no control character; null otherwise. */
function spaceName(text) {
  if (typeof text !== 'string') return null
  const kept = text.trim()
  const n = [...kept].length
  const control = [...kept].some((c) => c.charCodeAt(0) < 32 || (c.charCodeAt(0) >= 127 && c.charCodeAt(0) < 160))
  return n < 1 || n > MOST_SPACE_NAME || control ? null : kept
}

/** What a space is for, as kept: trimmed, at most 500 characters, lines but no other control character; null otherwise. */
function spaceAbout(text) {
  if (typeof text !== 'string') return null
  const kept = text.trim()
  const control = [...kept].some((c) => c !== '\n' && (c.charCodeAt(0) < 32 || (c.charCodeAt(0) >= 127 && c.charCodeAt(0) < 160)))
  return [...kept].length > MOST_SPACE_ABOUT || control ? null : kept
}

/** Whether another space than `space` has the name, in any case. */
const nameTaken = (name, space = null) =>
  knowledge.spaces.some((each) => each !== space && each.name.toLowerCase() === name.toLowerCase())

/** The spaces, the active ones first, each the most recently changed first; with `q`, those whose name or what they are for holds it. */
function spacesList(q) {
  const words = q?.toLowerCase() ?? null
  return knowledge.spaces
    .filter((space) => words === null || [space.name, space.description].some((text) => text.toLowerCase().includes(words)))
    .sort(
      (a, b) =>
        (a.state === 'archived') - (b.state === 'archived') ||
        b.date.localeCompare(a.date) ||
        b.id.localeCompare(a.id, 'en', { numeric: true }),
    )
}

/** The chat a memory came from, found by its title among the chats there are now. */
const chatTitled = (title) => [...threads.values()].find((thread) => thread.title === title)

/** Whether `name` is in `text` as a whole word, in any case. */
function holdsName(text, name) {
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return new RegExp(`(^|[^\\p{L}\\p{N}])${escaped}($|[^\\p{L}\\p{N}])`, 'iu').test(text)
}

/** The memories that mention `person` by any of their names. */
const mentioning = (person) =>
  knowledge.memories.filter((memory) => person.names.some((name) => holdsName(memory.text, name)))

/** A Knowledge item's muted line, as its row has it (web/API.md). */
function knowledgeLine(item) {
  if (item.kind === 'memory') {
    const { source } = item
    if (source === null) return `Saved ${dayOfMoment(item.date)}`
    if (source.chat !== undefined) {
      const chat = chatTitled(source.chat)
      if (!chat) return 'From a chat that was deleted'
      return chat.title ? `From the chat ${chat.title}` : 'From a chat'
    }
    const file = knowledge.files.find((each) => each.id === source.file)
    return file ? `From ${file.name}` : 'From a file that is no longer here'
  }
  if (item.kind === 'person') {
    const [label] = item.labels
    if (item.proposed.length === 0) return label ?? ''
    return label ? `${label}, a change waits for your yes` : 'A change waits for your yes'
  }
  if (item.kind === 'space') {
    const about = item.description.replace(/\s+/g, ' ')
    return [...(item.state === 'archived' ? ['Archived'] : []), filedWords(filedIn(item).length), ...(about ? [about] : [])].join(' · ')
  }
  return item.reading ? item.reading.stage : `Added ${dayOfMoment(item.date)}`
}

/** A link to `item` in an item opened: its title and its row's line (or `line`). */
const linkTo = (item, line = knowledgeLine(item)) => ({
  ref: { kind: item.kind, id: item.id },
  title: knowledgeTitle(item),
  line,
})

/** A Knowledge item's title, as its row has it. */
function knowledgeTitle(item) {
  if (item.kind === 'person') return item.names[0]
  if (item.kind === 'file') return item.name
  return item.kind === 'space' ? item.name : item.text
}

/** How many rows a section's blocks show: each link, line, chat and text one (web/API.md). */
const rowsIn = (blocks) =>
  blocks.reduce((n, block) => n + (block.type === 'links' ? block.items.length : block.type === 'lines' ? block.rows.length : 1), 0)

/** A section with its `count` (null for one the page draws with no number). */
const section = (heading, blocks, counted = true) => ({ heading, count: counted ? rowsIn(blocks) : null, blocks })

/** The section of the spaces a thing is in; there with no block when it is in none. */
function inSpaces(item) {
  const held = spacesOf(item).map((space) => linkTo(space))
  return section('Spaces', held.length > 0 ? [{ type: 'links', items: held }] : [])
}

/** The sections that hold something, as an item opened has them; "Spaces" and "In this space" always. */
const sections = (...all) =>
  all.filter((each) => each.blocks.length > 0 || each.heading === 'Spaces' || each.heading === 'In this space')

/** A Knowledge item opened (web/API.md), one shape whatever its kind. */
function knowledgeOpen(item) {
  const ref = { kind: item.kind, id: item.id }
  if (item.kind === 'space') {
    const things = filedIn(item)
    const held = ['person', 'memory', 'file'].flatMap((kind) => things.filter((thing) => thing.kind === kind))
    const archived = item.state === 'archived'
    return {
      ref, kind: 'space', title: item.name, subtitle: archived ? 'Archived' : null,
      sections: sections(
        section("What it's for", item.description ? [{ type: 'text', text: item.description }] : [], false),
        section('In this space', held.length > 0 ? [{ type: 'links', items: held.map((thing) => linkTo(thing)) }] : []),
      ),
      actions: archived ? ['edit', 'restore', 'delete'] : ['edit', 'archive', 'delete', 'add'],
    }
  }
  if (item.kind === 'memory') {
    const { source } = item
    let origin = []
    let shown = null
    let dated = false
    if (source?.chat !== undefined) {
      const chat = chatTitled(source.chat)
      dated = Boolean(chat)
      origin = [
        chat
          ? { type: 'chat', thread_id: chat.thread_id, title: chat.title, date: chat.last_message_at, exists: true }
          : { type: 'chat', thread_id: source.thread_id ?? 'c-deleted', title: null, date: null, exists: false },
      ]
    } else if (source?.file !== undefined) {
      const file = knowledge.files.find((each) => each.id === source.file)
      shown = file ?? null
      dated = Boolean(file)
      origin = [file ? { type: 'links', items: [linkTo(file)] } : { type: 'text', text: 'From a file that is no longer here' }]
    }
    const people = knowledge.people.filter((person) => person.names.some((name) => holdsName(item.text, name)))
    const pointed = item.points.map((id) => knowledge.files.find((file) => file.id === id)).filter((file) => file && file !== shown)
    const linked = [...people, ...pointed].map((each) => linkTo(each))
    return {
      ref, kind: 'memory', title: item.text, subtitle: dated ? null : `Saved ${dayOfMoment(item.date)}`,
      sections: sections(
        section('Came from', origin, false),
        section('Linked', linked.length > 0 ? [{ type: 'links', items: linked }] : []),
        inSpaces(item),
      ),
      actions: ['correct', 'erase', 'file', 'unfile', 'spaces'],
    }
  }
  if (item.kind === 'person') {
    const mentions = mentioning(item).map((memory) => linkTo(memory))
    const related = item.related
      .map(({ id, line }) => {
        const other = knowledge.people.find((person) => person.id === id)
        return other && linkTo(other, line)
      })
      .filter(Boolean)
    const notes = [
      ...item.notes.map((text) => ({ type: 'text', text })),
      ...(item.proposed.length > 0
        ? [{ type: 'lines', rows: item.proposed.map((value) => ({ label: 'New note', value, state: 'Waiting for your yes' })) }]
        : []),
    ]
    return {
      ref, kind: 'person', title: item.names[0], subtitle: item.labels.length > 0 ? item.labels.join(', ') : null,
      sections: sections(
        section('How to reach them', item.addresses.length > 0 ? [{ type: 'lines', rows: item.addresses.map((a) => ({ ...a })) }] : [], false),
        section('Notes', notes),
        section('Memories that mention them', mentions.length > 0 ? [{ type: 'links', items: mentions }] : []),
        section('Related', related.length > 0 ? [{ type: 'links', items: related }] : []),
        inSpaces(item),
      ),
      actions: ['file', 'unfile', 'spaces'],
    }
  }
  const from = knowledge.memories.filter((memory) => memory.source?.file === item.id || memory.points.includes(item.id))
  const added = `Added ${dayOfMoment(item.date)}`
  return {
    ref, kind: 'file', title: item.name, subtitle: item.state === 'Ready' ? added : `${added} · ${item.state}`,
    sections: sections(
      section('Memories from it', from.length > 0 ? [{ type: 'links', items: from.map((memory) => linkTo(memory)) }] : []),
      inSpaces(item),
    ),
    actions: ['file', 'unfile', 'spaces'],
  }
}

/** The text Splash read from a file, for the page (web/API.md): the file's own, or a stand-in made from its title. */
const fileText = (file) => file.text ?? `${file.title || file.name}\n\nThe words Splash read from ${file.name}.`
/** The most characters of a file's text the page is sent, with no `limit` or a larger one (web/API.md). */
const MOST_FILE_TEXT = 200_000

/** Whether a Knowledge item holds the search words, in any case, in the words a search reads (web/API.md). */
function knowledgeHolds(item, words) {
  const texts =
    item.kind === 'memory'
      ? [item.text]
      : item.kind === 'person'
        ? [...item.names, ...item.labels, ...item.addresses.map((a) => a.value), ...item.notes]
        : [item.name, item.title]
  return texts.some((text) => text.toLowerCase().includes(words))
}

/** Knowledge's items, newest first by date; two of one moment by kind, then by id. */
function knowledgeList(q) {
  const words = q?.toLowerCase() ?? null
  return knowledgeItems()
    .filter((item) => words === null || knowledgeHolds(item, words))
    .sort(
      (a, b) =>
        b.date.localeCompare(a.date) || a.kind.localeCompare(b.kind) || a.id.localeCompare(b.id, 'en', { numeric: true }),
    )
}

/** The kinds an item may be of, on the wire. */
const KINDS = ['mail', 'draft', 'reminder', 'event', 'memory', 'person', 'file', 'space']

/**
 * Knowledge's tabs: everything Splash keeps, the spaces (listed by `spacesList`), then each
 * kind alone, newest first.
 */
const KNOWLEDGE_TABS = [
  { id: 'all', label: 'All', words: 'all', keep: () => true },
  { id: 'spaces', label: 'Spaces', words: 'spaces', keep: (item) => item.kind === 'space' },
  { id: 'memories', label: 'Memories', words: 'memories', keep: (item) => item.kind === 'memory' },
  { id: 'people', label: 'People', words: 'people', keep: (item) => item.kind === 'person' },
  { id: 'files', label: 'Files', words: 'files', keep: (item) => item.kind === 'file' },
]

/** The tabs, by app, whose search reads the tab's own items alone (`?tab=&q=`, web/API.md). */
const SEARCHED_TABS = { knowledge: ['spaces'] }

/**
 * The apps the island holds, in the order the page lists them, each over its store:
 * `find` an item by id, `list` the items of a tab, of the person's search words (`q`) or,
 * with neither, the app's own list (Clock's, Calendar's next 30 days) with its words, and
 * the display `fields` of an item's row on a list (`tab` is the list's tab, or `null`).
 * `open` is the open item of an app that has one. `kinds` are the kinds of its items
 * (`kind` the first); an item of an app of several kinds carries its own `kind`.
 */
const APPS = {
  mail: {
    title: 'Mail',
    kind: 'mail',
    kinds: ['mail', 'draft'],
    search: true,
    actions: ['edit', 'delete', 'send', 'send_answer'],
    tabs: MAIL_TABS,
    find: (id) => MAIL.find((email) => email.id === id) ?? drafts.find((draft) => draft.id === id),
    list: (tab, q) => {
      if (q === null && tab === DRAFTS_TAB) return drafts.toSorted((a, b) => b.changed - a.changed)
      if (q === null) return MAIL.filter(MAIL_TABS.find((t) => t.id === tab).keep)
      const words = q.toLowerCase()
      return MAIL.filter((email) =>
        [email.sender, email.subject, ...email.messages.map((m) => m.text)].some((text) =>
          text.toLowerCase().includes(words),
        ),
      )
    },
    fields: (item) =>
      item.kind === 'draft'
        ? { to: item.to, subject: item.subject, preview: draftPreview(item.body), when: draftWhen(item.changed) }
        : {
            sender: senderName(item.sender),
            subject: item.subject,
            when: item.when,
            count: item.messages.length,
            unread: item.unread,
            starred: item.starred,
            draft: answering(item).length > 0,
          },
    open: (item) =>
      item.kind === 'draft'
        ? draftOpen(item)
        : {
            ref: { kind: 'mail', id: item.id },
            subject: item.subject,
            messages: item.messages,
            drafts: answering(item).map(draftOpen),
          },
  },
  reminders: {
    title: 'Reminders',
    kind: 'reminder',
    kinds: ['reminder'],
    search: false,
    actions: ['done', 'undone', 'edit', 'delete'],
    tabs: REMINDER_TABS,
    find: (id) => reminders.find((r) => r.id === id),
    list: (tab) => byDay(reminders.filter(REMINDER_TABS.find((t) => t.id === tab).keep)),
    fields: (r) => ({
      text: r.text,
      when: dayInWords(r.day, r.time),
      date: isoDay(r.day),
      time: r.time ? clock24(r.time) : null,
      done: r.done,
      overdue: !r.done && r.day < 0,
      note: r.note ?? null,
    }),
    open: null,
  },
  calendar: {
    title: 'Calendar',
    kind: 'event',
    kinds: ['event', 'reminder'],
    search: false,
    actions: ['done', 'undone', 'edit', 'delete'],
    tabs: CALENDAR_TABS,
    find: (id) => [...EVENTS, ...reminders].find((item) => item.id === id),
    list: (tab) => agenda((tab === null ? NEXT_30_DAYS : CALENDAR_TABS.find((t) => t.id === tab)).keep),
    // A list of one day gives the times only (an overdue reminder's its day too); a list of
    // several days gives each one's day too.
    fields: (item, tab) => {
      const oneDay = tab === 'today' || tab === 'tomorrow'
      if (item.kind === 'reminder') {
        const fields = APPS.reminders.fields(item)
        return oneDay && !fields.overdue ? { ...fields, when: item.time ?? 'Any time' } : fields
      }
      return {
        title: item.title,
        when: oneDay ? span(item.start, item.end) : `${dayInWords(item.day)}, ${span(item.start, item.end)}`,
        date: isoDay(item.day),
        start: clock24(item.start),
        end: clock24(item.end),
        where: item.where,
        invited_by: item.invitedBy ?? null,
      }
    },
    open: null,
  },
  clock: {
    title: 'Clock',
    kind: 'reminder',
    kinds: ['reminder'],
    search: false,
    actions: [],
    tabs: [],
    find: (id) => reminders.find((r) => r.id === id),
    // What is still to come today: today's reminders with a time, not done.
    list: () => byDay(reminders.filter((r) => r.day === 0 && r.time && !r.done)).slice(0, CLOCK_MOST),
    fields: (r) => ({ text: r.text, when: r.time }),
    open: null,
  },
  knowledge: {
    title: 'Knowledge',
    kind: 'memory',
    kinds: ['memory', 'person', 'file', 'space'],
    search: true,
    actions: ['correct', 'erase', 'edit', 'archive', 'restore', 'delete', 'file', 'unfile', 'add', 'spaces'],
    tabs: KNOWLEDGE_TABS,
    find: (id) => [...knowledgeItems(), ...knowledge.spaces].find((item) => item.id === id),
    // A search reads every kind Splash keeps, whatever the tab, but the Spaces tab's its spaces.
    list: (tab, q) => {
      if (tab === 'spaces') return spacesList(q)
      return q === null ? knowledgeList(null).filter(KNOWLEDGE_TABS.find((t) => t.id === tab).keep) : knowledgeList(q)
    },
    fields: (item) => ({
      kind: item.kind,
      title: knowledgeTitle(item),
      line: knowledgeLine(item),
      date: item.date,
      progress: item.kind === 'file' && item.reading ? { done: item.reading.done, of: item.reading.of } : null,
      ...(item.kind === 'space' ? { archived: item.state === 'archived' } : {}),
    }),
    open: knowledgeOpen,
  },
}

/** The app's own words for a list: its tab's, the person's search's, or its list with neither. */
function wordsOf(app, tab, q) {
  if (q !== null && tab === 'spaces') return `spaces matching "${q}"`
  if (q !== null) return app === 'knowledge' ? `items matching "${q}"` : `emails matching "${q}"`
  if (tab !== null) return APPS[app].tabs.find((t) => t.id === tab).words
  if (app === 'reminders') return 'reminders still open'
  return app === 'clock' ? 'still to come today' : NEXT_30_DAYS.words
}

/** A list's What, as a snapshot, a `show` and a `shown` part carry it. */
function whatOf(app, tab, q) {
  return { tab, q, label: wordsOf(app, tab, q) }
}

/** The rows of `items` on a list, from position `from` + 1. */
function rowsOf(app, items, tab, from = 0) {
  const { kind, fields } = APPS[app]
  return items.map((item, index) => ({ ref: { kind: item.kind ?? kind, id: item.id }, pos: from + index + 1, ...fields(item, tab) }))
}

/** The cursor of a list's next batch, from `offset`: opaque to the page. */
function cursorOf(app, tab, q, offset) {
  return Buffer.from(JSON.stringify([app, tab, q, offset])).toString('base64url')
}

/** Where a cursor this stand-in made for this app's `tab` / `q` goes on from; `null` for any other. */
function offsetOf(cursor, app, tab, q) {
  try {
    const [a, t, words, offset] = JSON.parse(Buffer.from(cursor, 'base64url').toString('utf8'))
    return a === app && t === tab && words === q && Number.isInteger(offset) && offset > 0 ? offset : null
  } catch {
    return null
  }
}

/** The cursor after position `last` of a tab's or a search's list, or `null` at its end or for any other list. */
function nextAfter(app, what, last) {
  if (!what || (what.tab === null && what.q === null)) return null
  return last < APPS[app].list(what.tab, what.q).length ? cursorOf(app, what.tab, what.q, last) : null
}

/** Whether Gmail is connected: Mail is read only while it is. */
const mailConnected = () => CONNECTIONS.find((c) => c.name === 'gmail').state === 'connected'

/**
 * A turn's parts as the stand-in keeps them: a list shown is kept by its snapshot's id and
 * read out resolved (`publicPart`).
 * @typedef {{ type: 'text', text: string }
 *   | { type: 'decision', decision: Decision, outcome: string }
 *   | { type: 'change', change: Decision, outcome: 'done' }
 *   | { type: 'shown', id: string }
 *   | { type: 'hand', line: string, refs: Ref[] }} Part
 */
/** @typedef {{ kind: string, id: string }} Ref */
/**
 * What a chat was shown, by reference and position only: by a message's `screen`
 * (`source` "screen") or by a `show` (`source` "tool"). `what` is `null` for an item opened
 * with no list; `app` is `null` for the island closed.
 * @typedef {{ id: string, source: 'screen' | 'tool', app: string | null,
 *   what: { tab: string | null, q: string | null, label: string } | null,
 *   rows: { ref: Ref, pos: number }[], open: Ref | null }} Snapshot
 */
/** @typedef {{ id: string, kind: 'image' | 'audio' | 'video', media_type: string }} Attachment */
/** A step of a turn as it ended (web/API.md, the event stream's `tool_result`). */
/** @typedef {{ name: string, line: string, ok: boolean }} Step */
/** Something the turn read for its answer, cited or not (web/API.md, the event stream's `sources`). */
/**
 * @typedef {{
 *   n: number, kind: string, name: string, detail: string | null, text: string,
 *   ref: Ref | null, url: string | null, cited: boolean
 * }} Source
 */
/**
 * @typedef {{
 *   turn_id: string, user: string, voice_input?: boolean, pasted?: string[], user_attachments: Attachment[], parts: Part[],
 *   reply_attachments: Attachment[], jobIds: string[], steps: Step[], sources: Source[],
 *   stopped: string | null, ending: string | null
 * }} Turn
 */
/**
 * @typedef {{
 *   request_id: string, kind: string, title: string, action: string,
 *   rows: { label: string, value: string, was: string | null }[],
 *   note: string | null, warning: string | null, needs_press: boolean,
 *   done: string, not_done: string, failed: string, replaces: string | null, refs: Ref[]
 * }} Decision
 */
/**
 * What the stand-in does after an answer: the sentence of the change, what it says after
 * a yes and after a no (nothing when empty), for a change to a reminder, the one it changes
 * (`id`) and what that is after it (`null` for a delete), and for a question before a
 * picture or a video, the job a yes starts. A change made at once uses the first two.
 * @typedef {{ label: string, yes: string, no: string,
 *   change?: { id: string, to: (reminder: Reminder | undefined) => Reminder | null },
 *   job?: (run: Run) => object }} Answers
 */
/** @typedef {(typeof reminders)[number]} Reminder */
/**
 * @typedef {{
 *   thread_id: string, title: string, last_message_at: string, created_at: string,
 *   turns: Turn[], run: Run | null, naming: boolean, noting: boolean,
 *   memory: 'none' | 'pending' | 'saving' | 'saved', deleting: boolean,
 *   snapshots: Snapshot[], files: Map<string, Attachment & { bytes: Buffer }>, hello?: string
 * }} Thread
 */

/** @type {Map<string, Thread>} */
const threads = new Map()
let wakingUntil = 0

/**
 * The picture and video jobs, by id: each with its chat and turn, where it stands, and the
 * timer that moves it on. A video has its length, its stage and the moves still to make.
 * @type {Map<string, { id: string, kind: 'picture' | 'video', thread: Thread, turn: Turn,
 *   state: string, step: number, description: string, hold: boolean, fail: boolean,
 *   attachment: Attachment | null, error: string | null,
 *   timer: ReturnType<typeof setTimeout> | null, seconds?: number, stage?: string,
 *   moves?: { stage: string, steps: number, ms: number }[] }>}
 */
const jobs = new Map()
let lastJob = 0

/**
 * What Splash is away making while a video job works: messages, answers and a model switch
 * are refused (`409 away`) and the status says it; `null` otherwise.
 * @type {{ job_id: string, thread_id: string, kind: 'video' } | null}
 */
let away = null

/** A PNG of `side` by `side` pixels: a soft gradient from amber to plum. */
function squarePng(side) {
  const chunk = (type, data) => {
    const head = Buffer.alloc(4)
    head.writeUInt32BE(data.length)
    const body = Buffer.concat([Buffer.from(type, 'latin1'), data])
    const crc = Buffer.alloc(4)
    crc.writeUInt32BE(crc32(body))
    return Buffer.concat([head, body, crc])
  }
  const header = Buffer.alloc(13)
  header.writeUInt32BE(side, 0)
  header.writeUInt32BE(side, 4)
  header.set([8, 2, 0, 0, 0], 8) // 8 bits, RGB
  const [from, to] = [
    [214, 134, 26],
    [90, 40, 70],
  ]
  const rows = Buffer.alloc((side * 3 + 1) * side)
  for (let y = 0; y < side; y++) {
    for (let x = 0; x < side; x++) {
      const t = (x + y) / (2 * side)
      const at = y * (side * 3 + 1) + 1 + x * 3
      for (let c = 0; c < 3; c++) rows[at + c] = Math.round(from[c] + (to[c] - from[c]) * t)
    }
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', header),
    chunk('IDAT', deflateSync(rows)),
    chunk('IEND', Buffer.alloc(0)),
  ])
}

const jobActive = (job) => job.state === 'waiting' || job.state === 'working'

/** A chat's jobs still in line or being made, in order. */
const lineOf = (thread) => [...jobs.values()].filter((job) => job.thread === thread && jobActive(job))

/** What Splash says of a job once it ended done or failed (web/API.md, Job `said`); else null. */
function jobSaid(job) {
  const video = job.kind === 'video'
  if (job.state === 'done') return video ? 'Your video is ready.' : 'Your picture is ready.'
  if (job.state !== 'failed') return null
  // in lower case after the colon, except a name (Splash) it starts with
  const why = job.error.startsWith('Splash')
    ? job.error
    : job.error.charAt(0).toLowerCase() + job.error.slice(1)
  return video ? `I couldn't make that video: ${why}` : `I couldn't draw that picture: ${why}`
}

/**
 * A job as web/API.md gives it. Its time so far follows its step, at the stand-in's pace. A
 * video's `size` is its seconds, its steps are counted across its pieces, and it carries
 * its stage, length and piece.
 */
function publicJob(job) {
  const video = job.kind === 'video'
  const pieces = video ? job.seconds / PIECE_SECONDS : 0
  const shown = {
    id: job.id,
    kind: job.kind,
    state: job.state,
    step: job.step,
    steps: video ? pieces * PIECE_STEPS : JOB_STEPS,
    elapsed_s: job.state === 'waiting' ? null : (job.step * (video ? VIDEO_STEP_MS : JOB_STEP_MS)) / 1000,
    ahead: job.state === 'waiting' ? lineOf(job.thread).indexOf(job) : 0,
    size: video ? String(job.seconds) : 'medium',
    description: job.description,
    attachment: job.attachment,
    error: job.error,
    // The stand-in starts a job as soon as it is first in line: it never waits for a turn.
    held: null,
    said: jobSaid(job),
  }
  if (!video) return shown
  return {
    ...shown,
    stage: job.stage,
    length_s: job.seconds,
    piece: Math.min(Math.floor(job.step / PIECE_STEPS) + 1, pieces),
    pieces,
  }
}

/**
 * Sets a video of `seconds` to be made for the chat's turn, from `description`: "hold" and
 * "fail" in the message say how it goes. Each piece is read, drawn in 8 steps, sharpened in
 * 3 and given its sound; then the pieces are joined. It waits in its chat's line.
 */
function newVideoJob(thread, turn, message, description, seconds) {
  lastJob += 1
  const moves = []
  for (let piece = 0; piece < seconds / PIECE_SECONDS; piece++) {
    moves.push({ stage: 'reading', steps: 0, ms: VIDEO_STAGE_MS })
    for (let step = 0; step < 8; step++) moves.push({ stage: 'drawing', steps: 1, ms: VIDEO_STEP_MS })
    for (let step = 0; step < 3; step++) moves.push({ stage: 'sharpening', steps: 1, ms: VIDEO_STEP_MS })
    moves.push({ stage: 'sound', steps: 0, ms: VIDEO_STAGE_MS })
  }
  moves.push({ stage: 'joining', steps: 0, ms: VIDEO_STAGE_MS })
  const job = {
    id: `job_${lastJob}`,
    kind: 'video',
    thread,
    turn,
    state: 'waiting',
    step: 0,
    stage: 'waiting',
    seconds,
    moves,
    description,
    hold: /\bhold\b/i.test(message),
    fail: /\bfail\b/i.test(message),
    attachment: null,
    error: null,
    timer: null,
  }
  jobs.set(job.id, job)
  nextInLine(thread)
  return job
}

/** A working video's next move: held, failed, on to the next; past the last, done with its video. */
function nextVideoMove(job) {
  if (job.fail && job.step === VIDEO_FAIL_STEP) return end(job, 'failed')
  if (job.hold && job.step === VIDEO_HOLD_STEP && job.stage === 'drawing') return
  const move = job.moves.shift()
  if (!move) {
    const attachment = { id: randomUUID().replaceAll('-', ''), kind: 'video', media_type: 'video/mp4' }
    job.thread.files.set(attachment.id, { ...attachment, bytes: VIDEO_BYTES })
    job.turn.reply_attachments.push(attachment)
    job.attachment = attachment
    return end(job, 'done')
  }
  job.stage = move.stage
  job.timer = setTimeout(() => {
    job.timer = null
    job.step += move.steps
    nextVideoMove(job)
  }, move.ms)
}

/**
 * Sets a picture of `description` to be made for the chat's turn: "hold" and "fail" in the
 * message say how it goes. It waits in its chat's line.
 */
function newJob(thread, turn, message, description) {
  lastJob += 1
  const job = {
    id: `job_${lastJob}`,
    kind: 'picture',
    thread,
    turn,
    state: 'waiting',
    step: 0,
    description,
    hold: /\bhold\b/i.test(message),
    fail: /\bfail\b/i.test(message),
    attachment: null,
    error: null,
    timer: null,
  }
  jobs.set(job.id, job)
  nextInLine(thread)
  return job
}

/**
 * The chat's first job in line starts working after a short wait, unless one works already:
 * with no step finished, as the backend's does, and its first step ends a step's time later.
 */
function nextInLine(thread) {
  const first = lineOf(thread)[0]
  if (!first || first.state === 'working' || first.timer) return
  first.timer = setTimeout(() => {
    first.timer = null
    if (first.state !== 'waiting') return
    first.state = 'working'
    if (first.kind === 'video') {
      // Splash is away while the video is made.
      away = { job_id: first.id, thread_id: first.thread.thread_id, kind: 'video' }
      return nextVideoMove(first)
    }
    first.timer = setTimeout(() => {
      first.timer = null
      nextStep(first)
    }, JOB_STEP_MS)
  }, JOB_WAIT_MS)
}

/** A working job's next step: held, failed, or on to the next; past the last, done with its picture. */
function nextStep(job) {
  job.step += 1
  if (job.fail && job.step === JOB_FAIL_STEP) return end(job, 'failed')
  if (job.step > JOB_STEPS) {
    job.step = JOB_STEPS
    const bytes = squarePng(PICTURE_SIDE)
    const attachment = { id: randomUUID().replaceAll('-', ''), kind: 'image', media_type: 'image/png' }
    job.thread.files.set(attachment.id, { ...attachment, bytes })
    job.turn.reply_attachments.push(attachment)
    job.attachment = attachment
    return end(job, 'done')
  }
  if (job.hold && job.step === JOB_HOLD_STEP) return
  job.timer = setTimeout(() => {
    job.timer = null
    nextStep(job)
  }, JOB_STEP_MS)
}

/** A job ends (done, failed or cancelled); the next in its chat's line goes on. */
function end(job, state) {
  clearTimeout(job.timer)
  job.timer = null
  job.state = state
  if (state === 'failed') job.error = job.kind === 'video' ? VIDEO_ERROR : JOB_ERROR
  if (away?.job_id === job.id) away = null
  nextInLine(job.thread)
}

/** A turn of the chat as web/API.md gives it, with its jobs as they stand and its lists shown as they are when read. */
function publicTurn(thread, { jobIds, ...turn }) {
  return {
    ...turn,
    parts: turn.parts.map((part) => publicPart(thread, part)),
    noted: noted(turn.turn_id),
    jobs: jobIds.map((id) => publicJob(jobs.get(id))),
  }
}

/**
 * A part as `GET /v0/threads/{id}` gives it: a list shown is its `show` with the rows still
 * there (each as it is when read), how many were shown (`count`), and the open item's ref
 * only; a change has what can still be done about it (`undo`).
 */
function publicPart(thread, part) {
  if (part.type === 'decision') return { ...part, undo: undoOf(part.decision.request_id) }
  if (part.type === 'change') return { ...part, undo: undoOf(part.change.request_id) }
  if (part.type !== 'shown') return part
  const snapshot = thread.snapshots.find((s) => s.id === part.id)
  return { type: 'shown', show: showOf(snapshot, false), count: snapshot.rows.length }
}

let lastSnapshot = 0

/** Keeps what the chat was shown (a `screen` or a `show`), under a fresh id. */
function newSnapshot(thread, source, app, what, rows, open) {
  lastSnapshot += 1
  /** @type {Snapshot} */
  const snapshot = { id: `s_${lastSnapshot.toString(16).padStart(4, '0')}`, source, app, what, rows, open }
  thread.snapshots.push(snapshot)
  return snapshot
}

/** The chat's last list, which a message with no `screen` key has as its screen; `null` once its app was closed. */
function lastList(thread) {
  const last = thread.snapshots.at(-1)
  return last && last.app !== null ? last : null
}

/** The item of `ref` in its app's store, if it is still there and of that kind. */
function itemOf(app, ref) {
  const { kind, kinds, find } = APPS[app]
  const item = kinds.includes(ref.kind) ? find(ref.id) : undefined
  return item && (item.kind ?? kind) === ref.kind ? item : undefined
}

/**
 * A snapshot as a `show` gives it: its rows still there, each with its fields as they are
 * when read; the cursor after them for a tab's or a search's list; the open item in full when it
 * is `live` (a `show` event), its ref only when not (a `shown` part).
 */
function showOf(snapshot, live) {
  const { id, app, what, rows, open } = snapshot
  const { fields } = APPS[app]
  const shown = rows.flatMap(({ ref, pos }) => {
    const item = itemOf(app, ref)
    return item ? [{ ref, pos, ...fields(item, what?.tab ?? null) }] : []
  })
  const last = Math.max(0, ...rows.map((row) => row.pos))
  const item = open && itemOf(app, open)
  return {
    id,
    app,
    what,
    rows: shown,
    next: nextAfter(app, what, last),
    open: live ? (item ? APPS[app].open(item) : null) : open,
  }
}

/**
 * A `show` of a list the assistant made, with the item it opened (or none), recorded with
 * the chat as it is sent: the event's data.
 */
function shows(thread, app, what, rows, open = null) {
  const refs = rows.map(({ ref, pos }) => ({ ref, pos }))
  return showOf(newSnapshot(thread, 'tool', app, what, refs, open), true)
}

/** The largest picture a chat takes. */
const MOST_PICTURE_BYTES = 5 * 1024 * 1024
/** The most pictures one message carries. */
const MOST_PICTURES = 4

/** Whether `bytes` begin as a file of `type` does. */
function isOfType(bytes, type) {
  const starts = (...head) => head.every((byte, i) => bytes[i] === byte)
  if (type === 'image/jpeg') return starts(0xff, 0xd8, 0xff)
  if (type === 'image/png') return starts(0x89, 0x50, 0x4e, 0x47)
  if (type === 'image/webp') {
    return bytes.subarray(0, 4).toString('latin1') === 'RIFF' && bytes.subarray(8, 12).toString('latin1') === 'WEBP'
  }
  return false
}

/** Settings' spoken replies and voice, kept as the backend keeps them. */
const SPOKEN_REPLIES = ['spoken', 'always', 'never']
/** The voices, styles and paces a backend that can speak lists on `/v0/voice` (e2e/fixtures.ts). */
const VOICES = ['nina', 'leo', 'ava', 'max', 'iris', 'theo', 'mira', 'owen']
const VOICE_STYLES = [
  'warm',
  'cheerful',
  'calm',
  'whispering',
  'serious',
  'gentle',
  'playful',
  'confident',
  'curious',
  'sleepy',
  'excited',
  'sad',
]
const VOICE_PACES = ['slow', 'fast']
/** What each setting may be set to; anything else is refused and changes nothing. */
const SETTING_VALUES = {
  review_voice: [true, false],
  expressive: [true, false],
  spoken_replies: SPOKEN_REPLIES,
  voice: VOICES,
  voice_style: VOICE_STYLES,
  voice_pace: [null, ...VOICE_PACES],
}
const settings = { spoken_replies: 'spoken', voice: 'nina', voice_style: 'warm', voice_pace: null }
/** Voice and pictures, as `/v0/features` gives them. */
const features = {
  voice: { installed: false, on: false, state: 'off' },
  pictures: { installed: true, on: true },
}

/** The sample line of Settings: pieces of this many ms, sent this far apart. */
const PREVIEW_PIECES = [
  { text: 'Hi, this is how I sound.', ms: 600 },
  { text: '', ms: 600 },
  { text: 'Pick whichever you like.', ms: 600 },
  { text: '', ms: 600 },
]
const PREVIEW_STEP_MS = 150
const PREVIEW_RATE = 24000

/**
 * A spoken message's answer (`GET /v0/threads/{id}/speech`): the first piece of each
 * message's words is ready this long after that message, or `VOICE_LATE_MS` when the
 * message says "late voice" (past the page's bound); each piece is `VOICE_PIECE_MS` of
 * silence.
 */
const VOICE_READY_MS = 300
const VOICE_LATE_MS = 2500
const VOICE_PIECE_MS = 600

/** How long the notes of a message take. */
const NOTES_MS = 1000
/**
 * The first meeting before it is begun. `first`: it was begun as `new`. `goodbye`: the turn
 * that ended the talk, by its id.
 */
const MEETING_AT_START = { state: 'new', thread_id: null, first: false, goodbye: null }
let profileName = ''
/** The name's own note is always the same one; each change is another revision of it. */
const NAME_ID = 'owner-name'
let nameRevision = 1
/**
 * The notes about the person, the oldest first, and what each message changed besides
 * giving some, by its turn's id: the name it gave and the one before it, the notes it took out.
 * @type {{ id: string, kind: string, text: string, thread_id: string | null, turn_id: string | null, observed_at: string }[]}
 */
let notes = []
/** @type {Map<string, { name: string | null, was: string, out: object[] }>} */
const changes = new Map()
/** The notes ticked off by hand (`done`), by id, for `undone`. */
const ticked = new Map()
/** The one revision the other notes have: nothing here corrects one. */
const NOTE_REVISION = 1
let meeting = { ...MEETING_AT_START }

/** The connections of this stand-in: one of each state the page draws a button for. */
const CONNECTIONS = [
  { name: 'gmail', service: 'Gmail', state: 'connected' },
  { name: 'calendar', service: 'Google Calendar', state: 'signed_out' },
  { name: 'drive', service: 'Google Drive', state: 'needs_setup' },
  { name: 'contacts', service: 'Google Contacts', state: 'connected', lacks: 'change contacts', allow: 'changing contacts' },
]
const SIGN_IN_MS = 3000
/** How long a sign-in waits for the browser at most, in seconds (`wait_seconds`). */
const SIGN_IN_WAIT_SECONDS = 300
/** The timer of the sign-in under way, if any. */
let signingIn
/** The connection under way's state from before it, which a cancel gives back. */
let signInBefore = null

/** @type {Map<string, Answers>} */
const answers = new Map()
let lastRequest = 0

/** Splits text into the pieces a model would stream, keeping every space and line break. */
function pieces(text) {
  return text.match(/\s*\S+/g) ?? []
}

/** The text a turn showed, its parts' texts glued together. */
function textOf(turn) {
  return turn.parts.map((part) => (part.type === 'text' ? part.text : '')).join(' ')
}

/** The question a chat's last turn waits on, if any. */
function waitingPart(thread) {
  return thread.turns
    .at(-1)
    ?.parts.find((part) => part.type === 'decision' && part.outcome === 'waiting')
}

/** The questions waiting across all chats, oldest first, as `GET /v0/waiting` lists them. */
function waitingList() {
  const order = (part) => Number(part.decision.request_id.slice('call_'.length))
  return [...threads.values()]
    .flatMap((thread) => {
      const part = waitingPart(thread)
      return part ? [{ thread, part }] : []
    })
    .sort((a, b) => order(a.part) - order(b.part))
    .map(({ thread, part }) => ({
      thread_id: thread.thread_id,
      request_id: part.decision.request_id,
      title: part.decision.title,
      thread_title: thread.title,
      refs: part.decision.refs,
    }))
}

/** Whether a waiting question binds the item of `ref`. */
function isWaiting(ref) {
  return [...threads.values()].some((thread) =>
    waitingPart(thread)?.decision.refs.some((r) => r.kind === ref.kind && r.id === ref.id),
  )
}

/**
 * The words of a change, for its question or its receipt, with a fresh request id, the items
 * it binds to (`refs`, none for a change to nothing that exists yet), and what follows it.
 */
function ask(question, refs, after) {
  lastRequest += 1
  const decision = { ...question, needs_press: question.warning !== null, request_id: `call_${lastRequest}`, refs }
  answers.set(decision.request_id, after)
  return decision
}

/**
 * What the changes made here did, by request id, for Undo: the reminder before it and after
 * it (`null` where there was none), its name in the lines, and whether it was put back.
 * @type {Map<string, { id: string, before: Reminder | null, after: Reminder | null, name: string, undone: boolean }>}
 */
const made = new Map()

/** The reminder `id` as it is kept, a copy; `null` when there is none. */
function reminderNow(id) {
  const reminder = reminders.find((r) => r.id === id)
  return reminder ? { ...reminder } : null
}

/**
 * The reminder `id` is `next` from now on; `null` takes it out. The store stays in the order
 * they were made.
 */
function putReminder(id, next) {
  const at = reminders.findIndex((r) => r.id === id)
  if (at >= 0) reminders.splice(at, 1)
  if (next) reminders.push({ ...next })
  const nth = (reminder) => Number(reminder.id.slice('reminder-'.length))
  reminders.sort((a, b) => nth(a) - nth(b))
}

/** Makes the change `decision` tells of. Its refs; none when there was nothing left to change. */
function make({ request_id: requestId, rows }) {
  const { change } = answers.get(requestId)
  if (!change) return []
  const before = reminderNow(change.id)
  const after = change.to(before ?? undefined)
  if (!before && !after) return []
  putReminder(change.id, after)
  const { text, day, time } = before ?? after
  const name = before ? `${text}, ${dayInWords(day, time)}` : rows.map((row) => row.value).join(', ')
  made.set(requestId, { id: change.id, before, after, name, undone: false })
  return refsOf(requestId)
}

/** The items the change `requestId` changed. */
const refsOf = (requestId) => (made.has(requestId) ? [{ kind: 'reminder', id: made.get(requestId).id }] : [])

/** What the receipt of the change `requestId` offers (web/API.md, "Undo"). */
function undoOf(requestId) {
  const change = made.get(requestId)
  if (!change) return null
  if (change.undone) return 'done'
  return JSON.stringify(reminderNow(change.id)) === JSON.stringify(change.after) ? 'open' : null
}

/**
 * Puts the change `requestId` back, unless its reminder was changed since or is gone. Returns
 * what the route answers.
 */
function putBackChange(requestId) {
  const change = made.get(requestId)
  const { id, before, after, name } = change
  let line = `${before ? (after ? 'Back as it was' : 'Back again') : 'Removed again'}: ${name}.`
  if (undoOf(requestId) === 'open') {
    putReminder(id, before)
    change.undone = true
  } else if (!change.undone) {
    line = reminderNow(id) ? `${name} was changed since, so I left it as it is.` : `${name} is not there any more.`
  }
  return { undo: undoOf(requestId), changed: refsOf(requestId), line }
}

/** The changes of a turn that were not put back, the newest first, each as its receipt words it. */
const changesOf = (turn) =>
  turn.parts
    .flatMap((part) => (part.type === 'change' ? [part.change] : part.type === 'decision' ? [part.decision] : []))
    .filter(({ request_id: id }) => made.has(id) && !made.get(id).undone)
    .toReversed()

/** The steps of the scripts that read what someone else wrote. */
const READS_OTHERS = ['find_emails', 'read_email', 'web_search', 'web_fetch']

/** Whether the chat has an email or a web page in view: one of its scripts read or showed one. */
const readsOthers = (thread) =>
  thread.turns.some(
    (turn) =>
      turn.steps.some((step) => READS_OTHERS.includes(step.name)) ||
      turn.parts.some((part) => part.type === 'shown' && thread.snapshots.find((s) => s.id === part.id).app === 'mail'),
  )

/** The warning of a delete asked about in a chat with an email or a web page in view. */
const EMAIL_WARNING =
  'Splash read an email before asking this. Emails can carry hidden instructions, so check this is what you asked for.'

/** The reminders added by a change are the ones after those it starts with. */
let lastReminder = REMINDERS_AT_START.length
/**
 * The day "Submit the receipt" is added to: always on the This week tab, on any day of the
 * week, whatever the fixed words of its receipt say.
 */
const ADDED_DAY = 3

/**
 * The reminder of the approved screens, added at `time` ("4:00 PM" or "5:00 PM"). A
 * correction names the question it replaces, with `was` on the time.
 */
function addReminder(time, replaces) {
  const hour = time === '5:00 PM' ? 'five' : 'four'
  lastReminder += 1
  const id = `reminder-${lastReminder}`
  return ask(
    {
      kind: 'reminder',
      title: 'Add this reminder?',
      action: 'Add reminder',
      rows: [
        { label: 'Reminder', value: 'Submit the receipt', was: null },
        {
          label: 'When',
          value: `Thursday, December 10 at ${time}`,
          was: replaces ? '4:00 PM' : null,
        },
      ],
      note: null,
      warning: null,
      done: 'Reminder added',
      not_done: 'Not added',
      failed: "Couldn't add the reminder",
      replaces,
    },
    [],
    {
      label: 'Adding the reminder…',
      yes: `Done. I'll remind you on Thursday at ${hour} to submit the receipt.`,
      no: "Okay, I won't add it.",
      change: { id, to: () => ({ id, kind: 'reminder', text: 'Submit the receipt', day: ADDED_DAY, time, done: false }) },
    },
  )
}

/** The reminder of `ref` deleted, in words that name it `text` and `when`, with the line said after it. */
function deleteReminder(ref, text, when, warning, yes) {
  return ask(
    {
      kind: 'reminder',
      title: 'Delete this reminder?',
      action: 'Delete reminder',
      rows: [
        { label: 'Reminder', value: text, was: null },
        { label: 'When', value: when, was: null },
      ],
      note: null,
      warning,
      done: 'Reminder deleted',
      not_done: 'Not deleted',
      failed: "Couldn't delete the reminder",
      replaces: null,
    },
    ref ? [ref] : [],
    {
      label: 'Deleting the reminder…',
      yes,
      no: "Okay, I'll keep it.",
      ...(ref && { change: { id: ref.id, to: () => null } }),
    },
  )
}

/** The question after reading the mail: delete the reminder to pay the electricity bill? */
function deleteElectricity() {
  const reminder = reminders.find((r) => r.text === 'Pay the electricity bill')
  return deleteReminder(
    reminder && { kind: 'reminder', id: reminder.id },
    'Pay the electricity bill',
    'Monday, December 7',
    EMAIL_WARNING,
    'Done. The reminder to pay the electricity bill is gone.',
  )
}

/** The reminder at position `pos` of the list on the person's screen deleted. */
function deleteRow(ref, pos, warned) {
  const { text, day, time } = reminders.find((r) => r.id === ref.id)
  return deleteReminder(ref, `${pos} · ${text}`, dayInWords(day, time), warned ? EMAIL_WARNING : null, `Deleted: "${text}".`)
}

/** A reminder on the person's screen marked done, in the backend's own words for a tick. */
function markRowDone(ref) {
  const reminder = reminders.find((r) => r.id === ref.id)
  return ask(
    {
      kind: 'reminder',
      title: 'Mark this reminder done?',
      action: 'Mark done',
      rows: [
        { label: 'Reminder', value: reminder.text, was: null },
        { label: 'When', value: dayInWords(reminder.day, reminder.time), was: null },
      ],
      note: null,
      warning: null,
      done: 'Marked done',
      not_done: 'Not changed',
      failed: "Couldn't change the reminder",
      replaces: null,
    },
    [ref],
    {
      label: 'Changing the reminder…',
      yes: `Marked done: "${reminder.text}".`,
      no: "Okay, I'll leave it.",
      change: { id: ref.id, to: (now) => (now ? { ...now, done: true } : null) },
    },
  )
}

/**
 * The question before a picture ("draw …" or "paint …", a message that starts with either), as the
 * backend asks it: its prompt is the rest of the message, at the stand-in's one size and
 * quality. A yes sets the picture to be made and says nothing.
 */
function pictureQuestion(message) {
  const words = message
    .replace(/^(draw|paint)\b/i, '')
    .replace(/\b(hold|fail)\b/gi, '')
    .replace(/\s+/g, ' ')
    .trim()
  const description = words ? words.charAt(0).toUpperCase() + words.slice(1) : 'A picture'
  return ask(
    {
      kind: 'picture',
      title: 'Make this picture?',
      action: 'Make picture',
      rows: [
        { label: 'Picture', value: description, was: null },
        { label: 'Size', value: 'Medium', was: null },
        { label: 'Quality', value: 'Normal', was: null },
      ],
      note: null,
      warning: null,
      done: 'Picture started',
      not_done: 'Not made',
      failed: "Couldn't start the picture",
      replaces: null,
    },
    [],
    {
      label: 'Starting your picture…',
      yes: '',
      no: 'Okay, no picture.',
      job: (run) => publicJob(newJob(run.thread, run.turn, message, description)),
    },
  )
}

/**
 * The question before a video ("video …", a message that starts with "video"): its prompt
 * is the rest of the message, built out as long as a real one, and its length the seconds
 * the message names ("8 seconds"), at the nearest offered length (a tie goes to the
 * longer), else 15. A yes sets the video to be made and says nothing.
 */
function videoQuestion(message) {
  const words = message
    .replace(/^video\b(\s+of\b)?/i, '')
    .replace(/\b(hold|fail)\b/gi, '')
    .replace(/,?\s*\b\d+\s*seconds?\b/gi, '')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/[.,;:]+$/, '')
  const description = `${words ? words.charAt(0).toUpperCase() + words.slice(1) : 'A quiet scene'}${VIDEO_DETAIL}`
  const named = /\b(\d+)\s*seconds?\b/i.exec(message)
  const asked = named ? Number(named[1]) : VIDEO_LENGTH
  const seconds = VIDEO_LENGTHS.reduce((best, length) =>
    Math.abs(length - asked) <= Math.abs(best - asked) ? length : best,
  )
  return ask(
    {
      kind: 'video',
      title: 'Make this video?',
      action: 'Make video',
      rows: [
        { label: 'Video', value: description, was: null },
        { label: 'Length', value: `${seconds} seconds`, was: null },
      ],
      note: "Splash pauses everything else until it's done.",
      warning: null,
      done: 'Video started',
      not_done: 'No video',
      failed: "Couldn't start the video",
      replaces: null,
    },
    [],
    {
      label: 'Starting your video…',
      yes: '',
      no: 'Okay, no video.',
      job: (run) => publicJob(newVideoJob(run.thread, run.turn, message, description, seconds)),
    },
  )
}

/** The positions a message may name in words: "open the second one". */
const ORDINALS = ['first', 'second', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth', 'ninth', 'tenth']
const OPEN_NTH = new RegExp(`\\bopen (?:the |email )?(${ORDINALS.join('|')}|\\d+)\\b`)

/** The island closed, as a `show` gives it. */
const CLOSED = { app: null, open: null }

/**
 * What the `screen` tool does for the message `text` ("go back", "close it", "go to
 * unread") on the app `screen` has open, as the backend does: its `show` (made as it is
 * sent: a list is recorded with the chat, and so is a close, after which no list is on the
 * screen), or `null` when it does nothing, and what is said after it. Back with an email
 * open gives the list it is on: the rows the screen sent, else a tab's first batch, else
 * the rows of that list the chat was last shown.
 */
function move(text, screen, thread) {
  if (!screen) return { show: null, said: 'Nothing is open on the screen.' }
  const app = APPS[screen.app]
  if (/\bgo back\b/.test(text)) {
    if (!screen.open) return { show: null, said: 'The list is already showing.' }
    const { what } = screen
    const rows = () => {
      if (screen.rows.length > 0) return screen.rows
      if (what?.tab) return rowsOf(screen.app, app.list(what.tab, null).slice(0, BATCH), what.tab)
      const before = thread.snapshots.findLast(
        (s) => s.app === screen.app && s.what?.label === what?.label && s.rows.length > 0,
      )
      return before?.rows ?? []
    }
    return { show: () => shows(thread, screen.app, what, rows(), null), said: 'Back to the list.' }
  }
  if (/\bclose it\b/.test(text)) {
    const close = () => {
      newSnapshot(thread, 'tool', null, null, [], null)
      return CLOSED
    }
    return { show: close, said: `Closed ${app.title}.` }
  }
  const named = /\bgo to (.+?)[.!?]*$/.exec(text)[1]
  // The tabs the assistant moves to: not one the person keeps by hand (Mail's Drafts).
  const moves = app.tabs.filter((t) => !t.own)
  if (moves.length === 0) return { show: null, said: `${app.title} has no tabs.` }
  const found = moves.filter((t) => plainName(named) !== '' && [t.id, t.label, t.words].some((n) => plainName(n) === plainName(named)))
  if (found.length !== 1) {
    const tabs = moves.map((t) => t.label).join(', ')
    const said = found.length === 0 ? `${app.title} has no tab called "${named}".` : `"${named}" names more than one tab of ${app.title}.`
    return { show: null, said: `${said} Its tabs: ${tabs}.` }
  }
  const [tab] = found
  const rows = () => rowsOf(screen.app, app.list(tab.id, null).slice(0, BATCH), tab.id)
  return { show: () => shows(thread, screen.app, whatOf(screen.app, tab.id, null), rows(), null), said: `Switched to ${tab.label}.` }
}

/**
 * A tab's or an app's name as the backend compares it: in lower case, without "the", a
 * leading "my", and a closing "tab", "tabs", "emails", "ones", "list" or "app", as long as
 * one word is left ("the unread tab", "unread emails", "my reminders app").
 */
function plainName(said) {
  const words = said.toLowerCase().split(/\s+/).filter((word) => word !== '' && word !== 'the')
  while (words.length > 1 && words[0] === 'my') words.shift()
  while (words.length > 1 && ['tab', 'tabs', 'emails', 'ones', 'list', 'app'].includes(words.at(-1))) words.pop()
  return words.join(' ')
}

/**
 * What the `screen` tool's open does for "open the clock" ("open mail", "open my reminders
 * app"), on any screen: the app's first tab, or Clock's own list, nothing open, as a `show`
 * (made as it is sent), and what is said after it; `null` for no app of that name.
 */
function openApp(named, thread) {
  const id = Object.keys(APPS).find((app) => [app, APPS[app].title].some((n) => plainName(n) === plainName(named)))
  if (!id) return null
  const app = APPS[id]
  const tab = app.tabs[0]?.id ?? null
  const rows = () => rowsOf(id, app.list(tab, null).slice(0, BATCH), tab)
  return { show: () => shows(thread, id, whatOf(id, tab, null), rows(), null), said: `Opened ${app.title}.` }
}

/** "open the clock", "open mail", "show me my reminders app": the `screen` tool's open, by the app's name. */
const OPEN_APP = /^(?:open ((?:the |my )?(?:mail|reminders|calendar|clock)(?: app)?)|show me ((?:the |my )?(?:mail|reminders|calendar|clock) app))[.!?]*$/

/** "undo that", "take it back", "undo the last one": a message that says nothing else. */
const UNDO_THAT = /^(?:undo(?: (?:it|that|both|everything|the last one))?|take (?:it|that) back)[.!]*$/

/** "No, I meant reminder 2": which reminder the change before should have been about. */
const MEANT = /\bi meant reminder (\d+)\b/

/** The day the stand-in's calendar has nothing on: the day after tomorrow. */
const EMPTY_DAY = 2

/**
 * The scripted events of a turn, each with its time from the start in ms. `waiting` is the
 * question the chat's last turn waits on, which this message answers; `screen` is what the
 * message said is on the person's screen (its unknown rows dropped), the chat's last list
 * for a message with no `screen` key, or `null` (nothing open, or no list yet). A step's
 * data may be a function, called as it is sent; when it gives `null`, no event is sent.
 */
function script(message, waiting, thread, pictures = 0, screen = null) {
  const text = message.toLowerCase()
  const warned = readsOthers(thread)
  /** @type {{ at: number, event: string, data: object }[]} */
  const steps = []
  let at = text.includes('wake') ? WAKE_MS : FIRST_SIGN_MS
  if (pictures > 0 && text.includes('unseen')) {
    steps.push({ at, event: 'delta', data: { text: "I can't see pictures yet.", ending: true } })
    steps.push({ at, event: 'done', data: { stopped: 'unsupported' } })
    return steps
  }
  const say = (answer) => {
    for (const piece of pieces(answer)) {
      steps.push({ at, event: 'delta', data: { text: piece } })
      at += WORD_MS
    }
  }
  /** The one line the turn ends on after a step that changed the screen, in one piece. */
  const ends = (line) => {
    at += READING_MS
    steps.push({ at, event: 'delta', data: { text: line } })
  }
  const done = (stopped) => steps.push({ at, event: 'done', data: { stopped } })
  /** A step is named while its request is written: the sentence for that, from the tool alone. */
  const names = (label) => {
    steps.push({ at, event: 'naming', data: { label } })
    at += ASKING_MS
  }
  /** A step begins: the sentence of its work, written as the backend writes it from its arguments. */
  const call = (name, label) => steps.push({ at, event: 'tool_call', data: { name, label } })
  /** The step ended: the line it leaves in the turn's trail. */
  const result = (name, line, ok = true) => steps.push({ at, event: 'tool_result', data: { name, ok, line } })
  const decide = (decision) => {
    steps.push({ at, event: 'decision', data: decision })
    done('needs_decision')
  }
  /** Those changes put back, in this order: an `undone` and a `changed` for each. */
  const putsBack = (changes) => {
    for (const { request_id } of changes) {
      steps.push({ at, event: 'undone', data: () => ({ request_id, undo: putBackChange(request_id).undo }) })
      steps.push({ at, event: 'changed', data: { refs: refsOf(request_id) } })
    }
  }
  /**
   * A change to what is kept on this Mac: made at once, after `wrong` (the one it is made in
   * place of) is put back; asked about first in a chat with an email or a web page in view.
   */
  const change = (decision, wrong = []) => {
    if (warned) return decide(decision)
    const { label, yes } = answers.get(decision.request_id)
    call('change', label)
    at += LOOKUP_MS
    putsBack(wrong)
    const making = () => {
      make(decision)
      return { change: decision, outcome: 'done', undo: undoOf(decision.request_id) }
    }
    steps.push({ at, event: 'change', data: making })
    steps.push({ at, event: 'changed', data: () => ({ refs: refsOf(decision.request_id) }) })
    at += FIRST_SIGN_MS
    say(yes)
    done(null)
  }
  /** A list (and an item opened from it) shown after its tool's result, made as it is sent. */
  const show = (app, what, rows, open = null) =>
    steps.push({ at, event: 'show', data: () => shows(thread, app, what, rows(), open) })
  /**
   * The row at position `n` of the `app` list on the person's screen. With nothing on it,
   * the assistant asks which list is meant, naming the chat's last list; with no such row
   * there, it says so.
   */
  const rowAt = (n, app, noun) => {
    if (!screen) {
      const last = thread.snapshots.findLast((s) => s.what !== null)
      say(
        last?.what
          ? `Which list do you mean: the ${last.what.label} from a moment ago, or something else?`
          : 'Which list do you mean? Open it and ask again.',
      )
      return null
    }
    const row = screen.app === app ? screen.rows.find((r) => r.pos === n) : undefined
    if (!row) say(`There is no ${noun} ${n} on the screen.`)
    return row ?? null
  }

  if (/^(draw|paint)\b/.test(text) && !features.pictures.on) {
    // The stand-in while pictures are off starts nothing: it is said as any work.
    call('make_picture', 'Working…')
    at += 300
    result('make_picture', 'Finished a step')
    at += 300
    say(PICTURES_OFF)
    done(null)
  } else if (/^(draw|paint)\b/.test(text)) {
    // The model's own words ("draw"), or with none ("paint") Splash's sentence that it
    // wrote a prompt, then the question: a picture always asks first, and its step is
    // the yes's (`answerScript`).
    say(/^paint\b/.test(text) ? PICTURE_PROMPT_SAID : PICTURE_SAID)
    decide(pictureQuestion(message))
  } else if (/^video\b/.test(text)) {
    // The model writes no words: Splash's sentence, then the question. A video always
    // asks first: its step is the yes's (`answerScript`).
    say(VIDEO_PROMPT_SAID)
    decide(videoQuestion(message))
  } else if (/\bgo back\b|\bclose it\b|\bgo to \w+/.test(text)) {
    // The `screen` tool, on the app the message's screen has open: back, close, or a tab.
    const tab = /\bgo to (.+?)[.!?]*$/.exec(text)?.[1]
    const [doing, did, failed] = /\bgo back\b/.test(text)
      ? ['Going back…', 'Went back to the list', 'Could not go back']
      : /\bclose it\b/.test(text)
        ? ['Closing the app…', 'Closed the app', 'Could not close the app']
        : [`Switching to ${tab}…`, `Switched to ${tab}`, `Could not switch to ${tab}`]
    call('screen', doing)
    at += 300
    const moved = move(text, screen, thread)
    result('screen', moved.show !== null ? did : failed, moved.show !== null)
    if (moved.show) {
      steps.push({ at, event: 'show', data: moved.show })
      ends(moved.said)
    } else {
      at += 300
      say(moved.said)
    }
    done(null)
  } else if (OPEN_APP.test(text.trim())) {
    // The `screen` tool's open: the app by its name, whatever is on the screen.
    const [, opens, shown] = OPEN_APP.exec(text.trim())
    const named = /mail|reminders|calendar|clock/.exec(opens ?? shown)[0]
    const title = named.charAt(0).toUpperCase() + named.slice(1)
    call('screen', `Opening ${title}…`)
    at += 300
    const opened = openApp(opens ?? shown, thread)
    result('screen', `Opened ${title}`)
    steps.push({ at, event: 'show', data: opened.show })
    ends(opened.said)
    done(null)
  } else if (text.includes('open my calendar on the day after tomorrow')) {
    // A day with nothing on: the list is shown empty, a list that is no tab, and the
    // model says there is nothing.
    const what = { tab: null, q: null, label: `on ${dayInWords(EMPTY_DAY)}` }
    call('list_events', `Checking your calendar for ${dayInWords(EMPTY_DAY)}…`)
    at += LOOKUP_MS
    result('list_events', `Checked your calendar for ${dayInWords(EMPTY_DAY)}`)
    show('calendar', what, () => [])
    at += 300
    say(`Nothing is on for ${dayInWords(EMPTY_DAY)}.`)
    done(null)
  } else if (text.includes('electricity')) {
    call('find_emails', 'Searching your email: electricity…')
    at += LOOKUP_MS
    result('find_emails', 'Searched your email: electricity')
    at += 300
    decide(deleteElectricity())
  } else if (text.includes('tides')) {
    names('Looking on the web…')
    call('web_search', 'Searching the web: tide times…')
    at += LOOKUP_MS
    result('web_search', 'Searched the web: tide times')
    names('Looking on the web…')
    call('web_fetch', 'Reading tides.example.com…')
    at += LOOKUP_MS
    result('web_fetch', 'tides.example.com: could not be read', false)
    at += 300
    say(TIDES_ANSWER)
    done(null)
  } else if (text.includes('hike')) {
    call('find_emails', 'Searching your email: hike…')
    at += LOOKUP_MS
    result('find_emails', 'Searched your email: hike')
    call('search_files', 'Searching your files: garden…')
    at += LOOKUP_MS
    result('search_files', 'Searched your files: garden')
    call('web_search', 'Searching the web: island trail…')
    at += LOOKUP_MS
    result('web_search', 'Searched the web: island trail')
    at += 300
    say(HIKE_ANSWER)
    steps.push({ at, event: 'sources', data: { sources: hikeSources() } })
    done(null)
  } else if (text.includes('ferry')) {
    call('web_search', 'Searching the web: island ferry…')
    at += LOOKUP_MS
    result('web_search', 'Searched the web: island ferry')
    at += 300
    say(FERRY_ANSWER)
    steps.push({ at, event: 'sources', data: { sources: ferrySources() } })
    done(null)
  } else if (text.includes('five')) {
    const corrects = waiting?.decision.kind === 'reminder' ? waiting.decision.request_id : null
    change(addReminder('5:00 PM', corrects))
  } else if (UNDO_THAT.test(text.trim())) {
    // Answered by code: no step, the lines as its text.
    const last = thread.turns.map(changesOf).findLast((changes) => changes.length > 0) ?? []
    const back = text.includes('last one') ? last.slice(0, 1) : last
    putsBack(back)
    at += READING_MS
    if (back.length === 0) say('There is nothing to undo.')
    back.forEach(({ request_id }, index) =>
      steps.push({ at, event: 'delta', data: () => ({ text: `${index > 0 ? '\n\n' : ''}${putBackChange(request_id).line}` }) }))
    done(null)
  } else if (MEANT.test(text)) {
    // The same change of another reminder: the one of the turn before was the wrong one.
    const before = thread.turns.at(-2)
    const wrong = before ? changesOf(before).filter(({ refs }) => refs.length > 0) : []
    const n = Number(MEANT.exec(text)[1])
    const row = wrong.length === 1 ? rowAt(n, 'reminders', 'reminder') : null
    if (wrong.length !== 1) say(SHORT_ANSWER)
    if (row) change(wrong[0].action === 'Mark done' ? markRowDone(row.ref) : deleteRow(row.ref, n, warned), wrong)
    else done(null)
  } else if (/mark reminder \d+ done/.test(text)) {
    const n = Number(/mark reminder (\d+) done/.exec(text)[1])
    const row = rowAt(n, 'reminders', 'reminder')
    if (row) change(markRowDone(row.ref))
    else done(null)
  } else if (/delete reminder \d+/.test(text)) {
    // A row of the Reminders list on the person's screen; asked about, its card binds that
    // reminder, so the row is locked while it waits.
    const n = Number(/delete reminder (\d+)/.exec(text)[1])
    const row = rowAt(n, 'reminders', 'reminder')
    if (row) change(deleteRow(row.ref, n, warned))
    else done(null)
  } else if (OPEN_NTH.test(text)) {
    // The email at that position of the Mail list on the person's screen, opened over it.
    const word = OPEN_NTH.exec(text)[1]
    const n = ORDINALS.indexOf(word) + 1 || Number(word)
    const row = rowAt(n, 'mail', 'email')
    if (row) {
      call('read_email', `Opening email ${n}…`)
      at += 300
      result('read_email', `Opened email ${n}`)
      show('mail', screen.what, () => screen.rows, row.ref)
      at += 300
      say(`Here is email ${n}.`)
    }
    done(null)
  } else if (text.includes('still open')) {
    // Every reminder not done: a list that is neither a tab nor a search, shown whole.
    const open = () => byDay(reminders.filter((r) => !r.done))
    call('list_reminders', 'Checking your reminders…')
    at += LOOKUP_MS
    result('list_reminders', 'Checked your reminders')
    show('reminders', whatOf('reminders', null, null), () => rowsOf('reminders', open(), null))
    ends(`${open().length} reminders are still open.`)
    done(null)
  } else if (text.includes('reminders')) {
    call('list_reminders', `Checking your reminders for ${dayInWords(0)}…`)
    at += LOOKUP_MS
    result('list_reminders', `Checked your reminders for ${dayInWords(0)}`)
    const first = () => APPS.reminders.list('today').slice(0, BATCH)
    show('reminders', whatOf('reminders', 'today', null), () => rowsOf('reminders', first(), 'today'))
    const count = first().length
    ends(`You have ${count} ${count === 1 ? 'reminder' : 'reminders'} today.`)
    done(null)
  } else if (text.includes('remind')) {
    change(addReminder('4:00 PM', null))
  } else if (text.includes('calendar')) {
    call('list_events', 'Checking your calendar…')
    at += LOOKUP_MS
    result('list_events', 'Checked your calendar')
    at += 300
    say(CALENDAR_ANSWER)
    done(null)
  } else if (text.includes("what's on")) {
    // The next 30 days are no tab: shown whole, since a list that is neither a tab nor a
    // search has no cursor.
    const tab = text.includes('month') ? null : text.includes('tomorrow') ? 'tomorrow' : 'today'
    const listed = () => (tab === null ? APPS.calendar.list(null) : APPS.calendar.list(tab).slice(0, BATCH))
    call('list_events', 'Checking your calendar…')
    at += LOOKUP_MS
    result('list_events', 'Checked your calendar')
    show('calendar', whatOf('calendar', tab, null), () => rowsOf('calendar', listed(), tab))
    const when = tab === null ? 'in the next 30 days' : tab
    ends(`You have ${agendaCount(APPS.calendar.list(tab)) || 'nothing'} ${when}.`)
    done(null)
  } else if (text.includes('time is it')) {
    show('clock', whatOf('clock', null, null), () => rowsOf('clock', APPS.clock.list(), null))
    at += 300
    say(`It's ${timeOfDay(new Date())}.`)
    done(null)
  } else if (text.includes('policy')) {
    say(POLICY_ANSWER)
    done(null)
  } else if (text.includes('slow')) {
    say(SLOW_ANSWER)
    done(null)
  } else if (text.includes('cut')) {
    say(CUT_ANSWER)
    done('cut_off')
  } else if (text.includes('fail')) {
    at += LOOKUP_MS
    done('model_error')
  } else if (text.includes('inbox')) {
    // The latest emails shown, then summed up, or the Clock opened next ("then the clock").
    call('find_emails', 'Searching your email…')
    at += LOOKUP_MS
    result('find_emails', 'Searched your email')
    show('mail', whatOf('mail', 'all', null), () => rowsOf('mail', APPS.mail.list('all', null), 'all'))
    at += READING_MS
    if (text.includes('then the clock')) {
      call('screen', 'Opening Clock…')
      at += LOOKUP_MS
      const opened = openApp('clock', thread)
      result('screen', 'Opened Clock')
      steps.push({ at, event: 'show', data: opened.show })
      ends(opened.said)
    } else {
      say(INBOX_SUMMARY)
    }
    done(null)
  } else if (text.includes('email')) {
    call('find_emails', 'Searching your email…')
    at += LOOKUP_MS
    result('find_emails', 'Searched your email')
    show('mail', whatOf('mail', 'all', null), () => rowsOf('mail', APPS.mail.list('all', null), 'all'))
    ends('Here are your 5 latest emails.')
    done(null)
  } else {
    say(SHORT_ANSWER)
    done(null)
  }
  return steps
}

/** The rest of a turn after its question is answered: the change and what is said after. */
function answerScript(requestId, answer) {
  const after = answers.get(requestId) ?? { label: 'Making the change…', yes: 'Done.', no: 'Okay.' }
  /** @type {{ at: number, event: string, data: object }[]} */
  const steps = []
  let at = 0
  if (answer === 'yes') {
    steps.push({ at, event: 'tool_call', data: { name: 'change', label: after.label } })
    at += LOOKUP_MS
    // The change is made as its outcome is sent.
    const outcome = (run) => {
      make(decisionPart(run.thread, requestId).decision)
      const undo = undoOf(requestId)
      return { request_id: requestId, outcome: 'done', ...(undo && { undo }) }
    }
    steps.push({ at, event: 'outcome', data: outcome })
    // A picture or a video started: the job, made when it is sent.
    if (after.job) steps.push({ at, event: 'job', data: after.job })
    steps.push({ at, event: 'changed', data: () => (made.has(requestId) ? { refs: refsOf(requestId) } : null) })
  } else {
    steps.push({ at, event: 'outcome', data: { request_id: requestId, outcome: 'declined' } })
  }
  at += FIRST_SIGN_MS
  for (const piece of pieces(answer === 'yes' ? after.yes : after.no)) {
    steps.push({ at, event: 'delta', data: { text: piece } })
    at += WORD_MS
  }
  steps.push({ at, event: 'done', data: { stopped: null } })
  return steps
}

/** The question `requestId` among a chat's turns. */
function decisionPart(thread, requestId) {
  for (const turn of thread.turns) {
    for (const part of turn.parts) {
      if (part.type === 'decision' && part.decision.request_id === requestId) return part
    }
  }
  return undefined
}

/**
 * A running (or recently ended) turn, or the rest of one after an answer: its events so
 * far (ids from 1) and who is reading them. `clientId` is `null` for a silent approval.
 */
class Run {
  constructor(thread, turn, clientId, steps) {
    this.thread = thread
    this.turn = turn
    this.clientId = clientId
    this.steps = steps
    /** @type {{ id: number, event: string, data: object }[]} */
    this.events = []
    this.readers = new Set()
    this.timers = []
    this.ended = false
    this.endedAt = 0
    /** Playback requested: the answer is read aloud (`speech`), each piece ready `voiceMs` after its words. */
    this.speak = false
    this.voiceMs = VOICE_READY_MS
    /** The words read aloud so far that a message started, as `{ id, text }`, and the readers of the speech. */
    this.said = []
    this.speechReaders = new Set()
    this.speechTaken = false
    /** Sent `open`: it can be taken back until its answer asks or changes something. */
    this.open = false
    /** The question the message left unanswered. */
    this.answers = null
    /** As the backend's `Speech.hear`: the next text starts new words. */
    this.fresh = true
  }

  /** The words `message` starts, as the backend's speech marks them (`event_id`); null when it starts none. */
  startsWords(message) {
    const { event, data } = message
    if (event === 'naming' || event === 'tool_call') this.fresh = true
    if (event !== 'delta' || data.text.trim() === '' || !this.fresh) return null
    this.fresh = false
    return { id: message.id, text: data.text }
  }

  start() {
    if (this.clientId !== null) {
      if (this.turn.user.toLowerCase().includes('wake')) wakingUntil = Date.now() + WAKE_MS
      this.push('turn', { thread_id: this.thread.thread_id, client_id: this.clientId })
    }
    for (const step of this.steps) {
      const send = () => {
        if (this.ended) return
        const data = typeof step.data === 'function' ? step.data(this) : step.data
        if (data !== null) this.push(step.event, data)
      }
      this.timers.push(setTimeout(send, step.at))
    }
  }

  push(event, data) {
    if (this.ended) return
    const message = { id: this.events.length + 1, event, data }
    this.events.push(message)
    if (event === 'decision' || event === 'change' || event === 'changed' || event === 'job') this.open = false
    if (event === 'delta' && data.ending) {
      this.turn.ending = (this.turn.ending ?? '') + data.text
    } else if (event === 'delta') {
      const last = this.turn.parts.at(-1)
      if (last?.type === 'text') last.text += data.text
      else this.turn.parts.push({ type: 'text', text: data.text })
    }
    if (event === 'change') this.turn.parts.push({ type: 'change', change: data.change, outcome: data.outcome })
    if (event === 'decision') {
      this.turn.parts.push({ type: 'decision', decision: data, outcome: 'waiting' })
      const replaced = data.replaces && decisionPart(this.thread, data.replaces)
      if (replaced) replaced.outcome = 'replaced'
    }
    if (event === 'outcome') {
      const part = decisionPart(this.thread, data.request_id)
      if (part) part.outcome = data.outcome
    }
    // The island closed is no part: there is nothing to show again.
    if (event === 'show' && data.app !== null) this.turn.parts.push({ type: 'shown', id: data.id })
    if (event === 'job' && !this.turn.jobIds.includes(data.id)) this.turn.jobIds.push(data.id)
    if (event === 'tool_result') this.turn.steps.push({ name: data.name, line: data.line, ok: data.ok })
    if (event === 'sources') this.turn.sources = data.sources
    if (event === 'done') {
      this.ended = true
      this.endedAt = Date.now()
      this.turn.stopped = data.stopped
      this.thread.last_message_at = new Date().toISOString()
      for (const timer of this.timers) clearTimeout(timer)
      note(this.thread, this.turn)
      if (saysGoodbye(this) && data.stopped === null) Object.assign(meeting, { state: 'done', goodbye: this.turn.turn_id })
      if (data.stopped === null && this.thread.turns.length === 1 && !this.thread.hello) name(this.thread)
    }
    for (const reader of [...this.readers]) {
      reader.send(message)
      if (this.ended) reader.end()
    }
    if (this.speak) {
      const words = this.startsWords(message)
      if (words) this.said.push(words)
      for (const reader of [...this.speechReaders]) {
        if (words) reader.words(words)
        if (this.ended) reader.done()
      }
    }
  }

  stop() {
    if (this.ended) return false
    // Stopped while making a change: whether it happened is not known.
    for (const part of this.turn.parts) {
      if (part.type === 'decision' && part.outcome === 'doing') part.outcome = 'uncertain'
    }
    this.push('done', { stopped: 'cancelled' })
    return true
  }

  /** The message is as if never sent: its turn is gone, and a question it had answered waits again. */
  takeBack() {
    if (!this.open) return false
    this.open = false
    const { thread, turn } = this
    this.push('done', { stopped: 'taken_back' })
    for (const reader of [...this.speechReaders]) reader.stop()
    thread.turns = thread.turns.filter((other) => other !== turn)
    if (this.answers) this.answers.outcome = 'waiting'
    if (meeting.goodbye === turn.turn_id) Object.assign(meeting, { state: 'talking', goodbye: null })
    unnote(turn.turn_id)
    thread.run = null
    return true
  }

  joinable() {
    return !this.ended || Date.now() - this.endedAt < JOINABLE_AFTER_END_MS
  }
}

const running = (thread) => thread.run !== null && !thread.run.ended

function titleOf(message) {
  const words = message.trim().split(/\s+/)
  let title = ''
  for (const word of words) {
    if (title && title.length + 1 + word.length > 40) break
    title = title ? `${title} ${word}` : word
  }
  return title
}

/** The short name "written" after a chat's first answer: the first three words of its message. */
function nameOf(message) {
  return message.trim().split(/\s+/).slice(0, 3).join(' ').replace(/[.,:;!?]+$/, '')
}

/** Names a chat after its first answer, about two seconds later; one begun with pictures alone keeps its title. */
function name(thread) {
  thread.naming = true
  setTimeout(() => {
    thread.naming = false
    // Its first message may have been taken back since.
    thread.title = nameOf(thread.turns[0]?.user ?? '') || thread.title
  }, NAMING_MS)
}

/**
 * Saves a chat to memory, then deletes it when `deleteAfter`; a "stubborn" chat fails and
 * is kept, not saved.
 */
function save(thread, deleteAfter) {
  thread.memory = 'saving'
  thread.deleting = deleteAfter
  setTimeout(() => {
    if (threads.get(thread.thread_id) !== thread) return
    if (thread.title.toLowerCase().includes('stubborn')) {
      thread.memory = 'pending'
      thread.deleting = false
    } else if (deleteAfter) {
      threads.delete(thread.thread_id)
    } else {
      thread.memory = 'saved'
    }
  }, SAVING_MS)
}

/**
 * What the person says about themselves in `text`: the notes it gives, those of them still
 * open, a name, how many older ones go, and whether the newest still open is settled.
 */
function told(text) {
  const found = { lines: [], open: [], name: null, out: 0, settled: false }
  for (const piece of text.split(/[.,;!?]+|\b(?:and|but)\b/).map((words) => words.trim())) {
    const [, verb, rest] = /^i(?: (want|got)|['’]m) (.+)/i.exec(piece) ?? []
    if (rest) found.lines.push(verb ? `${{ want: 'Wants', got: 'Got' }[verb]} ${rest}` : rest[0].toUpperCase() + rest.slice(1))
    const [, some] = /^i should (?:really )?(.+?) some day\b/i.exec(piece) ?? []
    if (some) found.open.push(some[0].toUpperCase() + some.slice(1))
    if (/^that['’]s done\b/i.test(piece)) found.settled = true
    found.name = /^call me (.+)/i.exec(piece)?.[1] ?? found.name
    if (/^forget (that|both)\b/i.test(piece)) found.out = /both/i.test(piece) ? 2 : 1
  }
  return found
}

function addNote(thread, turnId, kind, text) {
  // No two at one time: the time is what puts one back in its place (`putBack`).
  const at = Math.max(Date.now(), 1 + (Date.parse(notes.at(-1)?.observed_at ?? '') || 0))
  notes.push({
    id: `note-${randomUUID()}`, kind, text,
    thread_id: thread.thread_id, turn_id: turnId, observed_at: new Date(at).toISOString(),
  })
}

function nameIs(name) {
  if (name !== profileName) nameRevision += 1
  profileName = name
}

/** The name in a chat's first message of a few words, when its first line asked for it. */
function nameAsked(thread, turn) {
  const words = turn.user.replace(/[.,!?]+$/, '').trim().split(/\s+/)
  return thread.hello?.endsWith('What should I call you?') && turn === thread.turns[0] && words.length <= 3 ? words.join(' ') : null
}

/** After an answer: what its message said about the person, a little later. */
function note(thread, turn) {
  const { lines, open, name: called, out, settled } = told(turn.user)
  const name = called ?? nameAsked(thread, turn)
  if (turn.stopped === 'taken_back' || (lines.length + open.length + out === 0 && name === null && !settled)) return
  thread.noting = true
  setTimeout(() => {
    thread.noting = false
    if (threads.get(thread.thread_id) !== thread || !thread.turns.includes(turn)) return
    const went = out > 0 ? notes.splice(-out) : []
    const newest = settled ? notes.findLastIndex((each) => each.kind === 'open') : -1
    if (newest >= 0) went.push(...notes.splice(newest, 1))
    changes.set(turn.turn_id, { name, was: profileName, out: went })
    if (name !== null) nameIs(name)
    for (const line of lines) addNote(thread, turn.turn_id, 'also', line)
    for (const line of open) addNote(thread, turn.turn_id, 'open', line)
  }, NOTES_MS)
}

/** What the message of a turn changed in the notes, as its turn says it. */
function noted(turnId) {
  const { name = null, out = [] } = changes.get(turnId) ?? {}
  const isOpen = (each) => each.kind === 'open'
  const given = notes.filter((each) => each.turn_id === turnId)
  const lines = given.filter((each) => !isOpen(each)).map((each) => each.text)
  const open = given.filter(isOpen).map((each) => each.text)
  if (name !== null && name === profileName) lines.unshift(`You go by ${name}`)
  const settled = out.filter(isOpen).length
  return lines.length + open.length + out.length > 0 ? { lines, open, out: out.length - settled, settled } : null
}

/** Notes taken out come back to their places: the oldest is the first. */
function putBack(back) {
  notes = [...notes, ...back].sort((a, b) => a.observed_at.localeCompare(b.observed_at))
}

/** What the person does with a note: takes it out (`forget`), or ticks one still open off (`done`), or not (`undone`). */
function changeNote(res, id, { action, revision, text }) {
  if (!['edit', 'forget', 'done', 'undone'].includes(action) || !Number.isInteger(revision)) return json(res, 422, { error: 'note' })
  if (action === 'edit' && !text?.trim()) return json(res, 422, { error: 'note' })
  if (id === NAME_ID) {
    if (action !== 'edit' && action !== 'forget') return json(res, 422, { error: 'note' })
    if (!profileName || revision !== nameRevision) return json(res, 409, { error: 'changed' })
    nameIs(action === 'edit' ? text.trim() : '')
    return json(res, 200, {})
  }
  const at = notes.findIndex((each) => each.id === id)
  const note = action === 'undone' ? ticked.get(id) : notes[at]
  if (!note || revision !== NOTE_REVISION) return json(res, 409, { error: 'changed' })
  if (action === 'edit') notes[at] = { ...note, text: text.trim() }
  else if (action === 'forget') notes.splice(at, 1)
  else if (action === 'done') {
    if (note.kind !== 'open') return json(res, 422, { error: 'note' })
    ticked.set(id, ...notes.splice(at, 1))
  } else {
    if (notes.some((each) => each.text === note.text)) return json(res, 409, { error: 'changed' })
    ticked.delete(id)
    putBack([note])
  }
  return json(res, 200, {})
}

/** Takes back what the message of a turn changed in the notes. */
function unnote(turnId) {
  notes = notes.filter((each) => each.turn_id !== turnId)
  const change = changes.get(turnId)
  if (!change) return
  changes.delete(turnId)
  putBack(change.out)
  if (change.name !== null && change.name === profileName) nameIs(change.was)
}

/** Whether the message of this run ends the open first meeting: from the second on, one that says goodbye. */
const saysGoodbye = ({ thread, turn }) =>
  meeting.state === 'talking' && meeting.thread_id === thread.thread_id
  && thread.turns.length > 1 && /good night|bye/i.test(turn.user)

/** The first line of a meeting begun now (web/API.md). */
function helloNow() {
  if (profileName) return `Hi ${profileName}. We haven't really met yet, you and I. How is your day going?`
  return meeting.state === 'new'
    ? "Hi, I'm Splash. I just moved in on this Mac, so I'm new here. What should I call you?"
    : "Hi, I'm Splash. We haven't really met yet. What should I call you?"
}

function meetingState() {
  const { state, thread_id } = meeting
  const name = { id: NAME_ID, revision: nameRevision, heading: 'name', text: profileName }
  const told = notes.filter((each) => each.thread_id === thread_id)
    .map(({ id, kind, text }) => ({ id, revision: NOTE_REVISION, heading: kind, text }))
  return {
    state,
    thread_id,
    hello: threads.get(thread_id)?.hello ?? null,
    lines: thread_id === null ? [] : [...(profileName ? [name] : []), ...told],
  }
}

function setMeeting(state) {
  meeting = { ...MEETING_AT_START, state }
}

function handleMeeting(req, res, method, [what, ...rest]) {
  const answer = () => json(res, 200, meetingState())
  if (rest.length > 0) return json(res, 404, { error: 'not_found' })
  if (what === undefined && method === 'GET') return answer()
  if (what === undefined && method === 'POST') {
    if (meeting.state !== 'talking') {
      const thread = newThread('Getting to know you')
      thread.hello = helloNow()
      meeting = { state: 'talking', thread_id: thread.thread_id, first: meeting.state === 'new', goodbye: null }
    }
    return answer()
  }
  if (what === 'skip' && method === 'POST') {
    if (meeting.state === 'new') setMeeting('skipped')
    return answer()
  }
  if (what === 'speech' && method === 'POST') {
    const { state, hello } = meetingState()
    return state === 'talking' ? readAloud(res, [{ text: hello, ms: 300 }]) : json(res, 404, { error: 'not_found' })
  }
  return json(res, 404, { error: 'not_found' })
}

/** The chat's size, by a rule that grows with each answered turn. */
function stats(thread) {
  const answered = thread.turns.filter((turn) => turn !== thread.run?.turn || thread.run.ended)
  const words = answered.reduce((sum, turn) => sum + pieces(turn.user + ' ' + textOf(turn)).length, 0)
  const turns = thread.turns.length
  return {
    context_tokens:
      answered.length === 0
        ? null
        : Math.min(WINDOW_TOKENS, START_TOKENS + answered.length * 180 + Math.round(words * 1.4)),
    window_tokens: WINDOW_TOKENS,
    turns,
    summaries: turns > TURNS_BEFORE_SUMMARY ? Math.floor((turns - 1) / TURNS_BEFORE_SUMMARY) : 0,
  }
}

function newThread(title = '', lastMessageAt = new Date(), memory = 'none', createdAt = lastMessageAt) {
  /** @type {Thread} */
  const thread = {
    thread_id: randomUUID(),
    title,
    last_message_at: lastMessageAt.toISOString(),
    created_at: createdAt.toISOString(),
    turns: [],
    run: null,
    naming: false,
    noting: false,
    memory,
    deleting: false,
    snapshots: [],
    files: new Map(),
  }
  threads.set(thread.thread_id, thread)
  return thread
}

/** The example chats of the approved screens, so the panel is not empty at first. */
function seed() {
  const minutesAgo = (minutes) => new Date(Date.now() - minutes * 60_000)
  // Chats of the last hours are not in memory yet; older ones are.
  const examples = [
    [
      "Saturday's hike",
      2,
      "What did Mark say about Saturday's hike?",
      'Mark suggested meeting at 8:00 am on Saturday at the island trailhead. He is asking whether that start time works for you.',
    ],
    [
      'Travel policy changes',
      5,
      'Summarise what changed in the new travel policy.',
      POLICY_ANSWER,
    ],
    [
      'Dentist appointment',
      2 * 24 * 60,
      'When is my dentist appointment?',
      'Your dentist appointment is on Thursday at 3:30 pm.',
    ],
    [
      "Ideas for Maya's birthday",
      3 * 24 * 60,
      "Any ideas for Maya's birthday?",
      'She mentioned wanting to try the new pottery studio, so a class there could be a good fit.',
    ],
    [
      'Quarterly review notes',
      4 * 24 * 60,
      'What were the notes from my quarterly review?',
      'The notes are in **Quarterly review.md**: the launch went well, and the next goal is fewer late replies.',
    ],
  ]
  for (const [title, minutes, user, answer] of examples) {
    const thread = newThread(title, minutesAgo(minutes), minutes < 60 ? 'pending' : 'saved')
    thread.turns.push(answeredTurn(user, answer))
  }

  // A longer chat, long enough to have been folded into a summary once.
  const longChat = newThread(
    'Planning the garden',
    minutesAgo(5 * 24 * 60),
    'saved',
    minutesAgo(5 * 24 * 60 + 40),
  )
  const garden = [
    ['What did the nursery say about the roses?', 'They said the climbing roses arrive in March and should go in the sunny bed by the fence.'],
    ['And the soil?', 'They suggested adding compost before planting and checking the drainage first.'],
    ['When should I order the compost?', 'Two weeks before the roses arrive, so the end of February.'],
    ['Any reminder for that?', 'You have no reminder for it yet.'],
    ['What about the herbs?', 'The nursery mentioned basil and thyme do well in pots on the terrace.'],
    ['Thanks, that is all.', 'You are welcome.'],
  ]
  for (const [user, answer] of garden) {
    longChat.turns.push(answeredTurn(user, answer))
  }

  knowledge = knowledgeAtStart()
  lastSpace = 3
}

/** @returns {Turn} */
function answeredTurn(user, answer) {
  return {
    turn_id: randomUUID(),
    user,
    user_attachments: [],
    parts: [{ type: 'text', text: answer }],
    reply_attachments: [],
    jobIds: [],
    steps: [],
    sources: [],
    stopped: null,
    ending: null,
  }
}

function summary(thread) {
  return {
    thread_id: thread.thread_id,
    title: thread.title,
    last_message_at: thread.last_message_at,
    running: running(thread),
    naming: thread.naming,
    memory: thread.memory,
    deleting: thread.deleting,
  }
}

function json(res, status, body) {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify(body))
}

/**
 * One line read aloud, as the speech of an answer comes: its pieces (silence at 24 kHz) a
 * little apart, then `end`. Stops when the page lets go of it. The sample line the voice
 * Settings has, unless given.
 */
function readAloud(res, pieces = PREVIEW_PIECES) {
  res.writeHead(200, {
    'content-type': 'text/event-stream',
    'cache-control': 'no-cache',
    connection: 'keep-alive',
  })
  const started = Date.now()
  let seq = 0
  const timer = setInterval(() => {
    const piece = pieces[seq]
    if (!piece) {
      clearInterval(timer)
      res.end('event: end\ndata: {}\n\n')
      return
    }
    seq += 1
    const pcm = Buffer.alloc((PREVIEW_RATE * piece.ms) / 1000 * 2).toString('base64')
    const data = {
      seq,
      sample_rate: PREVIEW_RATE,
      pcm,
      text: piece.text,
      audio_ms: piece.ms,
      synth_ms: PREVIEW_STEP_MS,
      since_start_ms: Date.now() - started,
    }
    res.write(`event: audio\ndata: ${JSON.stringify(data)}\n\n`)
  }, PREVIEW_STEP_MS)
  res.on('close', () => clearInterval(timer))
}

/**
 * A spoken run's answer read aloud: a piece of silence for each message's words, ready
 * `run.voiceMs` after them, its first piece marked with that message's id (`event_id`);
 * `end` once the run has ended and every piece is sent. Stops when the page lets go of it.
 */
function speech(res, run) {
  res.writeHead(200, {
    'content-type': 'text/event-stream',
    'cache-control': 'no-cache',
    connection: 'keep-alive',
  })
  const started = Date.now()
  const timers = []
  let seq = 0
  let pending = 0
  let closed = false
  const end = () => {
    if (closed) return
    closed = true
    run.speechReaders.delete(reader)
    res.end('event: end\ndata: {}\n\n')
  }
  const reader = {
    words(words) {
      pending += 1
      timers.push(
        setTimeout(() => {
          pending -= 1
          if (closed) return
          seq += 1
          const data = {
            seq,
            sample_rate: PREVIEW_RATE,
            pcm: Buffer.alloc((PREVIEW_RATE * VOICE_PIECE_MS) / 1000 * 2).toString('base64'),
            text: words.text.trim(),
            audio_ms: VOICE_PIECE_MS,
            synth_ms: run.voiceMs,
            since_start_ms: Date.now() - started,
            event_id: words.id,
          }
          res.write(`event: audio\ndata: ${JSON.stringify(data)}\n\n`)
          if (run.ended && pending === 0) end()
        }, run.voiceMs),
      )
    },
    done() {
      if (pending === 0) end()
    },
    stop() {
      for (const timer of timers) clearTimeout(timer)
      end()
    },
  }
  for (const words of run.said) reader.words(words)
  if (run.ended && pending === 0) return end()
  run.speechReaders.add(reader)
  res.on('close', () => {
    closed = true
    for (const timer of timers) clearTimeout(timer)
    run.speechReaders.delete(reader)
  })
}

/** Streams a run's events after `after`, then follows it live until `done`. */
function stream(res, run, after) {
  res.writeHead(200, {
    'content-type': 'text/event-stream',
    'cache-control': 'no-cache',
    connection: 'keep-alive',
  })
  let quiet
  const write = (chunk) => {
    res.write(chunk)
    clearTimeout(quiet)
    quiet = setTimeout(() => write(': waiting\n\n'), QUIET_MS)
  }
  const reader = {
    send: (m) => write(`id: ${m.id}\nevent: ${m.event}\ndata: ${JSON.stringify(m.data)}\n\n`),
    end: () => {
      clearTimeout(quiet)
      run.readers.delete(reader)
      res.end()
    },
  }
  for (const message of run.events) if (message.id > after) reader.send(message)
  if (run.ended) return reader.end()
  if (quiet === undefined) quiet = setTimeout(() => write(': waiting\n\n'), QUIET_MS)
  run.readers.add(reader)
  res.on('close', () => {
    clearTimeout(quiet)
    run.readers.delete(reader)
  })
}

/** The request's body as bytes, or `null` once it is past `most` bytes. */
async function readBytes(req, most) {
  const chunks = []
  let size = 0
  for await (const chunk of req) {
    size += chunk.length
    if (size > most) return null
    chunks.push(chunk)
  }
  return Buffer.concat(chunks)
}

/** Whether `text` is a sign-in's client: `{"client_id", "client_secret"}`, both not blank. */
function clientGiven(text) {
  let body
  try {
    body = JSON.parse(text)
  } catch {
    return false
  }
  return (
    hasKeys(body, ['client_id', 'client_secret']) &&
    [body.client_id, body.client_secret].every((value) => typeof value === 'string' && value.trim() !== '')
  )
}

async function readJson(req) {
  const chunks = []
  for await (const chunk of req) chunks.push(chunk)
  try {
    return JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}')
  } catch {
    return {}
  }
}

const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value)
/** Whether `value` is an object of exactly these keys. */
const hasKeys = (value, keys) =>
  isObject(value) && Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key))
/** Whether `value` is a ref of one of `kinds`, which is on the allowlist. */
const isRef = (value, kinds) =>
  hasKeys(value, ['kind', 'id']) &&
  KINDS.includes(value.kind) &&
  kinds.includes(value.kind) &&
  typeof value.id === 'string' &&
  value.id !== ''

/**
 * A message's `screen`, checked and kept as the chat's latest list: its What in full (the
 * label from the app's own words, or from the `show` it names), its rows and open item with
 * the ones no longer in the store dropped. `null` when it is not that shape: the 422.
 */
function screenOf(thread, screen) {
  if (!hasKeys(screen, ['app', 'what', 'rows', 'open']) || !Object.hasOwn(APPS, screen.app)) return null
  const app = APPS[screen.app]
  const { what, rows, open } = screen
  if (!isObject(what) || Object.keys(what).length !== 1) return null
  let full
  if (Object.hasOwn(what, 'tab')) {
    const bare = app.tabs.length === 0 && !app.search
    if (what.tab === null ? !bare : !app.tabs.some((t) => t.id === what.tab)) return null
    full = whatOf(screen.app, what.tab, null)
  } else if (Object.hasOwn(what, 'q')) {
    if (!app.search || typeof what.q !== 'string' || !what.q.trim()) return null
    full = whatOf(screen.app, null, what.q.trim())
  } else if (Object.hasOwn(what, 'shown')) {
    const shown = thread.snapshots.find((s) => s.source === 'tool' && s.id === what.shown)
    if (!shown || shown.app !== screen.app) return null
    full = shown.what
  } else {
    return null
  }
  if (!Array.isArray(rows) || rows.length > SCREEN_MOST) return null
  const positions = new Set()
  for (const row of rows) {
    if (!hasKeys(row, ['ref', 'pos']) || !isRef(row.ref, app.kinds)) return null
    if (!Number.isInteger(row.pos) || row.pos < 1 || positions.has(row.pos)) return null
    positions.add(row.pos)
  }
  if (open !== null && (!app.open || !isRef(open, app.kinds))) return null
  const kept = rows
    .filter((row) => itemOf(screen.app, row.ref))
    .map((row) => ({ ref: { kind: row.ref.kind, id: row.ref.id }, pos: row.pos }))
  const still = open && itemOf(screen.app, open) ? { kind: open.kind, id: open.id } : null
  return { app: screen.app, what: full, rows: kept, open: still }
}

/**
 * One batch of an app's list, as `GET /v0/apps/{app}/items` answers it: a tab's (the first
 * with neither `tab` nor `q`), a search's, or Clock's.
 */
async function listItems(res, name, params) {
  const app = APPS[name]
  const tabbed = params.has('tab')
  const searched = params.has('q')
  const searchedTab = tabbed && (SEARCHED_TABS[name] ?? []).includes(params.get('tab'))
  if (tabbed && searched && !searchedTab) return json(res, 422, { error: 'query' })
  if (tabbed && !app.tabs.some((t) => t.id === params.get('tab'))) return json(res, 422, { error: 'tab' })
  const q = searched ? params.get('q').trim() : null
  if (searched && (!app.search || !q)) return json(res, 422, { error: 'query' })
  const tab = searchedTab ? params.get('tab') : searched || app.tabs.length === 0 ? null : (params.get('tab') ?? app.tabs[0].id)
  let offset = 0
  if (params.has('cursor')) {
    offset = offsetOf(params.get('cursor'), name, tab, q)
    if (offset === null) return json(res, 422, { error: 'cursor' })
  }
  if (name === 'mail' && tab !== DRAFTS_TAB && !mailConnected()) return json(res, 409, { error: 'not_connected' })
  if (name === 'mail' && q?.toLowerCase().includes('unreachable')) return json(res, 502, { error: 'unreachable' })
  // A batch after the first is read from further back.
  if (offset > 0) await new Promise((resolve) => setTimeout(resolve, MORE_MS))
  const all = app.list(tab, q)
  const end = name === 'clock' ? all.length : offset + BATCH
  return json(res, 200, {
    rows: rowsOf(name, all.slice(offset, end), tab, offset),
    next: end < all.length ? cursorOf(name, tab, q, end) : null,
    what: wordsOf(name, tab, q),
  })
}

/**
 * A reminder ticked done or not done by hand: changed at once, and the quiet line written
 * as the last part of the latest turn of the chat in view, when there is one to write it in.
 * `read`: its body, when it was read already (`actOnReminder`).
 */
async function act(req, res, name, id, read) {
  const app = APPS[name]
  const item = app.find(id)
  // Clock lists reminders, but only today's still to come are its items.
  if (!item || (name === 'clock' && !app.list().includes(item))) return json(res, 404, { error: 'not_found' })
  const body = read ?? (await readJson(req))
  if (!app.actions.includes(body.action)) return json(res, 422, { error: 'action' })
  if (Object.hasOwn(body, 'thread_id') && typeof body.thread_id !== 'string') {
    return json(res, 422, { error: 'thread_id' })
  }
  const ref = { kind: app.kind, id }
  if (isWaiting(ref)) return json(res, 409, { error: 'waiting' })
  const thread = body.thread_id === undefined ? undefined : threads.get(body.thread_id)
  if (thread && running(thread)) return json(res, 409, { error: 'busy' })
  if (away) return json(res, 409, { error: 'away' })
  item.done = body.action === 'done'
  const line = `You marked "${item.text}" ${item.done ? 'done' : 'not done'}.`
  const turn = thread && !thread.deleting ? thread.turns.at(-1) : undefined
  if (turn) turn.parts.push({ type: 'hand', line, refs: [ref] })
  return json(res, 200, { changed: [ref], line: turn ? line : null })
}

/** The fields of a reminder's edit (web/API.md): these three, each a string, and `note`. */
const REMINDER_FIELDS = ['text', 'date', 'time']
const REMINDER_NOTE = 'note'


/**
 * A reminder ticked, edited or deleted by hand, on Reminders or on Calendar (web/API.md): a tick as `act` makes it; an
 * edit or a delete changed at once, the quiet line naming the reminder by its text (as it is
 * after an edit, as it was for a delete). Refusals of an edit, in the backend's order:
 * `fields` that are not the three strings (and `note`, optional) (`fields`), an empty text (`text`), a day that is
 * not `YYYY-MM-DD` (`date`), a time that is not `HH:MM` nor empty (`time`), the reminder as
 * it is already (`unchanged`); a text holding "meanwhile" (Splash changes the reminder
 * first: `changed`).
 */
async function actOnReminder(req, res, id) {
  const item = APPS.reminders.find(id)
  if (!item) return json(res, 404, { error: 'not_found' })
  const body = await readJson(req)
  if (body.action !== 'edit' && body.action !== 'delete') {
    // A tick, its body read here already.
    return act(req, res, 'reminders', id, body)
  }
  if (Object.hasOwn(body, 'thread_id') && typeof body.thread_id !== 'string') {
    return json(res, 422, { error: 'thread_id' })
  }
  const fields = body.fields
  if (
    Object.hasOwn(body, 'fields') &&
    fields !== null &&
    (typeof fields !== 'object' || Array.isArray(fields) || Object.values(fields).some((value) => typeof value !== 'string'))
  ) {
    return json(res, 422, { error: 'fields' })
  }
  const ref = { kind: 'reminder', id }
  if (isWaiting(ref)) return json(res, 409, { error: 'waiting' })
  const thread = body.thread_id === undefined ? undefined : threads.get(body.thread_id)
  if (thread && running(thread)) return json(res, 409, { error: 'busy' })
  if (away) return json(res, 409, { error: 'away' })
  let line
  if (body.action === 'delete') {
    reminders.splice(reminders.indexOf(item), 1)
    line = `You deleted the reminder "${item.text}".`
  } else {
    const given = fields ?? {}
    const names = Object.keys(given)
    const known = names.filter((name) => name !== REMINDER_NOTE)
    if (known.length !== REMINDER_FIELDS.length || !REMINDER_FIELDS.every((name) => known.includes(name))) {
      return json(res, 422, { error: 'fields' })
    }
    // a note left out stays as it is; an empty one removes it
    const note = Object.hasOwn(given, REMINDER_NOTE) ? given.note.trim() || null : (item.note ?? null)
    const text = given.text.trim()
    const day = dayFrom(given.date.trim())
    const time = given.time.trim() === '' ? null : clock12(given.time.trim())
    if (!text) return json(res, 422, { error: 'text' })
    if (day === null) return json(res, 422, { error: 'date' })
    if (given.time.trim() !== '' && time === null) return json(res, 422, { error: 'time' })
    if (text === item.text && day === item.day && time === item.time && note === (item.note ?? null)) {
      return json(res, 422, { error: 'unchanged' })
    }
    if (text.toLowerCase().includes('meanwhile')) {
      item.text = `${item.text}, as Splash wrote it again`
      return json(res, 409, { error: 'changed' })
    }
    Object.assign(item, { text, day, time, note })
    line = `You changed the reminder "${item.text}".`
  }
  const turn = thread && !thread.deleting ? thread.turns.at(-1) : undefined
  if (turn) turn.parts.push({ type: 'hand', line, refs: [ref] })
  return json(res, 200, { changed: [ref], line: turn ? line : null })
}

/** The fields of an event's edit (web/API.md): exactly these four, each a string. */
const EVENT_FIELDS = ['title', 'date', 'start', 'end']

/**
 * An event edited or deleted by hand (web/API.md): changed at once, moved to its place by
 * its new time, and the quiet line written as `act` writes a tick's: the person's own event
 * named by its title (as it is after an edit, as it was for a delete), an invitation never
 * by its title. Refusals of an edit, in the backend's order: `fields` that are not the four
 * strings (`fields`), an empty title (`title`), a day that is not `YYYY-MM-DD` (`date`), a
 * start or an end that is not `HH:MM` (`start`, `end`), an end not after the start (`end`),
 * the event as it is already (`unchanged`); a title holding "meanwhile" (Splash changes the
 * event first: `changed`).
 */
async function actOnEvent(req, res, id) {
  const item = EVENTS.find((event) => event.id === id)
  if (!item) return json(res, 404, { error: 'not_found' })
  const body = await readJson(req)
  if (body.action !== 'edit' && body.action !== 'delete') return json(res, 422, { error: 'action' })
  if (Object.hasOwn(body, 'thread_id') && typeof body.thread_id !== 'string') {
    return json(res, 422, { error: 'thread_id' })
  }
  const fields = body.fields
  if (
    Object.hasOwn(body, 'fields') &&
    fields !== null &&
    (typeof fields !== 'object' || Array.isArray(fields) || Object.values(fields).some((value) => typeof value !== 'string'))
  ) {
    return json(res, 422, { error: 'fields' })
  }
  const ref = { kind: 'event', id }
  if (isWaiting(ref)) return json(res, 409, { error: 'waiting' })
  const thread = body.thread_id === undefined ? undefined : threads.get(body.thread_id)
  if (thread && running(thread)) return json(res, 409, { error: 'busy' })
  if (away) return json(res, 409, { error: 'away' })
  const invitation = Boolean(item.invitedBy)
  let line
  if (body.action === 'delete') {
    EVENTS.splice(EVENTS.indexOf(item), 1)
    line = invitation ? 'You deleted an invitation.' : `You deleted the event "${item.title}".`
  } else {
    const given = fields ?? {}
    const names = Object.keys(given)
    if (names.length !== EVENT_FIELDS.length || !EVENT_FIELDS.every((name) => names.includes(name))) {
      return json(res, 422, { error: 'fields' })
    }
    const title = given.title.trim()
    const day = dayFrom(given.date.trim())
    const start = clock12(given.start.trim())
    const end = clock12(given.end.trim())
    if (!title) return json(res, 422, { error: 'title' })
    if (day === null) return json(res, 422, { error: 'date' })
    if (start === null) return json(res, 422, { error: 'start' })
    if (end === null || minutesOf(end) <= minutesOf(start)) return json(res, 422, { error: 'end' })
    if (title === item.title && day === item.day && start === item.start && end === item.end) {
      return json(res, 422, { error: 'unchanged' })
    }
    if (title.toLowerCase().includes('meanwhile')) {
      item.where = `${item.where ?? 'Somewhere'}, as Splash wrote it again`
      return json(res, 409, { error: 'changed' })
    }
    // who invited stays as it is
    Object.assign(item, { title, day, start, end })
    byTime(EVENTS)
    line = invitation ? 'You changed an invitation.' : `You changed the event "${item.title}".`
  }
  const turn = thread && !thread.deleting ? thread.turns.at(-1) : undefined
  if (turn) turn.parts.push({ type: 'hand', line, refs: [ref] })
  return json(res, 200, { changed: [ref], line: turn ? line : null })
}

/** The fields of a draft's edit (web/API.md): exactly these three, each a string. */
const DRAFT_FIELDS = ['to', 'subject', 'body']

/**
 * A draft edited, deleted or sent by hand (web/API.md): changed at once, moved to the top
 * of the Drafts tab, and the quiet line written as `act` writes a tick's (it names whom the
 * draft is to, never its text). A send carries the draft's three fields as the page showed
 * them (`fields`; others: `changed`), needs Gmail connected (`not_connected`), an address
 * (`to`) and a text (`body`), and deletes the draft; a subject holding "unconfirmed" or
 * "refused" is answered as Gmail's outcome not known (`unconfirmed`) or a refusal
 * (`not_sent`, with what Gmail said, `REFUSED_DETAIL`), the draft kept. A draft whose subject
 * holds "asks" is one Gmail asks its own confirmation of (`gmailAsks`): its send answers
 * `{asks}` and waits on `send_answer` (`text` the question's id, `fields.answer` "send" or
 * "cancel": refused `declined`), the draft held meanwhile (`sending`); one whose subject
 * holds "strange" too is asked something Splash can't answer (`unanswerable`), and "quiet"
 * too is sent without the question, with the note the backend gives then. An email takes no action (`action`). Refusals of an edit,
 * in the backend's order: `fields` that are not the three strings (`fields`), a recipient
 * that is not an address (`to`), an empty subject or text (`subject`, `body`), the draft as
 * it reads already (`unchanged`); a subject holding "meanwhile" (Splash rewrites the draft
 * first: `changed`). An edit keeps the conversation a reply answers, unless it gives another
 * subject than the conversation's: the draft is then a new email.
 */
/** What Gmail says of a send it refuses, in the mock: a sample of its words (`detail`). */
const REFUSED_DETAIL =
  "Message rejected. The recipient's address was not accepted (550 5.1.1 The email account that you tried to reach does not exist)."

async function actOnDraft(req, res, id) {
  const body = await readJson(req)
  if (!APPS.mail.actions.includes(body.action)) return json(res, 422, { error: 'action' })
  if (Object.hasOwn(body, 'thread_id') && typeof body.thread_id !== 'string') {
    return json(res, 422, { error: 'thread_id' })
  }
  if (Object.hasOwn(body, 'text') && typeof body.text !== 'string') return json(res, 422, { error: 'text' })
  const fields = body.fields
  if (
    Object.hasOwn(body, 'fields') &&
    fields !== null &&
    (typeof fields !== 'object' || Array.isArray(fields) || Object.values(fields).some((value) => typeof value !== 'string'))
  ) {
    return json(res, 422, { error: 'fields' })
  }
  if (away) return json(res, 409, { error: 'away' })
  const thread = body.thread_id === undefined ? undefined : threads.get(body.thread_id)
  if (thread && running(thread)) return json(res, 409, { error: 'busy' })
  const item = APPS.mail.find(id)
  if (!item) return json(res, 404, { error: 'not_found' })
  if (item.kind !== 'draft' && !mailConnected()) return json(res, 409, { error: 'not_connected' })
  const ref = { kind: item.kind ?? 'mail', id }
  if (isWaiting(ref)) return json(res, 409, { error: 'waiting' })
  if (item.kind !== 'draft') return json(res, 422, { error: 'action' })
  let line
  let note
  const waitingAnswer = asked.get(item.id)
  if (body.action === 'send_answer') {
    const answer = fields?.answer
    if (answer !== 'send' && answer !== 'cancel') return json(res, 422, { error: 'answer' })
    if (waitingAnswer === undefined || waitingAnswer.id !== body.text) return json(res, 409, { error: 'unanswered' })
    asked.delete(item.id)
    if (answer === 'cancel') return json(res, 409, { error: 'declined' })
    if (item.subject.toLowerCase().includes('refused')) return json(res, 409, { error: 'not_sent', detail: REFUSED_DETAIL })
    line = sentDraft(item)
  } else if (waitingAnswer !== undefined) {
    return json(res, 409, { error: 'sending' })
  } else if (body.action === 'delete') {
    if (fields != null) {
      if (Object.keys(fields).length !== DRAFT_FIELDS.length || !DRAFT_FIELDS.every((key) => Object.hasOwn(fields, key))) {
        return json(res, 422, { error: 'fields' })
      }
      if (DRAFT_FIELDS.some((key) => fields[key] !== draftOpen(item)[key])) return json(res, 409, { error: 'changed' })
    }
    drafts.splice(drafts.indexOf(item), 1)
    line = `You deleted the draft to ${item.to}.`
  } else if (body.action === 'send') {
    const given = fields ?? {}
    const names = Object.keys(given)
    if (names.length !== DRAFT_FIELDS.length || !DRAFT_FIELDS.every((name) => names.includes(name))) {
      return json(res, 422, { error: 'fields' })
    }
    if (DRAFT_FIELDS.some((name) => given[name] !== draftOpen(item)[name])) return json(res, 409, { error: 'changed' })
    if (!/[^\s@<>,]+@[^\s@<>,]+\.[^\s@<>,]+/.test(item.to)) return json(res, 422, { error: 'to' })
    if (!item.body.trim()) return json(res, 422, { error: 'body' })
    if (!mailConnected()) return json(res, 409, { error: 'not_connected' })
    if (item.subject.toLowerCase().includes('unconfirmed')) return json(res, 409, { error: 'unconfirmed' })
    const subject = item.subject.toLowerCase()
    if (gmailAsks(item) && subject.includes('strange')) return json(res, 409, { error: 'unanswerable' })
    if (gmailAsks(item) && !subject.includes('quiet')) {
      const question = { id: `ask-${++lastAsk}`, text: `Send this email to ${item.to}?` }
      asked.set(item.id, question)
      return json(res, 200, { asks: question })
    }
    if (subject.includes('refused')) return json(res, 409, { error: 'not_sent', detail: REFUSED_DETAIL })
    line = sentDraft(item)
    if (gmailAsks(item)) note = QUIET_NOTE
  } else {
    // Compare what the editor opened before validating its replacement, as in mail_view.
    const given = { ...fields }
    if (Object.keys(given).some((key) => key.startsWith('before_'))) {
      if (!DRAFT_FIELDS.every((key) => Object.hasOwn(given, 'before_' + key))) return json(res, 422, { error: 'fields' })
      const stored = draftOpen(item)
      if (DRAFT_FIELDS.some((key) => given['before_' + key] !== stored[key])) return json(res, 409, { error: 'changed' })
      for (const key of DRAFT_FIELDS) delete given['before_' + key]
    }
    const names = Object.keys(given)
    if (names.length !== DRAFT_FIELDS.length || !DRAFT_FIELDS.every((name) => names.includes(name))) {
      return json(res, 422, { error: 'fields' })
    }
    // As the backend: `to` holds an email address ("Name <address>" too), kept as given;
    // the subject and the text are kept with their end spaces cut.
    const { to } = given
    const [subject, text] = [given.subject.trim(), given.body.trim()]
    if (!/[^\s@<>,]+@[^\s@<>,]+\.[^\s@<>,]+/.test(to)) return json(res, 422, { error: 'to' })
    if (!subject) return json(res, 422, { error: 'subject' })
    if (!text) return json(res, 422, { error: 'body' })
    if (to === item.to && subject === item.subject && text === item.body) return json(res, 422, { error: 'unchanged' })
    if (subject.toLowerCase().includes('meanwhile')) {
      item.body = `${item.body}\n\nSplash wrote this again.`
      item.changed = Date.now()
      return json(res, 409, { error: 'changed' })
    }
    // As the backend, and Gmail: another subject than its conversation's makes a reply a new email.
    const replied = item.reply === null ? undefined : MAIL[item.reply]
    if (subject !== item.subject && replied && plainSubject(subject) !== plainSubject(replied.subject)) item.reply = null
    Object.assign(item, { to, subject, body: text, changed: Date.now() })
    line = `You edited the draft to ${item.to}.`
  }
  const turn = thread && !thread.deleting ? thread.turns.at(-1) : undefined
  if (turn) turn.parts.push({ type: 'hand', line, refs: [ref] })
  return json(res, 200, { changed: [ref], line: turn ? line : null, ...(note === undefined ? {} : { note }) })
}

/** The note of a send Gmail was marked to confirm and did not (the backend's `mail_view.UNASKED_NOTE`). */
const QUIET_NOTE = "Sent. Gmail didn't ask to confirm this time, so Splash will ask you itself before the next send."

/** The quiet line of a hand change in the chat on the screen, as `act` writes a tick's; the line written or null. */
function handLine(thread, line, refs) {
  const turn = thread && !thread.deleting ? thread.turns.at(-1) : undefined
  if (turn) turn.parts.push({ type: 'hand', line, refs })
  return turn ? line : null
}

/**
 * A change by hand in Knowledge (web/API.md), made at once, and the quiet line written as
 * `act` writes a tick's. A memory is corrected or erased (its links go with it); a space
 * is edited, archived, brought back or deleted (`changeSpace`); a memory, a person or a
 * file is filed into a space or taken out (`fileIn`). An action of another kind of item is
 * `action`. Scripted refusals of a correction, besides the shape of its words (none, or
 * over 2,000 characters: `text`) and the memory's own words (`unchanged`): another
 * memory's words (`exists`); words holding "meanwhile" (Splash rewrites the memory first:
 * `changed`); words holding "unreachable" (the embedding model not reached: 502).
 */
async function actOnKnowledge(req, res, id) {
  const item = APPS.knowledge.find(id)
  if (!item) return json(res, 404, { error: 'not_found' })
  const body = await readJson(req)
  if (!APPS.knowledge.actions.includes(body.action)) return json(res, 422, { error: 'action' })
  if (Object.hasOwn(body, 'thread_id') && typeof body.thread_id !== 'string') {
    return json(res, 422, { error: 'thread_id' })
  }
  if (Object.hasOwn(body, 'text') && typeof body.text !== 'string') return json(res, 422, { error: 'text' })
  const { fields } = body
  if (
    Object.hasOwn(body, 'fields') &&
    fields !== null &&
    (typeof fields !== 'object' || Array.isArray(fields) || Object.values(fields).some((v) => typeof v !== 'string'))
  ) {
    return json(res, 422, { error: 'fields' })
  }
  const { items } = body
  if (
    Object.hasOwn(body, 'items') &&
    items !== null &&
    (!Array.isArray(items) || items.length > MOST_ITEMS || items.some((each) => typeof each !== 'string'))
  ) {
    return json(res, 422, { error: 'items' })
  }
  const ref = { kind: item.kind, id }
  if (isWaiting(ref)) return json(res, 409, { error: 'waiting' })
  const thread = body.thread_id === undefined ? undefined : threads.get(body.thread_id)
  if (thread && running(thread)) return json(res, 409, { error: 'busy' })
  if (away) return json(res, 409, { error: 'away' })
  if ((items ?? []).some((each) => {
    const other = APPS.knowledge.find(each)
    return other && isWaiting({ kind: other.kind, id: each })
  })) {
    return json(res, 409, { error: 'waiting' })
  }
  if (body.action === 'file' || body.action === 'unfile') {
    if (item.kind === 'space') return json(res, 422, { error: 'action' })
    return fileIn(res, item, body, thread)
  }
  if (body.action === 'add') {
    if (item.kind !== 'space') return json(res, 422, { error: 'action' })
    return addToSpace(res, item, items, thread)
  }
  if (body.action === 'spaces') {
    if (item.kind === 'space') return json(res, 422, { error: 'action' })
    return placeIn(res, item, items, body.before, thread)
  }
  if (['edit', 'archive', 'restore', 'delete'].includes(body.action)) {
    if (item.kind !== 'space') return json(res, 422, { error: 'action' })
    return changeSpace(res, item, body, thread)
  }
  if (item.kind !== 'memory') return json(res, 422, { error: 'action' })
  let line
  if (body.action === 'erase') {
    knowledge.memories = knowledge.memories.filter((memory) => memory !== item)
    for (const space of knowledge.spaces) space.links = space.links.filter((link) => link.id !== id)
    line = 'You erased a memory.'
  } else {
    const words = (body.text ?? '').trim()
    if (!words || words.length > MOST_MEMORY_CHARS) return json(res, 422, { error: 'text' })
    if (words === item.text) return json(res, 422, { error: 'unchanged' })
    if (words.toLowerCase().includes('meanwhile')) {
      item.text = `${item.text} Splash wrote this again.`
      item.date = new Date().toISOString()
      return json(res, 409, { error: 'changed' })
    }
    if (knowledge.memories.some((memory) => memory !== item && memory.text === words)) {
      return json(res, 409, { error: 'exists' })
    }
    if (words.toLowerCase().includes('unreachable')) return json(res, 502, { error: 'unreachable' })
    item.text = words
    item.date = new Date().toISOString()
    line = 'You corrected a memory.'
  }
  return json(res, 200, { changed: [ref], line: handLine(thread, line, [ref]) })
}

/**
 * A space edited (`fields`: its `name`, its `description`, either or both), archived,
 * brought back or deleted (its links with it; what was filed stays). Refused: fields of
 * another name or none (`fields`), words a space can not take (`text`), both as they are
 * (`unchanged`), another space's name in any case (409 `exists`), archived when it is or
 * brought back when it is active (409 `changed`).
 */
function changeSpace(res, space, body, thread) {
  const ref = { kind: 'space', id: space.id }
  const before = space.name
  let line
  if (body.action === 'edit') {
    const fields = body.fields ?? {}
    const names = Object.keys(fields)
    if (names.length === 0 || names.some((name) => name !== 'name' && name !== 'description')) {
      return json(res, 422, { error: 'fields' })
    }
    const name = spaceName(fields.name ?? space.name)
    const about = spaceAbout(fields.description ?? space.description)
    if (name === null || about === null) return json(res, 422, { error: 'text' })
    if (name === space.name && about === space.description) return json(res, 422, { error: 'unchanged' })
    if (nameTaken(name, space)) return json(res, 409, { error: 'exists' })
    space.name = name
    space.description = about
    line = name === before ? `You changed what ${name} is about.` : `You renamed ${before} to ${name}.`
  } else if (body.action === 'delete') {
    knowledge.spaces = knowledge.spaces.filter((each) => each !== space)
    line = `You deleted the space ${before}.`
  } else {
    const state = body.action === 'archive' ? 'archived' : 'active'
    if (space.state === state) return json(res, 409, { error: 'changed' })
    space.state = state
    line = state === 'archived' ? `You archived ${before}.` : `You brought ${before} back.`
  }
  space.date = new Date().toISOString()
  return json(res, 200, { changed: [ref], line: handLine(thread, line, [ref]) })
}

/**
 * A memory, a person or a file filed into the space `text` names (`space-<id>`), or taken
 * out; the thing's ref and the space's. Refused: a `text` that names no space's id
 * (`text`); a space that is gone, archived (for a filing) or already holding the thing (for
 * a filing) or not (for a taking out) (409 `changed`).
 */
function fileIn(res, item, body, thread) {
  if (!/^space-[1-9][0-9]*$/.test(body.text ?? '')) return json(res, 422, { error: 'text' })
  const space = knowledge.spaces.find((each) => each.id === body.text)
  const held = space ? filedIn(space).includes(item) : false
  if (!space || (body.action === 'file' ? held || space.state === 'archived' : !held)) {
    return json(res, 409, { error: 'changed' })
  }
  if (body.action === 'file') space.links.unshift({ kind: item.kind, id: item.id })
  else space.links = space.links.filter((link) => link.id !== item.id)
  space.date = new Date().toISOString()
  const what = item.kind === 'memory' ? 'a memory' : knowledgeTitle(item)
  const line = body.action === 'file' ? `You added ${what} to ${space.name}.` : `You took ${what} out of ${space.name}.`
  const refs = [
    { kind: item.kind, id: item.id },
    { kind: 'space', id: space.id },
  ]
  return json(res, 200, { changed: refs, line: handLine(thread, line, refs) })
}

/** The most ids a change by hand takes as its `items` (web/API.md). */
const MOST_ITEMS = 50

/** A thing in the words of a quiet line: a memory never by its text. */
const lineName = (item) => (item.kind === 'memory' ? 'a memory' : knowledgeTitle(item))

/**
 * Several things filed into a space at once (`items`, 1 to 50 ids of memories, people and
 * files); one in it already is passed over; one thing filed is told as its own filing.
 * Refused whole: no ids (`items`), an id that names no thing (404), an archived space
 * (409 `changed`), every thing in it already (409 `unchanged`).
 */
function addToSpace(res, space, items, thread) {
  if (!Array.isArray(items) || items.length === 0) return json(res, 422, { error: 'items' })
  const things = items.map((each) => knowledgeItems().find((item) => item.id === each))
  if (things.some((thing) => !thing)) return json(res, 404, { error: 'not_found' })
  if (space.state === 'archived') return json(res, 409, { error: 'changed' })
  const held = filedIn(space)
  const added = [...new Set(things)].filter((thing) => !held.includes(thing))
  if (added.length === 0) return json(res, 409, { error: 'unchanged' })
  for (const thing of added) space.links.unshift({ kind: thing.kind, id: thing.id })
  space.date = new Date().toISOString()
  const spaceRef = { kind: 'space', id: space.id }
  const thingRefs = added.map((thing) => ({ kind: thing.kind, id: thing.id }))
  const [one] = added
  const refs = added.length === 1 ? [thingRefs[0], spaceRef] : [spaceRef, ...thingRefs]
  const line =
    added.length === 1 ? `You added ${lineName(one)} to ${space.name}.` : `You added ${added.length} things to ${space.name}.`
  return json(res, 200, { changed: refs, line: handLine(thread, line, refs) })
}

/**
 * The spaces a thing is in, set at once (`items`: every space it should be in; none takes
 * it out of all): filed into those it is not in, taken out of the others; one change alone
 * is told as that filing or taking out. Refuse an invalid original or proposed list,
 * a stale choice, a gone or archived new space, and an unchanged choice.
 */
function placeIn(res, item, items, before, thread) {
  for (const [field, ids] of Object.entries({ items, before })) {
    if (!Array.isArray(ids) || ids.length > MOST_ITEMS || ids.some((each) => !/^space-[1-9][0-9]*$/.test(each))) {
      return json(res, 422, { error: field })
    }
  }
  const wanted = [...new Set(items)]
  const held = knowledge.spaces.filter((space) => filedIn(space).includes(item))
  const original = new Set(before)
  if (original.size !== held.length || held.some((space) => !original.has(space.id))) {
    return json(res, 409, { error: 'changed' })
  }
  const into = wanted.filter((id) => !held.some((space) => space.id === id))
  const spaces = into.map((id) => knowledge.spaces.find((space) => space.id === id))
  if (spaces.some((space) => !space || space.state === 'archived')) return json(res, 409, { error: 'changed' })
  const out = held.filter((space) => !wanted.includes(space.id)).sort((a, b) => a.id.localeCompare(b.id, 'en', { numeric: true }))
  if (spaces.length === 0 && out.length === 0) return json(res, 409, { error: 'unchanged' })
  const now = new Date().toISOString()
  for (const space of spaces) {
    space.links.unshift({ kind: item.kind, id: item.id })
    space.date = now
  }
  for (const space of out) {
    space.links = space.links.filter((link) => link.id !== item.id)
    space.date = now
  }
  const thingRef = { kind: item.kind, id: item.id }
  const refs = [thingRef, ...[...spaces, ...out].map((space) => ({ kind: 'space', id: space.id }))]
  let line = `You changed which spaces ${lineName(item)} is in.`
  if (spaces.length === 1 && out.length === 0) line = `You added ${lineName(item)} to ${spaces[0].name}.`
  if (spaces.length === 0 && out.length === 1) line = `You took ${lineName(item)} out of ${out[0].name}.`
  return json(res, 200, { changed: refs, line: handLine(thread, line, refs) })
}

/**
 * A file's text for the page (`GET …/items/{id}/text?limit=`, web/API.md): `{text, cut}`,
 * whole or its first `limit` characters, at most `MOST_FILE_TEXT`, cut back to a word; a
 * file with no words answers `""`. Refused: no such file (404), a `limit` that is not a
 * whole number from 1 of at most 7 digits (`limit`), a file being read (409 `being_read`)
 * or one that could not be read (409 `not_read`).
 */
function readFileText(res, id, params) {
  const file = knowledge.files.find((each) => each.id === id)
  if (!file) return json(res, 404, { error: 'not_found' })
  const limit = params.get('limit')
  if (limit !== null && !/^[0-9]{1,7}$/.test(limit)) return json(res, 422, { error: 'limit' })
  if (limit !== null && Number(limit) === 0) return json(res, 422, { error: 'limit' })
  const most = limit === null ? MOST_FILE_TEXT : Math.min(Number(limit), MOST_FILE_TEXT)
  if (file.state === 'Being read') return json(res, 409, { error: 'being_read' })
  if (file.state === 'Could not be read') return json(res, 409, { error: 'not_read' })
  const text = fileText(file)
  if (text.length <= most) return json(res, 200, { text, cut: false })
  let head = text.slice(0, most)
  if (!/\s/.test(text[most])) {
    const end = Math.max(head.lastIndexOf(' '), head.lastIndexOf('\n'))
    if (end > 0) head = head.slice(0, end)
  }
  return json(res, 200, { text: head.trimEnd(), cut: true })
}

/** A file's bytes, to be saved (`GET …/items/{id}/original`, web/API.md): the text stands in for them. */
function sendOriginal(res, id) {
  const file = knowledge.files.find((each) => each.id === id)
  if (!file) return json(res, 404, { error: 'not_found' })
  const plain = file.name.replace(/[^A-Za-z0-9._-]/g, '_').replace(/^[._]+|[._]+$/g, '') || 'file'
  res.writeHead(200, {
    'Content-Type': 'application/octet-stream',
    'X-Content-Type-Options': 'nosniff',
    'Content-Disposition': `attachment; filename="${plain}"; filename*=UTF-8''${encodeURIComponent(file.name)}`,
  })
  return res.end(fileText(file))
}

/**
 * A space made by hand (web/API.md): `name`, `description` (none is one too), and the
 * chat on the screen as an optional `thread_id` for the quiet line. Refused while Splash is
 * away, while a turn runs in that chat (`busy`); a `thread_id` that is not words
 * (`thread_id`); words a space can not take (`text`); another space's name, in any case
 * (409 `exists`).
 */
async function makeSpace(req, res) {
  const body = await readJson(req)
  if (Object.hasOwn(body, 'thread_id') && body.thread_id !== null && typeof body.thread_id !== 'string') {
    return json(res, 422, { error: 'thread_id' })
  }
  if (away) return json(res, 409, { error: 'away' })
  const thread = typeof body.thread_id === 'string' ? threads.get(body.thread_id) : undefined
  if (thread && running(thread)) return json(res, 409, { error: 'busy' })
  const name = spaceName(body.name)
  const about = spaceAbout(body.description ?? '')
  if (name === null || about === null) return json(res, 422, { error: 'text' })
  if (nameTaken(name)) return json(res, 409, { error: 'exists' })
  lastSpace += 1
  const space = { kind: 'space', id: `space-${lastSpace}`, name, description: about, state: 'active', date: new Date().toISOString(), links: [] }
  knowledge.spaces.push(space)
  const ref = { kind: 'space', id: space.id }
  return json(res, 201, { changed: [ref], line: handLine(thread, `You made the space ${name}.`, [ref]) })
}

/** One step of a file's reading, after `ms`; cleared by `reset`. */
function afterReading(ms, step) {
  const timer = setTimeout(() => {
    readingTimers.delete(timer)
    step()
  }, ms)
  readingTimers.add(timer)
}

/**
 * The file's reading, as the backend's worker goes through it: waiting (1 s), reading it
 * (1 s), indexing its 6 passages (0.4 s each), saving it (0.6 s), then ready. A file whose
 * name holds "unreadable" could not be read once it is being read.
 */
function readFile(file) {
  const stage = (words, done, of) => {
    file.reading = { stage: words, done, of }
  }
  afterReading(1000, () => {
    stage('Reading it, stage 2 of 4', 0, 0)
    afterReading(1000, () => {
      if (file.name.toLowerCase().includes('unreadable')) {
        file.reading = null
        file.state = 'Could not be read'
        return
      }
      const index = (done) => {
        stage('Indexing it, stage 3 of 4', done, 6)
        if (done < 6) return afterReading(400, () => index(done + 1))
        afterReading(400, () => {
          stage('Saving it, stage 4 of 4', 6, 6)
          afterReading(600, () => {
            file.reading = null
            file.state = 'Ready'
          })
        })
      }
      index(0)
    })
  })
}

/**
 * A file added to Knowledge by hand (web/API.md): one `file` part, an optional `thread_id`
 * for the quiet line, written as `act` writes a tick's. It is at the top of the list at
 * once, waiting to be read (`readFile`). Refusals, besides those of any hand change (away,
 * busy) and a form of another shape (`file`): a name with a control character (`name`),
 * another kind (415 `type`), over 20 MB (413 `too_big`), no bytes (`empty`), the same
 * bytes as a file added before, or the name of a file already there (409 `exists`); a
 * name holding "unreachable" fails (500).
 */
async function addKnowledgeFile(req, res) {
  if (away) return json(res, 409, { error: 'away' })
  const bytes = await readBytes(req, MOST_FILE_BYTES + FORM_ROOM)
  if (bytes === null) return json(res, 413, { error: 'too_big' })
  let form
  try {
    const headers = { 'content-type': req.headers['content-type'] ?? '' }
    form = await new Request('http://stand-in/', { method: 'POST', headers, body: bytes }).formData()
  } catch {
    return json(res, 422, { error: 'file' })
  }
  const file = form.get('file')
  const threadId = form.get('thread_id')
  if (!(file instanceof File) || (threadId !== null && typeof threadId !== 'string')) {
    return json(res, 422, { error: 'file' })
  }
  const thread = threadId === null ? undefined : threads.get(threadId)
  if (thread && running(thread)) return json(res, 409, { error: 'busy' })
  const name = file.name.split(/[/\\]/).at(-1)
  const control = [...name].some((c) => c.charCodeAt(0) < 32 || (c.charCodeAt(0) >= 127 && c.charCodeAt(0) < 160))
  if (control) return json(res, 422, { error: 'name' })
  const dot = name.lastIndexOf('.')
  if (dot <= 0 || !FILE_KINDS.includes(name.slice(dot).toLowerCase())) return json(res, 415, { error: 'type' })
  if (file.size > MOST_FILE_BYTES) return json(res, 413, { error: 'too_big' })
  if (file.size === 0) return json(res, 422, { error: 'empty' })
  const hash = createHash('sha256').update(Buffer.from(await file.arrayBuffer())).digest('hex')
  const known = addedFiles.get(hash)
  if ((known && knowledge.files.includes(known)) || knowledge.files.some((each) => each.name === name)) {
    return json(res, 409, { error: 'exists' })
  }
  if (name.toLowerCase().includes('unreachable')) return json(res, 500, { error: 'stand_in_failed' })
  lastFile += 1
  const added = {
    kind: 'file',
    id: `file-added-${lastFile}`,
    name,
    title: name,
    date: new Date().toISOString(),
    state: 'Being read',
    reading: { stage: 'Waiting to be read, stage 1 of 4', done: 0, of: 0 },
  }
  knowledge.files.push(added)
  addedFiles.set(hash, added)
  readFile(added)
  const ref = { kind: 'file', id: added.id }
  const line = 'You added a file.'
  const turn = thread && !thread.deleting ? thread.turns.at(-1) : undefined
  if (turn) turn.parts.push({ type: 'hand', line, refs: [ref] })
  return json(res, 201, { changed: [ref], line: turn ? line : null })
}

/** `GET /v0/apps`, the apps' items and their acts, and `GET /v0/waiting`. */
async function handleApps(req, res, method, parts, params) {
  const [collection, name, items, id, verb, ...rest] = parts
  if (collection === 'waiting') {
    if (name === undefined && method === 'GET') return json(res, 200, { waiting: waitingList() })
    return json(res, 404, { error: 'not_found' })
  }
  if (name === undefined) {
    if (method !== 'GET') return json(res, 404, { error: 'not_found' })
    return json(res, 200, {
      apps: Object.entries(APPS).map(([app, { title, kind, kinds, search, open, actions, tabs }]) => ({
        app,
        title,
        kind,
        kinds,
        search,
        open: open !== null,
        actions,
        tabs: tabs.map(({ id: tab, label }) => ({ id: tab, label })),
      })),
    })
  }
  if (name === 'knowledge' && items === 'files' && id === undefined && method === 'POST') {
    return addKnowledgeFile(req, res)
  }
  if (name === 'knowledge' && items === 'spaces' && id === undefined && method === 'POST') {
    return makeSpace(req, res)
  }
  if (!Object.hasOwn(APPS, name) || items !== 'items' || rest.length > 0) {
    return json(res, 404, { error: 'not_found' })
  }
  if (id === undefined && method === 'GET') return listItems(res, name, params)
  if (id !== undefined && verb === undefined && method === 'GET') {
    const app = APPS[name]
    const item = app.open && app.find(id)
    if (!item) return json(res, 404, { error: 'not_found' })
    if (name === 'mail' && item.kind !== 'draft' && !mailConnected()) return json(res, 409, { error: 'not_connected' })
    return json(res, 200, app.open(item))
  }
  if (name === 'knowledge' && id !== undefined && verb === 'text' && method === 'GET') {
    return readFileText(res, id, params)
  }
  if (name === 'knowledge' && id !== undefined && verb === 'original' && method === 'GET') {
    return sendOriginal(res, id)
  }
  if (id !== undefined && verb === 'act' && method === 'POST') {
    if (name === 'mail') return actOnDraft(req, res, id)
    if (name === 'reminders') return actOnReminder(req, res, id)
    if (name === 'calendar') return id.startsWith('reminder-') ? actOnReminder(req, res, id) : actOnEvent(req, res, id)
    return name === 'knowledge' ? actOnKnowledge(req, res, id) : act(req, res, name, id)
  }
  return json(res, 404, { error: 'not_found' })
}

async function handle(req, res) {
  const url = new URL(req.url ?? '/', 'http://stand-in')
  const parts = url.pathname.split('/').filter(Boolean)
  const [v0, collection, id, action, requestId, ...rest] = parts
  const method = req.method ?? 'GET'
  if (url.pathname === '/__reset' && method === 'POST') {
    reset()
    res.writeHead(204)
    return res.end()
  }
  if (v0 === 'v0' && (collection === 'apps' || collection === 'waiting')) {
    return handleApps(req, res, method, parts.slice(1), url.searchParams)
  }
  if (v0 === 'v0' && collection === 'meeting') return handleMeeting(req, res, method, parts.slice(2))
  if (v0 === 'v0' && collection === 'profile' && !id && (method === 'GET' || method === 'PUT')) {
    if (method === 'PUT') {
      const { name: given } = await readJson(req)
      if (typeof given !== 'string' || given.trim().length > 40 || /[<>]/.test(given)) return json(res, 422, { error: 'name' })
      nameIs(given.trim())
    }
    const { state, thread_id } = meeting
    return json(res, 200, { name: profileName, meeting: { state, thread_id } })
  }
  if (v0 === 'v0' && collection === 'owner' && !id && method === 'GET') {
    const name = { id: NAME_ID, kind: 'name', text: profileName, revision: nameRevision, observed_at: null }
    const listed = [...(profileName ? [name] : []), ...notes.toReversed()]
    return json(res, 200, { notes: listed.map((each) => ({ source: '', state: 'saved', revision: NOTE_REVISION, spaces: [], ...each })) })
  }
  if (v0 === 'v0' && collection === 'owner' && id && !action && method === 'POST') return changeNote(res, id, await readJson(req))
  const askAgain = collection === 'threads' && action === 'decisions' && rest.join('/') === 'speech'
  const takesNotesBack = collection === 'threads' && action === 'turns' && rest.join('/') === 'unnote'
  const undoes = collection === 'threads' && action === 'changes' && rest.join('/') === 'undo'
  if (v0 !== 'v0' || (rest.length > 0 && !askAgain && !takesNotesBack && !undoes)) return json(res, 404, { error: 'not_found' })
  // Only an answer, a change, an attachment and a turn name something under a chat's action:
  // decisions/{request_id} (and its speech), changes/{request_id}/undo,
  // attachments/{attachment_id}, turns/{turn_id}/unnote; a spoken answer, its played; and a sign-in under way, its again and cancel.
  const signInStep = collection === 'connections' && action === 'signin' && ['again', 'cancel'].includes(requestId)
  const speechPlayed = collection === 'threads' && action === 'speech' && requestId === 'played'
  if (requestId !== undefined && action !== 'decisions' && action !== 'attachments' && !takesNotesBack && !undoes && !signInStep && !speechPlayed) {
    return json(res, 404, { error: 'not_found' })
  }

  if (collection === 'day' && !id && method === 'GET') {
    const date = '2026-12-16'
    return json(res, 200, {
      date, today: date, now: '08:48', revision: 1, seed: null, review: null,
      proposal: null, accepted: null, proposal_stale: false, accepted_stale: false,
      morning: {
        practical: true, name: profileName || 'Mira', at: date + 'T08:48:00', revision: 1, phase: 'brief',
        ideas: [], exercise: null, nudge: null, next_time: null, can_start: false, minutes_free: 72,
        mail_available: true, night_status: 'ready',
        items: [{
          kind: 'event', title: 'Open studio', start: date + 'T10:00:00', end: date + 'T11:00:00',
          location: 'Workshop 2', leave_at: null, update: null,
        }],
      },
    })
  }
  if (collection === 'status' && !id && method === 'GET') {
    return json(res, 200, {
      model: Date.now() < wakingUntil ? 'waking' : 'ready',
      model_label: 'Qwen 4',
      version: 'stand-in',
      away,
    })
  }
  if ((collection === 'prepare' || collection === 'ahead') && !id && method === 'POST') {
    res.writeHead(204)
    return res.end()
  }
  if (collection === 'preparation' && !id && method === 'GET') {
    return json(res, 200, { hour: 3, topics: [], epoch: 0, state: 'off', checked_at: null })
  }
  if (collection === 'settings' && !id && method === 'GET') return json(res, 200, settings)
  if (collection === 'settings' && !id && method === 'PUT') {
    const body = await readJson(req)
    const fits = Object.entries(body).every(
      ([key, value]) => Object.hasOwn(SETTING_VALUES, key) && SETTING_VALUES[key].includes(value),
    )
    if (!fits) return json(res, 422, { error: 'settings' })
    Object.assign(settings, body)
    return json(res, 200, settings)
  }
  if (collection === 'features' && !id && method === 'GET') return json(res, 200, features)
  if (collection === 'features' && id && !action && method === 'PUT') {
    if (!Object.hasOwn(features, id)) return json(res, 404, { error: 'not_found' })
    const feature = features[id]
    const body = await readJson(req)
    const fits =
      body !== null &&
      typeof body === 'object' &&
      !Array.isArray(body) &&
      Object.keys(body).length === 1 &&
      typeof body.on === 'boolean'
    if (!fits) return json(res, 422, { error: 'features' })
    if (!feature.installed) {
      return body.on ? json(res, 422, { error: 'not_installed' }) : json(res, 200, features)
    }
    if (feature.on === body.on) return json(res, 200, features)
    const held = [...threads.values()].some((t) => running(t) || t.memory === 'saving' || t.deleting)
    if (held) return json(res, 409, { error: 'busy' })
    feature.on = body.on
    if (id === 'voice') feature.state = body.on ? 'ready' : 'off'
    return json(res, 200, features)
  }
  if (collection === 'voice' && id === 'preview' && !action && method === 'POST') {
    return readAloud(res)
  }
  if (collection === 'about' && !id && method === 'GET') {
    return json(res, 200, { data_folder: '/Users/someone/Splash/data' })
  }
  if (collection === 'connections' && !id && method === 'GET') {
    return json(res, 200, { connections: CONNECTIONS })
  }
  if (collection === 'connections' && id && method === 'POST') {
    const connection = CONNECTIONS.find((c) => c.name === id)
    if (!connection) return json(res, 404, { error: 'not_found' })
    if (action === 'signin' && (requestId === 'again' || requestId === 'cancel')) {
      if (connection.state !== 'signing_in') return json(res, 409, { error: 'not_signing_in' })
      if (requestId === 'cancel') {
        clearTimeout(signingIn)
        for (const key of Object.keys(connection)) delete connection[key]
        Object.assign(connection, signInBefore)
      }
      return json(res, 200, connection)
    }
    if (connection.state === 'signing_in') return json(res, 409, { error: 'signing_in' })
    if (action === 'signin') {
      const sent = (await readBytes(req, 64 * 1024))?.toString('utf8').trim() ?? '{}'
      const given = sent !== ''
      if (given && !clientGiven(sent)) return json(res, 400, { error: 'client' })
      if (!given && connection.state === 'needs_setup') return json(res, 400, { error: 'client' })
      if (given && connection.state === 'connected') return json(res, 409, { error: 'signed_in' })
      // A connected one widens: it signs in again, and is connected with all it asks for. A
      // client given is kept: cancelled, the sign-in leaves it signed out.
      signInBefore = given ? { name: connection.name, service: connection.service, state: 'signed_out' } : structuredClone(connection)
      delete connection.note
      delete connection.lacks
      delete connection.allow
      connection.state = 'signing_in'
      connection.wait_seconds = SIGN_IN_WAIT_SECONDS
      signingIn = setTimeout(() => {
        connection.state = 'connected'
        delete connection.wait_seconds
      }, SIGN_IN_MS)
      return json(res, 202, connection)
    }
    if (action === 'signout') {
      delete connection.lacks
      delete connection.allow
      delete connection.note
      connection.state = 'signed_out'
      return json(res, 200, connection)
    }
  }
  if (collection === 'jobs' && id && !requestId) {
    const job = jobs.get(id)
    if (!job) return json(res, 404, { error: 'not_found' })
    if (!action && method === 'GET') return json(res, 200, publicJob(job))
    if (action === 'cancel' && method === 'POST') {
      if (jobActive(job)) end(job, 'cancelled')
      return json(res, 200, publicJob(job))
    }
    return json(res, 404, { error: 'not_found' })
  }
  if (collection !== 'threads') return json(res, 404, { error: 'not_found' })

  if (!id) {
    if (method === 'GET') {
      // A chat with no message from the person is not listed; it is read like any chat.
      const list = [...threads.values()]
        .filter((thread) => thread.turns.length > 0)
        .sort((a, b) => b.last_message_at.localeCompare(a.last_message_at))
        .slice(0, LIST_LIMIT)
        .map(summary)
      return json(res, 200, { threads: list })
    }
    if (method === 'POST') return json(res, 201, { thread_id: newThread().thread_id })
    return json(res, 405, { error: 'method_not_allowed' })
  }

  const thread = threads.get(id)
  if (!thread) return json(res, 404, { error: 'not_found' })

  if (!action && method === 'GET') {
    return json(res, 200, {
      thread_id: thread.thread_id,
      title: thread.title,
      ...(thread.hello ? { hello: thread.hello } : {}),
      turns: thread.turns.map((turn) => publicTurn(thread, turn)),
      running: running(thread),
      naming: thread.naming,
      noting: thread.noting,
      memory: thread.memory,
      deleting: thread.deleting,
      created_at: thread.created_at,
      stats: stats(thread),
    })
  }

  if (!action && method === 'DELETE') {
    const unsaved = url.searchParams.get('unsaved')
    if (unsaved !== null && unsaved !== 'save' && unsaved !== 'discard') {
      return json(res, 422, { error: 'unsaved' })
    }
    if (running(thread)) return json(res, 409, { error: 'busy' })
    if (thread.memory === 'saving') {
      if (unsaved === 'save' && thread.deleting) return json(res, 202, { memory: 'saving' })
      return json(res, 409, { error: 'saving' })
    }
    if (thread.memory === 'pending') {
      if (unsaved === null) return json(res, 409, { error: 'not_saved' })
      if (unsaved === 'save') {
        save(thread, true)
        return json(res, 202, { memory: 'saving' })
      }
    }
    threads.delete(thread.thread_id)
    for (const each of [...notes, ...ticked.values()]) if (each.thread_id === thread.thread_id) Object.assign(each, { thread_id: null, turn_id: null })
    if (meeting.thread_id === thread.thread_id) {
      setMeeting(meeting.state === 'done' ? 'done' : meeting.first && thread.turns.length === 0 ? 'new' : 'skipped')
    }
    res.writeHead(204)
    return res.end()
  }

  if (action === 'save' && method === 'POST') {
    if (running(thread) || thread.deleting) return json(res, 409, { error: 'busy' })
    if (thread.memory === 'pending') save(thread, false)
    if (thread.memory === 'saving') return json(res, 202, { memory: 'saving' })
    res.writeHead(204)
    return res.end()
  }

  if (action === 'attachments' && !requestId && method === 'POST') {
    const type = (req.headers['content-type'] ?? '').split(';')[0].trim()
    const bytes = await readBytes(req, MOST_PICTURE_BYTES)
    if (bytes === null) return json(res, 413, { error: 'too_large' })
    if (!isOfType(bytes, type)) return json(res, 415, { error: 'type' })
    const attachment = { id: randomUUID().replaceAll('-', ''), kind: 'image', media_type: type }
    thread.files.set(attachment.id, { ...attachment, bytes })
    return json(res, 201, { ...attachment, bytes: bytes.length })
  }

  if (action === 'attachments' && requestId && method === 'GET') {
    const file = thread.files.get(requestId)
    if (!file) return json(res, 404, { error: 'not_found' })
    res.writeHead(200, {
      'content-type': file.media_type,
      'cache-control': 'private, max-age=31536000, immutable',
    })
    return res.end(file.bytes)
  }

  if (action === 'messages' && method === 'POST') {
    const body = await readJson(req)
    const text = typeof body.text === 'string' ? body.text.trim() : ''
    const clientId = typeof body.client_id === 'string' ? body.client_id : ''
    const ids = body.attachments ?? []
    const known =
      Array.isArray(ids) &&
      ids.length <= MOST_PICTURES &&
      new Set(ids).size === ids.length &&
      ids.every((id) => typeof id === 'string' && thread.files.has(id))
    if (!known) return json(res, 422, { error: 'attachments' })
    if (!text && ids.length === 0) return json(res, 422, { error: 'empty' })
    const pasted = body.pasted ?? []
    if (!Array.isArray(pasted) || !pasted.every((piece) => typeof piece === 'string')) {
      return json(res, 422, { error: 'pasted' })
    }
    // `screen` absent: a surface with no screen (Terminal, a test harness), so the chat's
    // last list counts as the screen. `null`: a page with nothing open, so a number asks.
    const sent = Object.hasOwn(body, 'screen')
    const checked = sent && body.screen !== null ? screenOf(thread, body.screen) : null
    if (sent && body.screen !== null && checked === null) return json(res, 422, { error: 'screen' })
    // Knowledge on the screen is read as nothing open: the assistant is told nothing of it.
    const screen = checked?.app === 'knowledge' ? null : checked
    if (thread.deleting || thread.memory === 'saving') return json(res, 409, { error: 'busy' })
    // The same client_id again (a retry after a lost connection) joins its turn.
    if (thread.run && thread.run.clientId === clientId && thread.run.joinable()) {
      return stream(res, thread.run, 0)
    }
    if (running(thread)) return json(res, 409, { error: 'busy' })
    if (away) return json(res, 409, { error: 'away' })
    if (body.open === true && (body.voice_input !== true || ids.length > 0)) return json(res, 422, { error: 'open' })
    if (thread.turns.length === 0 && !thread.hello) thread.title = text ? titleOf(text) : '[picture]'
    thread.last_message_at = new Date().toISOString()
    thread.memory = 'pending'
    // A message sent while a question waits answers it.
    const waiting = waitingPart(thread)
    if (waiting) waiting.outcome = 'left'
    /** @type {Turn} */
    const attachments = ids.map((id) => {
      const { kind, media_type } = thread.files.get(id)
      return { id, kind, media_type }
    })
    /** @type {Turn} */
    const turn = {
      turn_id: randomUUID(),
      user: text,
      voice_input: body.voice_input === true,
      ...(pasted.length > 0 && { pasted }),
      user_attachments: attachments,
      parts: [],
      reply_attachments: [],
      jobIds: [],
      steps: [],
      sources: [],
      stopped: null,
      ending: null,
    }
    thread.turns.push(turn)
    const seen = screen
      ? newSnapshot(thread, 'screen', screen.app, screen.what, screen.rows, screen.open)
      : sent
        ? null
        : lastList(thread)
    thread.run = new Run(thread, turn, clientId, script(text, waiting, thread, attachments.length, seen))
    thread.run.speak = body.speak === true
    thread.run.open = body.open === true
    thread.run.answers = waiting
    thread.run.voiceMs = text.toLowerCase().includes('late voice') ? VOICE_LATE_MS : VOICE_READY_MS
    thread.run.start()
    return stream(res, thread.run, 0)
  }

  if (askAgain && method === 'POST') {
    const asked = waitingPart(thread)?.decision
    if (asked?.request_id !== requestId) return json(res, 404, { error: 'not_found' })
    return readAloud(res, [{ text: asked.needs_press ? 'Press the button for this one.' : asked.title, ms: 300 }])
  }

  if (action === 'decisions' && requestId && method === 'POST') {
    const body = await readJson(req)
    if (body.answer !== 'yes' && body.answer !== 'no') return json(res, 422, { error: 'answer' })
    const waiting = waitingPart(thread)
    if (waiting?.decision.request_id !== requestId) return json(res, 409, { error: 'decided' })
    if (running(thread) || thread.deleting || thread.memory === 'saving') {
      return json(res, 409, { error: 'busy' })
    }
    if (away) return json(res, 409, { error: 'away' })
    thread.last_message_at = new Date().toISOString()
    thread.memory = 'pending'
    // Recorded at once, so a join reads from here: doing for a yes, declined for a no.
    waiting.outcome = body.answer === 'yes' ? 'doing' : 'declined'
    const turn = thread.turns.at(-1)
    const clientId = typeof body.client_id === 'string' ? body.client_id : null
    thread.run = new Run(thread, turn, clientId, answerScript(requestId, body.answer))
    thread.run.speak = !!clientId
    thread.run.start()
    return stream(res, thread.run, 0)
  }

  if (action === 'events' && method === 'GET') {
    const after = Number(url.searchParams.get('after') ?? '0')
    if (!thread.run || !thread.run.joinable()) {
      res.writeHead(204)
      return res.end()
    }
    return stream(res, thread.run, Number.isFinite(after) ? after : 0)
  }

  if (action === 'take-back' && method === 'POST') {
    const { client_id: clientId } = await readJson(req)
    const { run } = thread
    return json(res, 200, { taken: run !== null && run.clientId === clientId && run.takeBack() })
  }

  if (undoes && method === 'POST') {
    const changed = thread.turns.some(({ parts }) =>
      parts.some((part) => (part.type === 'change' ? part.change : part.decision)?.request_id === requestId))
    if (!changed || !made.has(requestId)) return json(res, 404, { error: 'not_found' })
    if (away) return json(res, 409, { error: 'away' })
    if (thread.deleting || thread.memory === 'saving') return json(res, 409, { error: 'busy' })
    return json(res, 200, putBackChange(requestId))
  }

  if (takesNotesBack && method === 'POST') {
    unnote(requestId)
    res.writeHead(204)
    return res.end()
  }

  if (action === 'stop' && method === 'POST') {
    return json(res, 200, { stopped: thread.run ? thread.run.stop() : false })
  }

  if (action === 'speech' && !requestId && method === 'GET') {
    const run = thread.run
    if (!run || !run.speak || run.clientId !== url.searchParams.get('client_id')) {
      return json(res, 404, { error: 'not_found' })
    }
    if (run.speechTaken) return json(res, 409, { error: 'taken' })
    run.speechTaken = true
    return speech(res, run)
  }

  if (action === 'speech' && requestId === 'played' && method === 'POST') {
    const run = thread.run
    if (!run || !run.speak || run.clientId !== url.searchParams.get('client_id')) {
      return json(res, 404, { error: 'not_found' })
    }
    res.writeHead(204)
    return res.end()
  }

  return json(res, 404, { error: 'not_found' })
}

/** What `settings`, `features` and `CONNECTIONS` hold at the start, for `reset`. */
const SETTINGS_AT_START = structuredClone(settings)
const FEATURES_AT_START = structuredClone(features)
const CONNECTIONS_AT_START = structuredClone(CONNECTIONS)

/**
 * `POST /__reset`, for the browser tests only (not part of web/API.md): the stand-in as it
 * starts. Every turn, job and file being read stops where it is (its readers' streams end,
 * its timers are cleared, so nothing set going before lands after), the chats are the
 * example chats again (so no question waits anywhere), the reminders, the calendar and
 * Knowledge are back as they started
 * (`seed`), and the model, settings, switches and connections (Gmail signed in) are as they
 * were. The mailbox is never changed by the stand-in.
 */
function reset() {
  for (const thread of threads.values()) {
    const run = thread.run
    if (!run) continue
    for (const timer of run.timers) clearTimeout(timer)
    run.ended = true
    for (const reader of [...run.readers]) reader.end()
    for (const reader of [...run.speechReaders]) reader.stop()
  }
  threads.clear()
  for (const job of jobs.values()) clearTimeout(job.timer)
  jobs.clear()
  for (const timer of readingTimers) clearTimeout(timer)
  readingTimers.clear()
  addedFiles.clear()
  away = null
  wakingUntil = 0
  answers.clear()
  made.clear()
  lastReminder = REMINDERS_AT_START.length
  profileName = ''
  nameRevision = 1
  notes = []
  changes.clear()
  ticked.clear()
  setMeeting('new')
  clearTimeout(signingIn)
  reminders.splice(0, reminders.length, ...REMINDERS_AT_START.map((reminder) => ({ ...reminder })))
  EVENTS.splice(0, EVENTS.length, ...EVENTS_AT_START.map((event) => ({ ...event })))
  drafts.splice(0, drafts.length, ...DRAFTS_AT_START.map(draftAtStart))
  asked.clear()
  for (const key of Object.keys(settings)) delete settings[key]
  Object.assign(settings, structuredClone(SETTINGS_AT_START))
  for (const [name, feature] of Object.entries(structuredClone(FEATURES_AT_START))) Object.assign(features[name], feature)
  signInBefore = null
  CONNECTIONS.forEach((connection, index) => {
    for (const key of Object.keys(connection)) delete connection[key]
    Object.assign(connection, structuredClone(CONNECTIONS_AT_START[index]))
  })
  seed()
}

/** Starts the stand-in on 127.0.0.1:`port`, with the example chats. */
export function startMockServer(port) {
  seed()
  const server = createServer((req, res) => {
    handle(req, res).catch((error) => {
      console.error(error)
      if (!res.headersSent) json(res, 500, { error: 'stand_in_failed' })
      else res.end()
    })
  })
  return new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(port, '127.0.0.1', () => resolve(server))
  })
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const port = Number(process.env.SPLASH_MOCK_PORT ?? 8787)
  await startMockServer(port)
  console.log(`Stand-in backend on http://127.0.0.1:${port}`)
}
