import type { TurnEvent } from './types'

/** A turn as it is being drawn from its event stream. */
export interface LiveTurn {
  /** Your message. */
  user: string
  /** The answer so far: the deltas glued together. */
  text: string
  /** The sentence of the look-up in progress, until text arrives or another call replaces it. */
  label: string | null
  /** The id of the last event applied. Events at or below it are replays and are ignored. */
  lastId: number
  ended: boolean
  /** How it ended, once `ended`: `null` for a normal answer, else the code. */
  stopped: string | null
}

export function startTurn(user: string): LiveTurn {
  return { user, text: '', label: null, lastId: 0, ended: false, stopped: null }
}

export function applyEvent(turn: LiveTurn, event: TurnEvent): LiveTurn {
  if (turn.ended || event.id <= turn.lastId) return turn
  const next = { ...turn, lastId: event.id }
  switch (event.event) {
    case 'turn':
    case 'tool_result':
      return next
    case 'delta':
      return { ...next, text: turn.text + event.data.text, label: null }
    case 'tool_call':
      return { ...next, label: event.data.label }
    case 'done':
      return { ...next, label: null, ended: true, stopped: event.data.stopped }
  }
}

/** What the screen shows for a turn that has not ended. */
export type Moment =
  | { kind: 'waiting' }
  | { kind: 'working'; label: string }
  | { kind: 'answering' }
  | { kind: 'ended' }

export function momentOf(turn: LiveTurn): Moment {
  if (turn.ended) return { kind: 'ended' }
  if (turn.label !== null) return { kind: 'working', label: turn.label }
  if (turn.text !== '') return { kind: 'answering' }
  return { kind: 'waiting' }
}
