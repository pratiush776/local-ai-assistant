import { readJob } from './api'
import type { Attachment, ChangePart, DecisionPart, Job, Part, PictureIntent, Show, ShownPart, Source, Step, TurnEvent } from './types'
import { withUndo } from './undo'

/** A turn as it is being drawn from its event stream. */
export interface LiveTurn extends PictureIntent {
  voice_input?: boolean
  /** Your message. */
  user: string
  /** The texts pasted into it, for sending it again. */
  pasted?: string[]
  /** The files attached to your message. */
  user_attachments: Attachment[]
  /** What the assistant has shown so far, in order: text, questions and changes made. */
  parts: Part[]
  /** The pictures the turn set to be made, in order, each as its event last sent it. */
  jobs: Job[]
  /** The steps that ended, in order: those recorded for it, then one per `tool_result`. */
  steps: Step[]
  /** The sentence of the look-up (or change) in progress, or still being asked for, until it is over or another replaces it. */
  label: string | null
  /** The id of the last event applied. Events at or below it are replays and are ignored. */
  lastId: number
  ended: boolean
  /** How it ended, once `ended`: `null` for a normal answer, else the code. */
  stopped: string | null
  /** The sentence the backend ended it with, if it sent one (an `unsupported` turn's). */
  ending: string | null
  /** What it read for its answer, the cited ones first, once they are sent. */
  sources: Source[]
}

/** A show as the chat records it, a part of its turn: the item open on it by its ref. */
function shownPart(show: Show): ShownPart {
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
    label: null,
    lastId: 0,
    ended: false,
    stopped: null,
    ending: null,
    sources,
  }
}

/** What a `change` event draws; what it says for the voice alone is left out. */
const changeMade = ({ change, outcome, undo }: Omit<ChangePart, 'type'>) => ({ change, outcome, undo })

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
      const { text } = event.data
      const last = turn.parts.at(-1)
      const parts: Part[] =
        last?.type === 'text'
          ? [...turn.parts.slice(0, -1), { type: 'text', text: last.text + text }]
          : [...turn.parts, { type: 'text', text }]
      return { ...next, parts, label: null }
    }
    case 'naming':
    case 'tool_call':
      return { ...next, label: event.data.label }
    case 'decision':
      return {
        ...next,
        parts: [...turn.parts, { type: 'decision', decision: event.data, outcome: 'waiting', undo: null }],
        label: null,
      }
    case 'change':
      return { ...next, parts: [...turn.parts, { type: 'change', ...changeMade(event.data) }], label: null }
    case 'undone':
      return { ...next, parts: withUndo(turn.parts, event.data.request_id, event.data.undo) }
    case 'outcome': {
      // The change it named is over: its sentence goes with it.
      const { request_id, outcome, undo = null } = event.data
      const parts = turn.parts.map((part) =>
        part.type === 'decision' && part.decision.request_id === request_id
          ? { ...part, outcome, undo }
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
      return { ...next, label: null, ended: true, stopped: event.data.stopped }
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
