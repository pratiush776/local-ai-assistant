// The backend contract, written by hand from web/API.md (v0, step 1).

export type ModelState = 'waking' | 'ready' | 'unreachable'

export interface Status {
  model: ModelState
  version: string
}

export interface ThreadSummary {
  thread_id: string
  title: string
  /** ISO 8601, UTC. */
  last_message_at: string
  running: boolean
}

/** How a turn ended; `null` on a turn means it answered normally. */
export type StopCode =
  | 'cancelled'
  | 'cut_off'
  | 'time'
  | 'repeat'
  | 'empty'
  | 'model_error'
  | 'context_overflow'
  | 'max_steps'
  | 'working_room'
  | 'needs_decision'
  | 'busy'

export interface Turn {
  turn_id: string
  user: string
  /** Markdown, without any closing sentence about how the turn ended. */
  answer: string
  stopped: StopCode | null
}

export interface Thread {
  thread_id: string
  title: string
  turns: Turn[]
  running: boolean
}

export type TurnEvent =
  | { id: number; event: 'turn'; data: { thread_id: string; client_id: string } }
  | { id: number; event: 'delta'; data: { text: string } }
  | { id: number; event: 'tool_call'; data: { name: string; label: string } }
  | { id: number; event: 'tool_result'; data: { name: string; ok: boolean } }
  | { id: number; event: 'done'; data: { stopped: StopCode | null } }

export type TurnEventKind = TurnEvent['event']
