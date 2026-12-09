// A stand-in for the backend of web/API.md, for development and the browser tests.
// Node only, no dependency. Chats live in memory and start with a few examples. Turns are
// scripted and paced like the real thing (first sign after about 0.8 s, then about 35
// words a second). The message picks the script:
//   "electricity"  reads the mail, then asks to delete a reminder (a note and a warning)
//   "five"         asks to add the reminder at 5:00 PM; while the reminder question waits,
//                  this corrects it (`replaces`, and `was` "4:00 PM")
//   "remind"       asks to add the reminder "Submit the receipt" on Thursday at 4:00 PM
//   "delete reminder 2"  with the Reminders list on the screen, asks to delete the
//                  reminder of that row, which is marked (`asking`) while the question
//                  waits; a yes deletes it and lists the tab again
//   "mark reminder 2 done"  the same, asking to mark that reminder done (its card has a
//                  "Status" row, as the backend's change card does); a yes marks it done
//                  and lists the tab again
//   "reminders"    opens Reminders on today's reminders (a `view` event), then one line
//   "calendar"     a look-up (tool_call, tool_result), then the answer
//   "what's on"    opens Calendar on today's events, or tomorrow's when the message says
//                  "tomorrow", or the next 30 days' (a long list) when it says "month",
//                  then one line
//   "time is it"   opens the Clock, then one line
//   "close"        the assistant closes the app: a `view` event with no view, then one line
//   "email"        finds the five latest emails: the chat's Mail view (a `view` event),
//                  then one line.
//   "draw …"       (a message that starts with "draw") sets a picture to be made: a
//                  look-up, a `job` event, then "I'm on it." The job waits 2.5 s, then
//                  works through 9 steps, 0.7 s each, and is done with a small square
//                  picture, which the turn's `reply_attachments` then hold. "hold" in
//                  the message stops it once 4 of its 9 steps are finished (drawing step
//                  5) until it is cancelled; "fail" makes it fail as its third step
//                  ends. Each chat
//                  has its own line of jobs (so a job held in one test never holds up
//                  another's): a second picture asked for in a chat waits behind the first,
//                  its `ahead` saying how many. `GET /v0/jobs/{id}` reads a job and
//                  `POST /v0/jobs/{id}/cancel` cancels it; an unknown id is a 404.
//   "video …"      (a message that starts with "video") asks first: a card of kind
//                  "video" with the prompt (the message, built out long) and its length
//                  ("8 seconds" in the message, at the nearest of 4, 8, 15 and 30; else
//                  15). A yes sets the video to be made and says nothing: the `job` event,
//                  then `done`. It waits in its chat's line, like a picture; while it works
//                  Splash is away (status `away`; a message, an answer or a model switch is
//                  refused with 409 `away`). Each 4-second piece is read, drawn (8 steps),
//                  sharpened (3) and given its sound, about 2.1 s a piece, then the pieces
//                  are joined and it is done with a video file (MP4 bytes that play
//                  nothing). "hold" stops it at piece 2's first step until it is
//                  cancelled; "fail" fails it once 5 steps are finished.
// A view the assistant opens takes the place of any other app's. Through `POST …/view`
// Mail's rows open and close, a Reminders row is ticked done or not done (at once; the
// tab is listed again, so the row leaves it), each app's tabs make new lists, Mail's
// search makes one, `close` closes the app (the chat then has no view), and `start` opens
// an app (Mail when none is named) on its first tab, in place of another app's; it is
// stale on a view of its own app. A search for "unreachable" fails as Mail not reached
// (502). A chat's view versions only go up, across apps and closes too. Mail's Unread tab
// is a list long enough to scroll, and a search for "policy" finds a long email. Calendar
// and Clock views have the backend's shape.
// A list's first batch is 25 rows; `more` appends the next 25 (after a short wait) and
// stops at 200. Long lists: Mail's search for "subscribed" (240 older emails: past the
// ceiling) or for "Garden Weekly" (30), Reminders' Later tab (45), and Calendar's next 30
// days (50). A view's `window` is the first and last rows on the screen: rows 1 to 8 until
// the page reports them (none for an empty list). The report changes no version, and is
// taken while a turn runs or a question waits.
// A Mail view says when Gmail gave its list (`fetched_at`): at once, but for a search for
// "library", shown from a page kept a minute; about 0.6 s later that list is listed again
// behind it, with a newly arrived email at its top, as a new view (once per chat, while
// the chat still shows that list, nothing open, no turn running and no question waiting).
//   "policy"       a long Markdown answer with a list
//   "slow"         a long stream, to stop or reload into
//   "cut"          ends cut_off
//   "fail"         ends model_error, with no text
//   "wake"         the model is waking: status says so and the first sign takes 3 s
//   otherwise      a short answer
// A turn outlives its reader: it can be joined (events?after=n) and stopped. A question is
// answered through its decisions call: a yes makes the change (a second), then the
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
// same id twice is refused. A message with pictures, sent while the model in use takes none
// (`takes`), is not answered: it ends `unsupported` with one ending delta, the sentence,
// which the chat keeps as the turn's `ending` (its parts stay empty). Of the models, the
// second (qwen3.5) takes no pictures: a test switches to it for that ending.
// Settings lists three models (`MODELS`), one that can not use tools. A switch is refused
// as busy while any turn runs or any chat is being saved or deleted; otherwise the model
// is waking for 3 s, as status says. Its spoken replies and voice are kept (`/v0/settings`).
// Voice is off (`/v0/voice` is not served: a test that wants it on stands it in), but the
// sample line of Settings is spoken (`/v0/voice/preview`: about 2.4 s of silence). Of the
// features (`/v0/features`), voice is not installed and pictures are installed and switched
// on; switched off, a "draw …" message ends with the stand-in's sentence (`PICTURES_OFF`)
// and makes no picture. A switch is refused as busy as a model switch is. Of its
// connections (`CONNECTIONS`) Gmail is connected, Google Calendar signed out and Google
// Drive not set up. A sign-in runs for about 3 s, then is connected; a sign-out is at once.

import { randomUUID } from 'node:crypto'
import { createServer } from 'node:http'
import { fileURLToPath } from 'node:url'
import { crc32, deflateSync } from 'node:zlib'

const FIRST_SIGN_MS = 800
const WAKE_MS = 3000
const WORD_MS = 1000 / 35
const LOOKUP_MS = 1200
const JOINABLE_AFTER_END_MS = 60_000
const QUIET_MS = 10_000
const LIST_LIMIT = 100
const NAMING_MS = 2000
/** How long the next batch of a list takes. */
const MORE_MS = 400
/** A list's first batch, and each one after it. */
const BATCH = 25
/** The most rows a list holds. */
const CEILING = 200
/** The rows taken as on the screen before the page reports them: the first 8. */
const WINDOW_GUESS = 8
/** The most rows a window holds, from its first. */
const WINDOW_MOST = 20
/** How old a kept page of Gmail's is when a list is shown from it. */
const KEPT_AGE_MS = 60_000
/** How long after a list from a kept page is shown it is listed again behind it. */
const AGAIN_MS = 600
const SAVING_MS = 3000
const WINDOW_TOKENS = 16384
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

/** A picture job: its steps, and the stand-in's pace through them. */
const JOB_STEPS = 9
/** How long a job first in line waits before it starts working. */
const JOB_WAIT_MS = 2500
const JOB_STEP_MS = 700
/** Where a job asked to "hold" stays, and where one asked to "fail" fails. */
const JOB_HOLD_STEP = 4
const JOB_FAIL_STEP = 3
const JOB_ERROR = 'The picture engine stopped before the picture was finished.'
const JOB_REPLY = "I'm on it."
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
    unread: false,
    starred: false,
    messages: [
      {
        who: sender.split(' <')[0],
        when: `${when}, 7:00 AM`,
        text: `${subject}.\n\nYou are getting this because you subscribed.`,
      },
    ],
  }
})

/**
 * The mailbox of the Mail view, newest first, each email with the messages of its thread.
 * A sender is written as mail writes it: `Name <address>`, or only the address. The five
 * newest are a chat's first list; the older ones (one of them a long email, "The new travel
 * policy, in full") are reached through the Unread tab, which then scrolls, and a search;
 * the oldest (`ARCHIVE`) through a search alone.
 */
const INBOX = [
  {
    sender: 'Mark Davies <mark.davies@example.com>',
    subject: 'Re: Hiking trip Saturday',
    when: '9:27 AM',
    unread: true,
    starred: false,
    messages: [
      {
        who: 'You',
        when: 'Yesterday, 8:15 PM',
        text: 'Still on for Saturday? What time should we meet?',
      },
      {
        who: 'Mark Davies',
        when: 'Today, 9:27 AM',
        text: 'Yes! How about 8:00 at the island trailhead?\n\nThe forecast looks clear. Map: https://maps.example.com/trailhead\n\nMark',
      },
    ],
  },
  {
    sender: '"Sarah Chen" <sarah.chen@example.com>',
    subject: 'Dinner next week?',
    when: 'Yesterday',
    unread: true,
    starred: true,
    messages: [
      {
        who: 'Sarah Chen',
        when: 'Yesterday, 6:02 PM',
        text: "Are you free Thursday? There's a new Thai place near the office.\n\nSarah",
      },
    ],
  },
  {
    sender: 'Amazon.com <shipment-tracking@amazon.example>',
    subject: 'Your order has shipped',
    when: 'Mon',
    unread: false,
    starred: false,
    messages: [
      {
        who: 'Amazon',
        when: 'Mon, 11:40 AM',
        text: 'Your package is on its way and should arrive Wednesday.',
      },
    ],
  },
  {
    sender: 'Amazon.com <shipment-tracking@amazon.example>',
    subject: 'Delivered: your package',
    when: 'Mon',
    unread: false,
    starred: false,
    messages: [
      { who: 'Amazon', when: 'Mon, 4:12 PM', text: 'Your package was left at the front door.' },
    ],
  },
  {
    sender: 'billing@acme-accounting.example',
    subject: 'Invoice #4471 for November',
    when: 'Nov 28',
    unread: true,
    starred: false,
    messages: [
      {
        who: 'Acme Accounting',
        when: 'Nov 28, 10:05 AM',
        text: 'Please find attached invoice #4471 for November.\nAmount due: $1,240.00 by December 15.',
      },
    ],
  },
  {
    sender: 'People Team <people@northwind.example>',
    subject: 'The new travel policy, in full',
    when: 'Nov 27',
    unread: true,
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
    unread,
    starred: false,
    messages: [{ who: sender.split(' <')[0], when: `${when}, 8:30 AM`, text: `${subject}.` }],
  })),
  ...ARCHIVE,
]

/** The emails the All tab and a chat's first list show: the newest ones. */
const LATEST = 5

/** The tabs along the top of the Mail list, in order, with the title of each one's list. */
const TABS = [
  { id: 'all', label: 'All', title: 'Latest', keep: (_email, index) => index < LATEST },
  { id: 'unread', label: 'Unread', title: 'Unread', keep: (email) => email.unread },
  { id: 'starred', label: 'Starred', title: 'Starred', keep: (email) => email.starred },
]

/** The version of a chat's next view: one more than any it had, of any app, closed ones too. */
function nextVersion(thread) {
  thread.viewVersion += 1
  return thread.viewVersion
}

/** The apps a chat's view can be of; `start` with no app opens Mail. */
const APPS = ['mail', 'reminders', 'calendar', 'clock']

/**
 * The reminders, as the backend keeps them: their text, their day (in days from today),
 * the time of day if any, and whether they are done. Each chat ticks its own copy, so one
 * browser test never changes another's list.
 */
const REMINDERS = [
  { text: 'Return the library book', day: -1, time: null, done: false },
  { text: 'Call the dentist', day: 0, time: null, done: false },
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
]

/**
 * The Reminders tabs, in order, each with what it lists: Today (due today, and the overdue
 * ones), This week (the next 7 days, today first), Later (after them) and Done.
 */
const REMINDER_TABS = [
  { id: 'today', label: 'Today', keep: (r) => !r.done && r.day <= 0 },
  { id: 'week', label: 'This week', keep: (r) => !r.done && r.day >= 0 && r.day <= 6 },
  { id: 'later', label: 'Later', keep: (r) => !r.done && r.day > 6 },
  { id: 'done', label: 'Done', keep: (r) => r.done },
]

/** A day as the backend writes it for a person: "Monday, December 7", with " at 4:00 PM". */
function dayInWords(day, time) {
  const date = new Date()
  date.setDate(date.getDate() + day)
  const words = date.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' })
  return time ? `${words} at ${time}` : words
}

/** The minutes into the day of a time of day as written ("5:00 PM"); none comes first. */
function minutesOf(time) {
  if (!time) return -1
  const [, hours, minutes, half] = /^(\d+):(\d+) (AM|PM)$/.exec(time)
  return ((Number(hours) % 12) + (half === 'PM' ? 12 : 0)) * 60 + Number(minutes)
}

/** A chat's reminders, copied from `REMINDERS` the first time it asks. */
function remindersOf(thread) {
  thread.reminders ??= REMINDERS.map((reminder) => ({ ...reminder }))
  return thread.reminders
}

/**
 * The first `shown` rows of a list (`all`, numbered), at least a batch and never past the
 * ceiling, as a view holds them, whether the list goes on (`more`), and the rows taken as
 * on the screen before the page says (`window`).
 */
function paged(all, shown = BATCH) {
  const limit = Math.min(all.length, CEILING)
  const count = Math.min(Math.max(shown, BATCH), limit)
  const rows = all.slice(0, count)
  return { rows, more: count < limit, window: firstWindow(rows) }
}

/** The rows taken as on the screen until the page reports them (none of an empty list). */
function firstWindow(rows) {
  return rows.length === 0 ? null : { first: 1, last: Math.min(rows.length, WINDOW_GUESS) }
}

/**
 * The rows of a Reminders tab, all of them: by day, then time (none first), numbered;
 * overdue ones (not done, of a day before today) say so.
 */
function reminderRows(thread, tab) {
  const chosen = REMINDER_TABS.find((t) => t.id === tab)
  return remindersOf(thread)
    .filter(chosen.keep)
    .sort((a, b) => a.day - b.day || minutesOf(a.time) - minutesOf(b.time))
    .map((r, index) => ({
      n: index + 1,
      text: r.text,
      when: dayInWords(r.day, r.time),
      done: r.done,
      overdue: !r.done && r.day < 0,
    }))
}

/** A chat's new Reminders view: the first `shown` reminders of a tab. */
function remindersView(thread, tab = 'today', shown = BATCH) {
  return {
    app: 'reminders',
    version: nextVersion(thread),
    title: REMINDER_TABS.find((t) => t.id === tab).label,
    as_of: new Date().toISOString(),
    filter: { tab, search: null },
    tabs: REMINDER_TABS.map(({ id, label }) => ({ id, label })),
    ...paged(reminderRows(thread, tab), shown),
    open: null,
    asking: null,
  }
}

/** The reminder a Reminders view shows at row `n`, found by its text. */
function reminderAt(thread, view, n) {
  const row = view.rows.find((r) => r.n === n)
  return row && remindersOf(thread).find((r) => r.text === row.text && r.done === row.done)
}

/** The events of the Calendar, each with its day (in days from today), start and end. */
const EVENTS = [
  { title: 'Dentist', day: 0, start: '3:30 PM', end: '4:15 PM', where: "Dr. Lee's office" },
  { title: 'Team stand-up', day: 1, start: '9:00 AM', end: '9:30 AM', where: 'Video call' },
  {
    title: 'Lunch with Sarah',
    day: 1,
    start: '11:30 AM',
    end: '12:30 PM',
    where: 'The Thai place near the office',
  },
  { title: 'Happy hour', day: 1, start: '5:30 PM', end: '7:00 PM', where: null },
  { title: 'Pottery class with Maya', day: 3, start: '10:00 AM', end: '12:00 PM', where: 'Clay Corner Studio' },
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
]

/** The Calendar tabs, in order: Today, Tomorrow and This week (the next 7 days). */
const CALENDAR_TABS = [
  { id: 'today', label: 'Today', keep: (e) => e.day === 0 },
  { id: 'tomorrow', label: 'Tomorrow', keep: (e) => e.day === 1 },
  { id: 'week', label: 'This week', keep: (e) => e.day >= 0 && e.day <= 6 },
]

/** The list the assistant opens for "this month", which is no tab: the next 30 days. */
const NEXT_30_DAYS = { id: 'month', label: 'Next 30 days', keep: (e) => e.day >= 0 && e.day <= 30 }

/**
 * Two times of day as the backend writes them: "9:00–9:30 AM" with one AM/PM when both
 * share it, "11:30 AM–12:30 PM" when not.
 */
function span(start, end) {
  return start.slice(-2) === end.slice(-2) ? `${start.slice(0, -3)}–${end}` : `${start}–${end}`
}

/**
 * The rows of a Calendar list (a tab, or the next 30 days), all of them, in the backend's
 * shape: each event with its times (with its day in a list of several days) and place.
 */
function eventRows(list) {
  const chosen = list === NEXT_30_DAYS.id ? NEXT_30_DAYS : CALENDAR_TABS.find((t) => t.id === list)
  const days = list === 'week' || list === NEXT_30_DAYS.id
  return EVENTS.filter(chosen.keep).map((event, index) => ({
    n: index + 1,
    title: event.title,
    when: days ? `${dayInWords(event.day)}, ${span(event.start, event.end)}` : span(event.start, event.end),
    where: event.where,
  }))
}

/** A chat's new Calendar view: the first `shown` events of a tab, or of the next 30 days (no tab). */
function calendarView(thread, list = 'today', shown = BATCH) {
  const month = list === NEXT_30_DAYS.id
  return {
    app: 'calendar',
    version: nextVersion(thread),
    title: month ? NEXT_30_DAYS.label : CALENDAR_TABS.find((t) => t.id === list).label,
    as_of: new Date().toISOString(),
    filter: { tab: month ? null : list, search: null },
    tabs: CALENDAR_TABS.map(({ id, label }) => ({ id, label })),
    ...paged(eventRows(list), shown),
    open: null,
    asking: null,
  }
}

/** A time of day as the backend writes it for a person: "2:30 PM". */
function timeOfDay(date) {
  return date.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })
}

/**
 * A chat's new Clock view, in the backend's shape: what is still to come today, and the
 * time and date the view was made ("Sunday, December 6 at 2:30 PM"), which the page does
 * not show.
 */
function clockView(thread) {
  const now = new Date()
  return {
    app: 'clock',
    version: nextVersion(thread),
    title: 'Clock',
    as_of: now.toISOString(),
    filter: { tab: null, search: null },
    tabs: [],
    ...paged([
      { n: 1, text: 'Dentist', when: '3:30 PM' },
      { n: 2, text: 'Submit the receipt', when: '5:00 PM' },
      { n: 3, text: 'Dinner with Maya', when: '7:30 PM' },
    ]),
    open: null,
    asking: null,
    now: dayInWords(0, timeOfDay(now)),
  }
}

/** A chat's new view of `app`, on its first tab. */
function firstView(thread, app) {
  if (app === 'reminders') return remindersView(thread)
  if (app === 'calendar') return calendarView(thread)
  if (app === 'clock') return clockView(thread)
  return listView(thread)
}

/** The tabs of a view's app, as ids. */
function tabsOf(view) {
  return view.tabs.map((tab) => tab.id)
}

/**
 * The rows of a Mail list, all of them: a tab's (the five latest emails for "all", every
 * unread one for "unread"), or the user's search words' (`search`, matched in the sender,
 * the subject and the text).
 */
function mailRows(thread, tab, search) {
  const words = search?.toLowerCase()
  const keep = words
    ? (email) =>
        [email.sender, email.subject, ...email.messages.map((m) => m.text)].some((text) =>
          text.toLowerCase().includes(words),
        )
    : TABS.find((t) => t.id === tab).keep
  return mailbox(thread)
    .filter(keep)
    .map(({ messages: _messages, ...row }, index) => ({ n: index + 1, ...row }))
}

/** A chat's mailbox, newest first: the mail that arrived while it was open, then `INBOX`. */
function mailbox(thread) {
  return [...thread.arrived, ...INBOX]
}

/**
 * A chat's new Mail view, nothing open: the first batch of a tab's list, or of a search's.
 * Gmail gave it just now (`fetched_at`), unless it came from a page kept a minute (`kept`).
 */
function listView(thread, { tab = 'all', search = null } = {}, kept = false) {
  const now = new Date()
  return {
    app: 'mail',
    version: nextVersion(thread),
    title: search ? `With "${search}"` : TABS.find((t) => t.id === tab).title,
    as_of: now.toISOString(),
    fetched_at: new Date(now.getTime() - (kept ? KEPT_AGE_MS : 0)).toISOString(),
    filter: { tab: search ? null : tab, search },
    tabs: TABS.map(({ id, label }) => ({ id, label })),
    ...paged(mailRows(thread, tab, search)),
    open: null,
    asking: null,
  }
}

/** The email that arrives while a search for "library" is shown from a kept page. */
const ARRIVING = {
  sender: 'City Library <notices@citylibrary.example>',
  subject: 'Your reserved book is ready to collect',
  when: '10:02 AM',
  unread: true,
  starred: false,
  messages: [
    {
      who: 'City Library',
      when: 'Today, 10:02 AM',
      text: 'The book you reserved is ready. It will be kept for you at the front desk for seven days.',
    },
  ],
}

/**
 * Behind a search for "library" shown from a kept page (the view at `shown`), as the
 * backend lists a list again behind a click: Gmail has a newer email, so the list is made
 * again as a new view, only while the chat still shows that very list, nothing open, no
 * turn running and no question waiting, and only once (the next time the rows are the same).
 */
function listAgain(thread, shown) {
  const view = thread.view
  if (view?.version !== shown || view.open || running(thread) || waitingPart(thread)) return
  if (thread.arrived.includes(ARRIVING)) return
  thread.arrived.unshift(ARRIVING)
  thread.view = listView(thread, { search: view.filter.search })
}

/** All the rows of the list a view shows, from its filter: what its next batch is cut from. */
function allRows(thread, view) {
  if (view.app === 'reminders') return reminderRows(thread, view.filter.tab)
  if (view.app === 'calendar') return eventRows(view.filter.tab ?? NEXT_30_DAYS.id)
  if (view.app === 'mail') return mailRows(thread, view.filter.tab, view.filter.search)
  return view.rows
}

/**
 * @typedef {{ type: 'text', text: string }
 *   | { type: 'decision', decision: Decision, outcome: string }} Part
 */
/** @typedef {{ id: string, kind: 'image' | 'audio' | 'video', media_type: string }} Attachment */
/**
 * @typedef {{
 *   turn_id: string, user: string, user_attachments: Attachment[], parts: Part[],
 *   reply_attachments: Attachment[], jobIds: string[], stopped: string | null,
 *   ending: string | null
 * }} Turn
 */
/**
 * @typedef {{
 *   request_id: string, kind: string, title: string, action: string,
 *   rows: { label: string, value: string, was: string | null }[],
 *   note: string | null, warning: string | null,
 *   done: string, not_done: string, failed: string, replaces: string | null
 * }} Decision
 */
/**
 * What the stand-in does after an answer: the sentence of the change, what it says after
 * a yes and after a no (nothing when empty), for a question about a row on the screen, the
 * view after it, and for a question before a video, the job a yes starts.
 * @typedef {{ label: string, yes: string, no: string, view?: (answer: string) => object,
 *   job?: (run: Run) => object }} Answers
 */
/**
 * @typedef {{
 *   thread_id: string, title: string, last_message_at: string, created_at: string,
 *   turns: Turn[], run: Run | null, naming: boolean,
 *   memory: 'none' | 'pending' | 'saving' | 'saved', deleting: boolean,
 *   view: object | null, viewVersion: number, arrived: object[],
 *   files: Map<string, Attachment & { bytes: Buffer }>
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
 * Sets a picture to be made for the chat's turn: "hold" and "fail" in the message say how
 * it goes; the rest of what follows "draw" says what is made. It waits in its chat's line.
 */
function newJob(thread, turn, message) {
  lastJob += 1
  const words = message
    .replace(/^draw\b/i, '')
    .replace(/\b(hold|fail)\b/gi, '')
    .replace(/\s+/g, ' ')
    .trim()
  const job = {
    id: `job_${lastJob}`,
    kind: 'picture',
    thread,
    turn,
    state: 'waiting',
    step: 0,
    description: words ? words.charAt(0).toUpperCase() + words.slice(1) : 'A picture',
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

/** A turn as web/API.md gives it, with its jobs as they stand. */
function publicTurn({ jobIds, ...turn }) {
  return { ...turn, jobs: jobIds.map((id) => publicJob(jobs.get(id))) }
}

/** The models Settings offers: one of them can not use tools, one takes no pictures. */
const MODELS = [
  { name: 'maternion/spark-x2.6:4b', label: 'Spark', size_bytes: 3_461_000_000, parameters: '4.4B', tools: true, takes: ['image'] },
  { name: 'qwen3.5:9b-q4_K_M', label: 'Qwen 3.5', size_bytes: 6_591_000_000, parameters: '9.7B', tools: true, takes: [] },
  { name: 'gemma3:12b', label: 'Gemma 3', size_bytes: 8_149_000_000, parameters: '12.2B', tools: false, takes: ['image'] },
]

/** The largest picture a chat takes. */
const MOST_PICTURE_BYTES = 5 * 1024 * 1024
/** The most pictures one message carries. */
const MOST_PICTURES = 4
/** The sentence of a turn whose model (`model`) can not take the message's pictures. */
function unsupported(model) {
  const seeing = MODELS.filter((m) => m.tools && m.takes.includes('image')).map((m) => m.label)
  const { label } = MODELS.find((m) => m.name === model)
  return `${label} can't see pictures. Choose one that can in Settings: ${seeing.join(', ')}.`
}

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
let currentModel = MODELS[0].name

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

/** The connections of this stand-in: one of each state the page draws a button for. */
const CONNECTIONS = [
  { name: 'gmail', service: 'Gmail', state: 'connected' },
  { name: 'calendar', service: 'Google Calendar', state: 'signed_out' },
  { name: 'drive', service: 'Google Drive', state: 'needs_setup' },
]
const SIGN_IN_MS = 3000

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

/** A question, with a fresh request id, and what follows its answer. */
function ask(question, after) {
  lastRequest += 1
  const decision = { ...question, request_id: `call_${lastRequest}` }
  answers.set(decision.request_id, after)
  return decision
}

/**
 * The reminder of the approved screens at `time` ("4:00 PM" or "5:00 PM"). A correction names
 * the question it replaces, with `was` on the time.
 */
function reminderQuestion(time, replaces) {
  const hour = time === '5:00 PM' ? 'five' : 'four'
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
    {
      label: 'Adding the reminder…',
      yes: `Done. I'll remind you on Thursday at ${hour} to submit the receipt.`,
      no: "Okay, I won't add it.",
    },
  )
}

function deleteQuestion() {
  return ask(
    {
      kind: 'reminder',
      title: 'Delete this reminder?',
      action: 'Delete reminder',
      rows: [
        { label: 'Reminder', value: 'Pay the electricity bill', was: null },
        { label: 'When', value: 'Monday, December 7', was: null },
      ],
      note: "This can't be undone.",
      warning:
        'Splash read an email before asking this. Emails can carry hidden instructions, so check this is what you asked for.',
      done: 'Reminder deleted',
      not_done: 'Not deleted',
      failed: "Couldn't delete the reminder",
      replaces: null,
    },
    {
      label: 'Deleting the reminder…',
      yes: 'Done. The reminder to pay the electricity bill is gone.',
      no: "Okay, I'll keep it.",
    },
  )
}

/**
 * The question about row `row` of the Reminders list on the screen (`view`): delete that
 * reminder? A yes deletes it and lists the tab again; either answer ends the question's
 * mark on the row.
 */
function deleteRowQuestion(thread, view, row) {
  return ask(
    {
      kind: 'reminder',
      title: 'Delete this reminder?',
      action: 'Delete reminder',
      rows: [
        { label: 'Reminder', value: `${row.n} · ${row.text}`, was: null },
        { label: 'When', value: row.when, was: null },
      ],
      note: "This can't be undone.",
      warning: null,
      done: 'Reminder deleted',
      not_done: 'Not deleted',
      failed: "Couldn't delete the reminder",
      replaces: null,
    },
    {
      label: 'Deleting the reminder…',
      yes: `Deleted: "${row.text}".`,
      no: "Okay, I'll keep it.",
      view: (answer) => {
        if (answer !== 'yes') return { ...thread.view, asking: null }
        const reminder = reminderAt(thread, view, row.n)
        if (reminder) thread.reminders = remindersOf(thread).filter((r) => r !== reminder)
        // Listed again as far as it was loaded.
        return remindersView(thread, view.filter.tab, view.rows.length)
      },
    },
  )
}

/**
 * The question about row `row` of the Reminders list on the screen (`view`): mark that
 * reminder done? Its card is the backend's change card, with the "Status" row. A yes marks
 * it done and lists the tab again; either answer ends the question's mark on the row.
 */
function doneRowQuestion(thread, view, row) {
  return ask(
    {
      kind: 'reminder',
      title: 'Change this reminder?',
      action: 'Change reminder',
      rows: [
        { label: 'Reminder', value: row.text, was: null },
        { label: 'When', value: row.when, was: null },
        { label: 'Status', value: 'Done', was: 'Not done' },
      ],
      note: null,
      warning: null,
      done: 'Reminder changed',
      not_done: 'Not changed',
      failed: "Couldn't change the reminder",
      replaces: null,
    },
    {
      label: 'Changing the reminder…',
      yes: `Marked done: "${row.text}".`,
      no: "Okay, I'll leave it.",
      view: (answer) => {
        if (answer !== 'yes') return { ...thread.view, asking: null }
        const reminder = reminderAt(thread, view, row.n)
        if (reminder) reminder.done = true
        return remindersView(thread, view.filter.tab)
      },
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
    {
      label: 'Starting your video…',
      yes: '',
      no: 'Okay, no video.',
      job: (run) => publicJob(newVideoJob(run.thread, run.turn, message, description, seconds)),
    },
  )
}

/**
 * The scripted events of a turn, each with its time from the start in ms. `waiting` is the
 * question the chat's last turn waits on, which this message answers.
 */
function script(message, waiting, thread, pictures = 0) {
  const text = message.toLowerCase()
  /** @type {{ at: number, event: string, data: object }[]} */
  const steps = []
  let at = text.includes('wake') ? WAKE_MS : FIRST_SIGN_MS
  const model = MODELS.find((m) => m.name === currentModel)
  if (pictures > 0 && !model?.takes.includes('image')) {
    steps.push({ at, event: 'delta', data: { text: unsupported(currentModel), ending: true } })
    steps.push({ at, event: 'done', data: { stopped: 'unsupported' } })
    return steps
  }
  const say = (answer) => {
    for (const piece of pieces(answer)) {
      steps.push({ at, event: 'delta', data: { text: piece } })
      at += WORD_MS
    }
  }
  const done = (stopped) => steps.push({ at, event: 'done', data: { stopped } })
  const decide = (decision) => {
    steps.push({ at, event: 'decision', data: decision })
    done('needs_decision')
  }

  if (/^draw\b/.test(text) && !features.pictures.on) {
    steps.push({ at, event: 'tool_call', data: { name: 'make_picture', label: 'Setting up your picture…' } })
    at += 300
    steps.push({ at, event: 'tool_result', data: { name: 'make_picture', ok: true } })
    at += 300
    say(PICTURES_OFF)
    done(null)
  } else if (/^draw\b/.test(text)) {
    steps.push({ at, event: 'tool_call', data: { name: 'make_picture', label: 'Setting up your picture…' } })
    at += 300
    steps.push({ at, event: 'tool_result', data: { name: 'make_picture', ok: true } })
    // Made when it is sent, for the turn it belongs to.
    steps.push({ at, event: 'job', data: (run) => publicJob(newJob(run.thread, run.turn, message)) })
    at += 300
    say(JOB_REPLY)
    done(null)
  } else if (/^video\b/.test(text)) {
    steps.push({ at, event: 'tool_call', data: { name: 'make_video', label: 'Setting up your video…' } })
    at += 300
    steps.push({ at, event: 'tool_result', data: { name: 'make_video', ok: true } })
    decide(videoQuestion(message))
  } else if (text.includes('electricity')) {
    steps.push({ at, event: 'tool_call', data: { name: 'mail_search', label: 'Reading your mail…' } })
    at += LOOKUP_MS
    steps.push({ at, event: 'tool_result', data: { name: 'mail_search', ok: true } })
    at += 300
    decide(deleteQuestion())
  } else if (text.includes('five')) {
    const corrects = waiting?.decision.kind === 'reminder' ? waiting.decision.request_id : null
    decide(reminderQuestion('5:00 PM', corrects))
  } else if (/mark reminder \d+ done/.test(text)) {
    // As "delete reminder N": the row is marked while the question waits.
    const n = Number(/mark reminder (\d+) done/.exec(text)[1])
    const view = thread.view
    const row = view?.app === 'reminders' ? view.rows.find((r) => r.n === n) : undefined
    if (row) {
      steps.push({ at, event: 'view', data: { view: { ...view, asking: n } } })
      decide(doneRowQuestion(thread, view, row))
    } else {
      say(`There is no reminder ${n} on the screen.`)
      done(null)
    }
  } else if (/delete reminder \d+/.test(text)) {
    // A question about a row of the Reminders list on the screen: the row is marked while
    // it waits.
    const n = Number(/delete reminder (\d+)/.exec(text)[1])
    const view = thread.view
    const row = view?.app === 'reminders' ? view.rows.find((r) => r.n === n) : undefined
    if (row) {
      steps.push({ at, event: 'view', data: { view: { ...view, asking: n } } })
      decide(deleteRowQuestion(thread, view, row))
    } else {
      say(`There is no reminder ${n} on the screen.`)
      done(null)
    }
  } else if (text.includes('reminders')) {
    const view = remindersView(thread)
    steps.push({ at, event: 'tool_call', data: { name: 'list_reminders', label: 'Checking your reminders…' } })
    at += LOOKUP_MS
    steps.push({ at, event: 'tool_result', data: { name: 'list_reminders', ok: true } })
    steps.push({ at, event: 'view', data: { view } })
    at += 300
    const count = view.rows.length
    say(`You have ${count} ${count === 1 ? 'reminder' : 'reminders'} today.`)
    done(null)
  } else if (text.includes('remind')) {
    decide(reminderQuestion('4:00 PM', null))
  } else if (text.includes('calendar')) {
    steps.push({
      at,
      event: 'tool_call',
      data: { name: 'calendar_search', label: 'Checking your calendar…' },
    })
    at += LOOKUP_MS
    steps.push({ at, event: 'tool_result', data: { name: 'calendar_search', ok: true } })
    at += 300
    say(CALENDAR_ANSWER)
    done(null)
  } else if (text.includes("what's on")) {
    const list = text.includes('month') ? NEXT_30_DAYS.id : text.includes('tomorrow') ? 'tomorrow' : 'today'
    const view = calendarView(thread, list)
    steps.push({ at, event: 'tool_call', data: { name: 'list_events', label: 'Checking your calendar…' } })
    at += LOOKUP_MS
    steps.push({ at, event: 'tool_result', data: { name: 'list_events', ok: true } })
    steps.push({ at, event: 'view', data: { view } })
    at += 300
    const count = eventRows(list).length
    const when = { month: 'in the next 30 days', tomorrow: 'tomorrow', today: 'today' }[list]
    say(`You have ${count} ${count === 1 ? 'event' : 'events'} ${when}.`)
    done(null)
  } else if (text.includes('time is it')) {
    steps.push({ at, event: 'view', data: { view: clockView(thread) } })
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
  } else if (text.includes('close')) {
    steps.push({ at, event: 'tool_call', data: { name: 'close_app', label: 'Closing Mail…' } })
    at += 300
    steps.push({ at, event: 'tool_result', data: { name: 'close_app', ok: true } })
    steps.push({ at, event: 'view', data: { view: null } })
    at += 300
    say('Closed Mail.')
    done(null)
  } else if (text.includes('email')) {
    steps.push({ at, event: 'tool_call', data: { name: 'find_emails', label: 'Checking your mail…' } })
    at += LOOKUP_MS
    steps.push({ at, event: 'tool_result', data: { name: 'find_emails', ok: true } })
    steps.push({ at, event: 'view', data: { view: listView(thread) } })
    at += 300
    say('Here are your 5 latest emails.')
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
    steps.push({ at, event: 'outcome', data: { request_id: requestId, outcome: 'done' } })
    // A picture or a video started: the job, made when it is sent.
    if (after.job) steps.push({ at, event: 'job', data: after.job })
  } else {
    steps.push({ at, event: 'outcome', data: { request_id: requestId, outcome: 'declined' } })
  }
  // A question about a row of the list on the screen: the list as it is after the answer.
  if (after.view) steps.push({ at, event: 'view', data: { view: after.view(answer) } })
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
 * far (ids from 1) and who is reading them. `clientId` is `null` for an answer's.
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
  }

  start() {
    if (this.clientId !== null) {
      if (this.turn.user.toLowerCase().includes('wake')) wakingUntil = Date.now() + WAKE_MS
      this.push('turn', { thread_id: this.thread.thread_id, client_id: this.clientId })
    }
    for (const step of this.steps) {
      const data = () => (typeof step.data === 'function' ? step.data(this) : step.data)
      this.timers.push(setTimeout(() => this.push(step.event, data()), step.at))
    }
  }

  push(event, data) {
    if (this.ended) return
    const message = { id: this.events.length + 1, event, data }
    this.events.push(message)
    if (event === 'delta' && data.ending) {
      this.turn.ending = (this.turn.ending ?? '') + data.text
    } else if (event === 'delta') {
      const last = this.turn.parts.at(-1)
      if (last?.type === 'text') last.text += data.text
      else this.turn.parts.push({ type: 'text', text: data.text })
    }
    if (event === 'decision') {
      this.turn.parts.push({ type: 'decision', decision: data, outcome: 'waiting' })
      const replaced = data.replaces && decisionPart(this.thread, data.replaces)
      if (replaced) replaced.outcome = 'replaced'
    }
    if (event === 'outcome') {
      const part = decisionPart(this.thread, data.request_id)
      if (part) part.outcome = data.outcome
    }
    if (event === 'view') this.thread.view = data.view
    if (event === 'job' && !this.turn.jobIds.includes(data.id)) this.turn.jobIds.push(data.id)
    if (event === 'done') {
      this.ended = true
      this.endedAt = Date.now()
      this.turn.stopped = data.stopped
      this.thread.last_message_at = new Date().toISOString()
      for (const timer of this.timers) clearTimeout(timer)
      if (data.stopped === null && this.thread.turns.length === 1) name(this.thread)
    }
    for (const reader of [...this.readers]) {
      reader.send(message)
      if (this.ended) reader.end()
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
    thread.title = nameOf(thread.turns[0].user) || thread.title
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
    memory,
    deleting: false,
    view: null,
    viewVersion: 0,
    arrived: [],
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
 * The sample line in the voice Settings has, as the speech of an answer comes: its pieces
 * (silence at 24 kHz) a little apart, then `end`. Stops when the page lets go of it.
 */
function preview(res) {
  res.writeHead(200, {
    'content-type': 'text/event-stream',
    'cache-control': 'no-cache',
    connection: 'keep-alive',
  })
  const started = Date.now()
  let seq = 0
  const timer = setInterval(() => {
    const piece = PREVIEW_PIECES[seq]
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

async function readJson(req) {
  const chunks = []
  for await (const chunk of req) chunks.push(chunk)
  try {
    return JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}')
  } catch {
    return {}
  }
}

async function handle(req, res) {
  const url = new URL(req.url ?? '/', 'http://stand-in')
  const [v0, collection, id, action, requestId, ...rest] = url.pathname.split('/').filter(Boolean)
  const method = req.method ?? 'GET'
  if (v0 !== 'v0' || rest.length > 0) return json(res, 404, { error: 'not_found' })
  // Only an answer and an attachment name something under a chat's action:
  // decisions/{request_id}, attachments/{attachment_id}.
  if (requestId !== undefined && action !== 'decisions' && action !== 'attachments') {
    return json(res, 404, { error: 'not_found' })
  }

  if (collection === 'status' && !id && method === 'GET') {
    return json(res, 200, {
      model: Date.now() < wakingUntil ? 'waking' : 'ready',
      version: 'stand-in',
      away,
    })
  }
  if (collection === 'prepare' && !id && method === 'POST') {
    res.writeHead(204)
    return res.end()
  }
  if (collection === 'models' && !id && method === 'GET') {
    return json(res, 200, { current: currentModel, models: MODELS })
  }
  if (collection === 'models' && id === 'current' && !action && method === 'PUT') {
    const body = await readJson(req)
    const chosen = MODELS.find((model) => model.name === body.model)
    if (!chosen) return json(res, 404, { error: 'unknown' })
    if (!chosen.tools) return json(res, 422, { error: 'no_tools' })
    if (chosen.name === currentModel) return json(res, 200, { current: currentModel })
    if (away) return json(res, 409, { error: 'away' })
    const held = [...threads.values()].some((t) => running(t) || t.memory === 'saving' || t.deleting)
    if (held) return json(res, 409, { error: 'busy' })
    currentModel = chosen.name
    wakingUntil = Date.now() + WAKE_MS
    return json(res, 200, { current: currentModel })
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
    return preview(res)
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
    if (connection.state === 'signing_in') return json(res, 409, { error: 'signing_in' })
    if (action === 'signin') {
      if (connection.state === 'needs_setup') return json(res, 409, { error: 'needs_setup' })
      connection.state = 'signing_in'
      setTimeout(() => {
        connection.state = 'connected'
      }, SIGN_IN_MS)
      return json(res, 202, connection)
    }
    if (action === 'signout') {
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
      // A chat with no message from the person (new, or only an app opened in it) is not
      // listed; it is read like any chat.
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
      turns: thread.turns.map(publicTurn),
      running: running(thread),
      naming: thread.naming,
      memory: thread.memory,
      deleting: thread.deleting,
      created_at: thread.created_at,
      stats: stats(thread),
      view: thread.view,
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
    if (thread.deleting || thread.memory === 'saving') return json(res, 409, { error: 'busy' })
    // The same client_id again (a retry after a lost connection) joins its turn.
    if (thread.run && thread.run.clientId === clientId && thread.run.joinable()) {
      return stream(res, thread.run, 0)
    }
    if (running(thread)) return json(res, 409, { error: 'busy' })
    if (away) return json(res, 409, { error: 'away' })
    if (thread.turns.length === 0) thread.title = text ? titleOf(text) : '[picture]'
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
      user_attachments: attachments,
      parts: [],
      reply_attachments: [],
      jobIds: [],
      stopped: null,
      ending: null,
    }
    thread.turns.push(turn)
    thread.run = new Run(thread, turn, clientId, script(text, waiting, thread, attachments.length))
    thread.run.start()
    return stream(res, thread.run, 0)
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
    thread.run = new Run(thread, turn, null, answerScript(requestId, body.answer))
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

  if (action === 'view' && method === 'POST') {
    // In the backend's order: what the click can not read, then busy, then the view, then
    // what the open app does not do. `window` is no click: it is taken while a turn runs or
    // a question waits, and keeps the version.
    const body = await readJson(req)
    const click = body.action
    const starting = click === 'start'
    const onRow = ['open', 'done', 'undone'].includes(click)
    if (
      (!['back', 'tab', 'search', 'more', 'close', 'start', 'window'].includes(click) && !onRow) ||
      (!starting && !Number.isInteger(body.version))
    ) {
      return json(res, 422, { error: 'click' })
    }
    if (onRow && !Number.isInteger(body.row)) return json(res, 422, { error: 'row' })
    if (click === 'search' && (typeof body.query !== 'string' || !body.query.trim())) {
      return json(res, 422, { error: 'query' })
    }
    if (click === 'window') {
      if (!Number.isInteger(body.first) || !Number.isInteger(body.last)) return json(res, 422, { error: 'window' })
      const shown = thread.view
      if (!shown) return json(res, 404, { error: 'not_found' })
      if (body.version !== shown.version) return json(res, 409, { error: 'stale' })
      const listed = (n) => shown.rows.some((row) => row.n === n)
      if (body.first > body.last || !listed(body.first) || !listed(body.last)) {
        return json(res, 422, { error: 'window' })
      }
      // A window taller than the backend keeps is cut from its first row.
      const last = Math.min(body.last, body.first + WINDOW_MOST - 1)
      thread.view = { ...shown, window: { first: body.first, last } }
      return json(res, 200, { view: thread.view })
    }
    const app = starting ? (body.app ?? 'mail') : null
    if (starting && !APPS.includes(app)) return json(res, 422, { error: 'app' })
    if (running(thread) || waitingPart(thread)) return json(res, 409, { error: 'busy' })
    const view = thread.view
    if (!view && !starting) return json(res, 404, { error: 'not_found' })
    // `start` replaces another app's view, and is stale on a view of its own app.
    if (view && (starting ? view.app === app : body.version !== view.version)) {
      return json(res, 409, { error: 'stale' })
    }
    if (starting) {
      thread.view = firstView(thread, app)
      return json(res, 200, { view: thread.view })
    }
    if (click === 'tab' && !tabsOf(view).includes(body.tab)) return json(res, 422, { error: 'tab' })
    const does = { mail: ['open', 'search'], reminders: ['done', 'undone'] }[view.app] ?? []
    if ((onRow || click === 'search') && !does.includes(click)) {
      return json(res, 422, { error: 'click' })
    }
    if (click === 'search' && body.query.toLowerCase().includes('unreachable')) {
      return json(res, 502, { error: 'not_opened' })
    }
    if (click === 'close') {
      thread.view = null
      return json(res, 200, { view: null })
    }
    if (click === 'tab') {
      thread.view =
        view.app === 'reminders'
          ? remindersView(thread, body.tab)
          : view.app === 'calendar'
            ? calendarView(thread, body.tab)
            : listView(thread, { tab: body.tab })
      return json(res, 200, { view: thread.view })
    }
    if (click === 'search') {
      const words = body.query.trim()
      const kept = words.toLowerCase() === 'library'
      thread.view = listView(thread, { search: words }, kept)
      if (kept) setTimeout(() => listAgain(thread, thread.view.version), AGAIN_MS)
      return json(res, 200, { view: thread.view })
    }
    if (click === 'more') {
      if (!view.more) return json(res, 422, { error: 'more' })
      await new Promise((resolve) => setTimeout(resolve, MORE_MS))
      // Another click changed the view while the batch was read (a report of the rows on the
      // screen keeps its version).
      const now = thread.view
      if (now?.version !== view.version) return json(res, 409, { error: 'stale' })
      // The same list with the next batch after its rows, which keep their numbers.
      const next = paged(allRows(thread, now), now.rows.length + BATCH)
      const rows = [...now.rows, ...next.rows.slice(now.rows.length)]
      thread.view = { ...now, version: nextVersion(thread), rows, more: next.more }
      return json(res, 200, { view: thread.view })
    }
    if (click === 'done' || click === 'undone') {
      // Done at once; the tab is listed again, as far as it was loaded, so the row leaves it.
      const reminder = reminderAt(thread, view, body.row)
      if (!reminder) return json(res, 422, { error: 'row' })
      reminder.done = click === 'done'
      thread.view = remindersView(thread, view.filter.tab, view.rows.length)
      return json(res, 200, { view: thread.view })
    }
    let open = null
    if (click === 'open') {
      const row = view.rows.find((r) => r.n === body.row)
      if (!row) return json(res, 422, { error: 'row' })
      const email = mailbox(thread).find((e) => e.sender === row.sender && e.subject === row.subject)
      open = { n: row.n, subject: row.subject, messages: email.messages }
    }
    thread.view = { ...view, version: nextVersion(thread), open }
    return json(res, 200, { view: thread.view })
  }

  if (action === 'stop' && method === 'POST') {
    return json(res, 200, { stopped: thread.run ? thread.run.stop() : false })
  }

  return json(res, 404, { error: 'not_found' })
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
