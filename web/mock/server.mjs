// A stand-in for the backend of web/API.md, for development and the browser tests.
// Node only, no dependency. Chats live in memory and start with a few examples. Turns are
// scripted and paced like the real thing (first sign after about 0.8 s, then about 35
// words a second). The message picks the script:
//   "calendar"  a look-up (tool_call, tool_result), then the answer
//   "policy"    a long Markdown answer with a list
//   "slow"      a long stream, to stop or reload into
//   "cut"       ends cut_off
//   "fail"      ends model_error, with no text
//   "wake"      the model is waking: status says so and the first sign takes 3 s
//   otherwise   a short answer
// A turn outlives its reader: it can be joined (events?after=n) and stopped.
// After a chat's first answer it is named (for about two seconds; the name is the first
// three words of its first message, so a chat keeps the start of its title). A chat is
// saved to memory and deleted by the tables of web/API.md; saving one (on its own or
// before deleting it) takes about three seconds, and fails for a chat whose title holds
// "stubborn", which is then kept as it was.

import { randomUUID } from 'node:crypto'
import { createServer } from 'node:http'
import { fileURLToPath } from 'node:url'

const FIRST_SIGN_MS = 800
const WAKE_MS = 3000
const WORD_MS = 1000 / 35
const LOOKUP_MS = 1200
const JOINABLE_AFTER_END_MS = 60_000
const QUIET_MS = 10_000
const LIST_LIMIT = 100
const NAMING_MS = 2000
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

/** @typedef {{ turn_id: string, user: string, answer: string, stopped: string | null }} Turn */
/**
 * @typedef {{
 *   thread_id: string, title: string, last_message_at: string, created_at: string,
 *   turns: Turn[], run: Run | null, naming: boolean,
 *   memory: 'none' | 'pending' | 'saving' | 'saved', deleting: boolean
 * }} Thread
 */

/** @type {Map<string, Thread>} */
const threads = new Map()
let wakingUntil = 0

/** Splits text into the pieces a model would stream, keeping every space and line break. */
function pieces(text) {
  return text.match(/\s*\S+/g) ?? []
}

/** The scripted events of a turn, each with its time from the start in ms. */
function script(message) {
  const text = message.toLowerCase()
  /** @type {{ at: number, event: string, data: object }[]} */
  const steps = []
  let at = text.includes('wake') ? WAKE_MS : FIRST_SIGN_MS
  const say = (answer) => {
    for (const piece of pieces(answer)) {
      steps.push({ at, event: 'delta', data: { text: piece } })
      at += WORD_MS
    }
  }
  const done = (stopped) => steps.push({ at, event: 'done', data: { stopped } })

  if (text.includes('calendar')) {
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
  } else {
    say(SHORT_ANSWER)
    done(null)
  }
  return steps
}

/** A running (or recently ended) turn: its events so far and who is reading them. */
class Run {
  constructor(thread, turn, clientId) {
    this.thread = thread
    this.turn = turn
    this.clientId = clientId
    /** @type {{ id: number, event: string, data: object }[]} */
    this.events = []
    this.readers = new Set()
    this.timers = []
    this.ended = false
    this.endedAt = 0
  }

  start() {
    const steps = script(this.turn.user)
    if (this.turn.user.toLowerCase().includes('wake')) wakingUntil = Date.now() + WAKE_MS
    this.push('turn', { thread_id: this.thread.thread_id, client_id: this.clientId })
    for (const step of steps) {
      this.timers.push(setTimeout(() => this.push(step.event, step.data), step.at))
    }
  }

  push(event, data) {
    if (this.ended) return
    const message = { id: this.events.length + 1, event, data }
    this.events.push(message)
    if (event === 'delta') this.turn.answer += data.text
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

/** Names a chat after its first answer, about two seconds later. */
function name(thread) {
  thread.naming = true
  setTimeout(() => {
    thread.naming = false
    thread.title = nameOf(thread.turns[0].user)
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
  const words = answered.reduce((sum, turn) => sum + pieces(turn.user + ' ' + turn.answer).length, 0)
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
    thread.turns.push({ turn_id: randomUUID(), user, answer, stopped: null })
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
    longChat.turns.push({ turn_id: randomUUID(), user, answer, stopped: null })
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
  const [v0, collection, id, action, ...rest] = url.pathname.split('/').filter(Boolean)
  const method = req.method ?? 'GET'
  if (v0 !== 'v0' || rest.length > 0) return json(res, 404, { error: 'not_found' })

  if (collection === 'status' && !id && method === 'GET') {
    return json(res, 200, {
      model: Date.now() < wakingUntil ? 'waking' : 'ready',
      version: 'stand-in',
    })
  }
  if (collection === 'prepare' && !id && method === 'POST') {
    res.writeHead(204)
    return res.end()
  }
  if (collection !== 'threads') return json(res, 404, { error: 'not_found' })

  if (!id) {
    if (method === 'GET') {
      const list = [...threads.values()]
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
      turns: thread.turns,
      running: running(thread),
      naming: thread.naming,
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

  if (action === 'messages' && method === 'POST') {
    const body = await readJson(req)
    const text = typeof body.text === 'string' ? body.text.trim() : ''
    const clientId = typeof body.client_id === 'string' ? body.client_id : ''
    if (!text) return json(res, 422, { error: 'empty' })
    if (thread.deleting || thread.memory === 'saving') return json(res, 409, { error: 'busy' })
    // The same client_id again (a retry after a lost connection) joins its turn.
    if (thread.run && thread.run.clientId === clientId && thread.run.joinable()) {
      return stream(res, thread.run, 0)
    }
    if (running(thread)) return json(res, 409, { error: 'busy' })
    if (thread.turns.length === 0) thread.title = titleOf(text)
    thread.last_message_at = new Date().toISOString()
    thread.memory = 'pending'
    /** @type {Turn} */
    const turn = { turn_id: randomUUID(), user: text, answer: '', stopped: null }
    thread.turns.push(turn)
    thread.run = new Run(thread, turn, clientId)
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
