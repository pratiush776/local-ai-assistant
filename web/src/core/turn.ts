import { readJob } from './api'
import type { Attachment, DecisionPart, Job, Part, Show, ShownPart, Source, Step, TurnEvent } from './types'

/** A turn as it is being drawn from its event stream. */
export interface LiveTurn {
  /** Your message. */
  user: string
  /** The files attached to your message. */
  user_attachments: Attachment[]
  /** What the assistant has shown so far, in order: text and questions. */
  parts: Part[]
  /** The pictures the turn set to be made, in order, each as its event last sent it. */
  jobs: Job[]
  /** The steps that ended, in order: those recorded for it, then one per `tool_result`. */
  steps: Step[]
  /** What the answer used: none until its `sources` event, which comes once before `done`. */
  sources: Source[]
  /** The sentence of the look-up (or change) in progress, until it is over or another replaces it. */
  label: string | null
  /** The id of the last event applied. Events at or below it are replays and are ignored. */
  lastId: number
  ended: boolean
  /** How it ended, once `ended`: `null` for a normal answer, else the code. */
  stopped: string | null
  /** The sentence the backend ended it with, if it sent one (an `unsupported` turn's). */
  ending: string | null
  /** The sources its answer cites, in the order it first cites them, once they are sent. */
  sources: Source[]
  /**
   * Code's line for a step that only changed the screen (`early`), while the turn decides
   * whether there is more: the text part at `at`, and the blank lines sent since that set
   * off the text that will take its place (`gap`).
   */
  early: { at: number; gap: string } | null
}

/** A show as the chat records it, a part of its turn: the item open on it by its ref. */
export function shownPart(show: Show): ShownPart {
  return { type: 'shown', show: { ...show, open: show.open?.ref ?? null }, count: show.rows.length }
}

/** A list of emails shown that still holds an email: a row, or the one open on it. */
const holdsMail = (part: Part): boolean =>
  part.type === 'shown' && part.show.app === 'mail' && (part.show.rows.length > 0 || part.show.open !== null)

/**
 * `parts` with Mail's rows taken out (Gmail was signed out, or is not connected): a list of
 * emails shown keeps its words and how many it showed, and holds no row and no email open,
 * so Open on its turn's line opens none. The same array when no part holds an email.
 */
export function withoutMail(parts: Part[]): Part[] {
  if (!parts.some(holdsMail)) return parts
  return parts.map((part) =>
    part.type === 'shown' && holdsMail(part) ? { ...part, show: { ...part.show, rows: [], open: null } } : part,
  )
}

/**
 * A turn drawn live from `parts`, `jobs`, `steps` and `sources` on: nothing (a message just
 * sent) or what was recorded.
 */
export function startTurn(
  user: string,
  parts: Part[] = [],
  attachments: Attachment[] = [],
  jobs: Job[] = [],
  steps: Step[] = [],
  sources: Source[] = [],
): LiveTurn {
  return {
    user,
    user_attachments: attachments,
    parts,
    jobs,
    steps,
    sources: [],
    label: null,
    lastId: 0,
    ended: false,
    stopped: null,
    ending: null,
    sources,
    early: null,
  }
}

/** The turn's parts without its early line, if it has one. */
const withoutEarly = (turn: LiveTurn): Part[] =>
  turn.early === null ? turn.parts : turn.parts.filter((_, index) => index !== turn.early?.at)

export function applyEvent(turn: LiveTurn, event: TurnEvent): LiveTurn {
  if (turn.ended || event.id <= turn.lastId) return turn
  const next = { ...turn, lastId: event.id }
  switch (event.event) {
    case 'turn':
      return next
    case 'tool_result': {
      // The step ended: its line joins the turn's steps. The sentence stays until the next
      // event replaces it.
      const { name, line, ok } = event.data
      return { ...next, steps: [...turn.steps, { name, line, ok }] }
    }
    case 'delta': {
      // The sentence the turn ends with is drawn as its ending line, not as its text.
      if (event.data.ending) return { ...next, ending: (turn.ending ?? '') + event.data.text, label: null }
      // Blank lines alone leave an early line standing: the text after them takes its place.
      if (turn.early !== null && event.data.text.trim() === '') {
        return { ...next, early: { ...turn.early, gap: turn.early.gap + event.data.text } }
      }
      const before = withoutEarly(turn)
      const text = (turn.early?.gap ?? '') + event.data.text
      const last = before.at(-1)
      const parts: Part[] =
        last?.type === 'text'
          ? [...before.slice(0, -1), { type: 'text', text: last.text + text }]
          : [...before, { type: 'text', text }]
      return { ...next, parts, label: null, early: null }
    }
    case 'early': {
      // The step's line is the answer for now: the step's working line ends with it.
      const before = withoutEarly(turn)
      return {
        ...next,
        parts: [...before, { type: 'text', text: event.data.text }],
        label: null,
        early: { at: before.length, gap: '' },
      }
    }
    case 'tool_call':
      return { ...next, label: event.data.label }
    case 'decision':
      return {
        ...next,
        parts: [...turn.parts, { type: 'decision', decision: event.data, outcome: 'waiting' }],
        label: null,
      }
    case 'outcome': {
      // The change it named is over: its sentence goes with it.
      const { request_id, outcome } = event.data
      const parts = turn.parts.map((part) =>
        part.type === 'decision' && part.decision.request_id === request_id
          ? { ...part, outcome }
          : part,
      )
      return { ...next, parts, label: null }
    }
    case 'show':
      // The island closed is no part: there is nothing to show again.
      if (event.data.app === null) return next
      return { ...next, parts: [...turn.parts, shownPart(event.data)] }
    case 'changed':
      return next
    case 'sources':
      return { ...next, sources: event.data.sources }
    case 'job': {
      // A job of a kind or state the page does not know is not drawn.
      const job = readJob(event.data)
      if (!job) return next
      const known = turn.jobs.some((j) => j.id === job.id)
      const jobs = known ? turn.jobs.map((j) => (j.id === job.id ? job : j)) : [...turn.jobs, job]
      return { ...next, jobs }
    }
    case 'sources':
      return { ...next, sources: Array.isArray(event.data.sources) ? event.data.sources : [] }
    case 'done':
      // An early line no text took the place of is not the answer: the turn went on.
      return {
        ...next,
        parts: withoutEarly(turn),
        label: null,
        ended: true,
        stopped: event.data.stopped,
        early: null,
      }
  }
}

/** What the screen shows for a turn that has not ended. */
export type Moment =
  | { kind: 'waiting' }
  | { kind: 'working'; label: string }
  /** A yes is being carried out: the card shows the dot, and the sentence once it comes. */
  | { kind: 'doing'; label: string | null }
  | { kind: 'answering' }
  /** A question was just asked: the card says it, and the turn ends at once. */
  | { kind: 'asking' }
  | { kind: 'ended' }

export function momentOf(turn: LiveTurn): Moment {
  if (turn.ended) return { kind: 'ended' }
  const last = turn.parts.at(-1)
  if (last?.type === 'decision' && last.outcome === 'doing') return { kind: 'doing', label: turn.label }
  if (turn.label !== null) return { kind: 'working', label: turn.label }
  if (last?.type === 'text') return { kind: 'answering' }
  if (last?.type === 'decision' && last.outcome === 'waiting') return { kind: 'asking' }
  return { kind: 'waiting' }
}

/**
 * Where a running turn that is joined is drawn from (web/API.md): its recorded parts up to
 * and including its last question that is no longer waiting; with none, nothing. Its event
 * stream from 0 begins right after that point.
 */
export function joinStart(parts: Part[]): Part[] {
  const index = parts.findLastIndex(
    (part) => part.type === 'decision' && part.outcome !== 'waiting',
  )
  return parts.slice(0, index + 1)
}

/**
 * Where the turn that answers a question is drawn from: the recorded parts up to and
 * including that question, which reads `doing` after a yes and stays as it is after a no
 * until its outcome comes. `null` when the parts hold no such question.
 */
export function answerStart(parts: Part[], requestId: string, answer: 'yes' | 'no'): Part[] | null {
  const index = parts.findIndex(
    (part) => part.type === 'decision' && part.decision.request_id === requestId,
  )
  if (index < 0) return null
  const asked = parts[index] as DecisionPart
  return [
    ...parts.slice(0, index),
    answer === 'yes' ? { ...asked, outcome: 'doing' } : asked,
  ]
}
