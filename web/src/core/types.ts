// The backend contract, written by hand from web/API.md (v0, step 2, let it act).

export type ModelState = 'waking' | 'ready' | 'unreachable'

export interface Status {
  model: ModelState
  version: string
}

/**
 * Whether what was said in a chat is in the assistant's memory: `none` nothing has been
 * said, `pending` not saved, `saving` being saved now, `saved` saved and nothing said since.
 */
export type Memory = 'none' | 'pending' | 'saving' | 'saved'

export interface ThreadSummary {
  thread_id: string
  title: string
  /** ISO 8601, UTC. */
  last_message_at: string
  running: boolean
  /** The backend is writing the chat's name: the list is read again until it is done. */
  naming: boolean
  memory: Memory
  /** Being saved to memory, then deleted. */
  deleting: boolean
}

export interface Stats {
  /** What the model read and wrote in the chat's latest answer; `null` before the first. */
  context_tokens: number | null
  window_tokens: number
  /** How many messages the user has sent. */
  turns: number
  /** How many times older turns were folded into a summary. */
  summaries: number
}

/** Why the backend refused a delete (409). */
export type DeleteRefusal = 'not_saved' | 'saving' | 'busy'

export type DeleteResult =
  | { kind: 'deleted' }
  /** The 202: the chat is being saved to memory and is deleted after. */
  | { kind: 'saving' }
  | { kind: 'refused'; reason: DeleteRefusal }
  /** The 404: there is no such chat, which the screen treats as deleted. */
  | { kind: 'missing' }

/**
 * How the backend took a save to memory: `saving` the 202 (saved in the background),
 * `nothing` the 204 (saved already, or nothing said), `busy` the 409 (a turn runs in the
 * chat or it is being deleted), `missing` the 404.
 */
export type SaveResult = 'saving' | 'nothing' | 'busy' | 'missing'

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

/** What a question is about; it picks the card's icon. `other` is a tool of an outside service. */
export type DecisionKind = 'reminder' | 'event' | 'person' | 'draft' | 'email' | 'file' | 'other'

/** One value the change saves, in plain words. */
export interface DecisionRow {
  label: string
  value: string
  /** What the value was before, trimmed to the words that differ; `null` when new or unchanged. */
  was: string | null
}

/**
 * A question asked before a change (web/API.md, "Asking before a change"). Every word on it
 * is written by the tool, never by the model; the screen writes none of its own.
 */
export interface Decision {
  request_id: string
  kind: DecisionKind
  /** The question. */
  title: string
  /** The words of the yes button. */
  action: string
  rows: DecisionRow[]
  /** One plain sentence about the consequence. */
  note: string | null
  /** Set when text written by someone else was read before this was asked. */
  warning: string | null
  /** The receipt's words, by how it ended. */
  done: string
  not_done: string
  failed: string
  /** The `request_id` of the question this one corrects. */
  replaces: string | null
}

/** What became of a question (web/API.md, the Outcome table). */
export type Outcome =
  | 'waiting'
  | 'doing'
  | 'done'
  | 'failed'
  | 'uncertain'
  | 'declined'
  | 'left'
  | 'replaced'

export interface TextPart {
  type: 'text'
  /** Markdown, without any closing sentence about how the turn ended; never empty. */
  text: string
}

export interface DecisionPart {
  type: 'decision'
  decision: Decision
  outcome: Outcome
}

/** Something the assistant showed for a message; a turn's parts are in the order shown. */
export type Part = TextPart | DecisionPart

export interface Turn {
  turn_id: string
  user: string
  parts: Part[]
  stopped: StopCode | null
}

/** One email of a Mail list, by its number on the list. */
export interface MailRow {
  n: number
  sender: string
  subject: string
  /** Written for a person ("9:27 AM", "Yesterday"). */
  when: string
  unread: boolean
  starred: boolean
}

/** One message of an open email. Its text is someone else's: shown as plain text only. */
export interface MailMessage {
  who: string
  when: string
  text: string
}

export interface OpenEmail {
  /** Its number on the list. */
  n: number
  subject: string
  messages: MailMessage[]
}

/** One tab along the top of the Mail list ("All", "Unread", "Starred"). */
export interface MailTab {
  id: string
  label: string
}

/**
 * What the Mail list is: the tab it is (`null` when it is no tab, as a search is), and
 * the user's own search words (`null` unless the list is their search).
 */
export interface MailFilter {
  tab: string | null
  search: string | null
}

/**
 * What a chat's Mail island shows: the list the backend keeps for the chat, what is open,
 * and the row a waiting question is about. `version` names this state for a click.
 */
export interface View {
  app: 'mail'
  version: number
  /** Plain words for what the list is ("Latest", "From Amazon"). */
  title: string
  /** ISO 8601, UTC: when the list was read. */
  as_of: string
  filter: MailFilter
  /** The tabs to draw, in order. */
  tabs: MailTab[]
  rows: MailRow[]
  open: OpenEmail | null
  /** The row number a waiting question is about. */
  asking: number | null
}

/**
 * A click in the Mail island: open a row, go back to the list, switch tab, search, or
 * close Mail. `start` opens Mail in a chat that has no view yet.
 */
export type ViewAction =
  | { action: 'open'; row: number }
  | { action: 'back' }
  | { action: 'tab'; tab: string }
  | { action: 'search'; query: string }
  | { action: 'close' }
  | { action: 'start' }

/**
 * How the backend took a click: the view it now shows (`null` once Mail is closed), or a
 * refusal: `stale` the click named an older view, or a chat that has a view already for
 * `start` (the chat is read again), `busy` a turn runs or a question waits. `failed` is
 * anything else (Mail not reached, a list or an email that could not be made), the
 * backend not reached included.
 */
export type ViewResult =
  | { kind: 'view'; view: View | null }
  | { kind: 'stale' }
  | { kind: 'busy' }
  | { kind: 'failed' }

export interface Thread {
  thread_id: string
  title: string
  turns: Turn[]
  running: boolean
  naming: boolean
  memory: Memory
  deleting: boolean
  /** ISO 8601, UTC. */
  created_at: string
  stats: Stats
  /** The chat's Mail view; `null` when Mail is not open in the chat. */
  view: View | null
}

export type TurnEvent =
  | { id: number; event: 'turn'; data: { thread_id: string; client_id: string } }
  | { id: number; event: 'delta'; data: { text: string } }
  | { id: number; event: 'tool_call'; data: { name: string; label: string } }
  | { id: number; event: 'tool_result'; data: { name: string; ok: boolean } }
  | { id: number; event: 'decision'; data: Decision }
  | {
      id: number
      event: 'outcome'
      data: { request_id: string; outcome: 'done' | 'failed' | 'declined' }
    }
  /** The chat's Mail view changed; `null`: the assistant closed Mail. */
  | { id: number; event: 'view'; data: { view: View | null } }
  | { id: number; event: 'done'; data: { stopped: StopCode | null } }

export type TurnEventKind = TurnEvent['event']
