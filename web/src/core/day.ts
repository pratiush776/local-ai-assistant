/** One local date on the Mac. Keep HH:MM values in that clock, including on a phone. */
export interface Fixed {
  label: string
  start: string
  end: string
}

export interface Intent {
  goal: string
  outcome: string
  first_step: string
  start: string
  end: string
  minutes: number
  minimum: number | null
  break_minutes: number
  buffer_minutes: number
  fixed: Fixed[]
}

export interface Block extends Fixed {
  kind: 'work' | 'break' | 'fixed' | 'buffer' | 'open'
}

export interface Proposal {
  intent: Intent
  blocks: Block[]
  due: string[]
  remaining: number
  reason: string
  backup: string
  source_key: string
}

export interface Review {
  status: 'done' | 'partial' | 'missed' | 'skip'
  next_step: string | null
}

export interface MorningItem {
  item_id?: string | null
  idea_id?: string | null
  kind: 'event' | 'reminder' | 'upcoming'
  title: string
  start: string
  end: string | null
  location: string | null
  note?: string | null
  leave_at: string | null
  update: { subject: string; received: string; body: string; location: string } | null
}

export interface Activity {
  expires_at?: string | null
  id: string
  title: string
  summary: string
  reason: string
  minutes: number
  steps: string[]
  scheduled_at: string | null
  slots: string[]
  completed: boolean
  can_start: boolean
}

export interface Exercise {
  title: string
  minutes: number
  total: number
  index: number
  prompt: string | null
  answer: string | null
  source: string | null
  feedback: string | null
}

export interface FindingSource {
  url?: string | null
  published?: string | null
  title: string
  text: string
}
export interface Finding {
  pickup?: { revision: number; detail: string }
  schedule_change?: { title: string; previous_start: string; start: string; end: string; received: string | null } | null
  record?: 'answer' | 'question' | null
  correction?: { text: string; at: string } | null
  linked_idea?: string | null
  practice?: { start: string; check: string; adjust: string } | null
  web?: { insight: string; next_step: string; limit: string; checked_on: string } | null
  personal?: { rationale?: string; timing?: string; title: string; material: string; steps: string[]; minutes: number } | null
  logistics?: {
    state: 'fallback' | 'question' | 'warning'
    last_start?: string | null
    reason: string
    next_step: string | null
    question: string | null
    subject: string
    event_title: string
    primary: string
    providers: string[]
  } | null
  initiative?: { surface: 'brief' | 'context'; reason: string; question: string | null } | null
  comparison?: {
    question: string
    motivation?: FindingSource | null
    as_of: string
    condition: string
    state: 'gap' | 'limited' | 'mixed' | 'tied'
    rows: { option: string; condition: string; score: number; total: number; comparable: boolean }[]
    explanation: string
    steps: string[]
  } | null
  research?: {
    decision: 'confirmed' | 'uncertain' | 'blocked'
    why: string
    check: string
    next_step: string | null
    checked_on: string
  } | null
  carried?: boolean
  id: string
  version: string
  summary: string
  sources: FindingSource[]
  expires_at: string
  kind: 'study' | 'discovery' | 'update' | 'comparison' | 'logistics' | 'personal' | 'investigation' | 'reminder' | 'pickup'
  idea_id: string | null
}

/** The demo clock and progress have their own revision, independent of the planner. */
export interface Morning {
  live?: boolean
  view_id?: string
  practical?: boolean
  continuity?: boolean
  suggested_id?: string | null
  brief_quiet?: boolean
  suggestions_paused?: boolean
  findings?: Finding[] | null
  preparation_state?: 'off' | 'idle' | 'ready' | 'partial' | 'failed' | null
  night_status?: 'ready' | 'partial' | 'missed' | null
  next_date?: string | null
  ideas: Activity[]
  next_time: string | null
  nudge: string | null
  revision: number
  name: string
  at: string
  items: MorningItem[]
  mail_available: boolean
  minutes_free: number | null
  phase: 'brief' | 'offer' | 'active' | 'paused' | 'later' | 'quiet' | 'done' | 'unavailable'
  can_start: boolean
  exercise: Exercise | null
}

export type MorningAction =
  | { action: 'project'; key: string; done: boolean; next_step?: string }
  | { action: 'keep_update'; finding_id: string; version: string; update_text: string; keep_token: string }
  | { action: 'undo_update'; finding_id: string; version: string }
  | { action: 'ready_at'; finding_id: string; version: string; time: string }
  | { action: 'handled'; finding_id: string; version: string }
  | { action: 'answer_gap'; finding_id: string; version: string; score: string }
  | { action: 'skip_gap'; finding_id: string; version: string }
  | { action: 'dismiss_finding'; finding_id: string; version: string }
  | 'next_day'
  | { action: 'place'; idea_id: string; time: string; minutes?: number }
  | { action: 'edit_item'; item_id: string; time: string; minutes?: number; title?: string }
  | { action: 'remove' | 'complete'; idea_id: string }
  | 'advance' | 'start' | 'reveal' | 'next' | 'pause' | 'resume' | 'later' | 'quiet' | 'reset'

export interface Day {
  morning?: Morning | null
  date: string
  today: string
  now: string
  revision: number
  accepted: Proposal | null
  proposal: Proposal | null
  accepted_stale: boolean
  proposal_stale: boolean
  review: Review | null
  seed: Intent | null
}

export type DayAction =
  | { action: 'prepare'; intent: Intent; from_seed?: boolean }
  | { action: 'review'; review: Review }
  | { action: 'recover' | 'accept' | 'dismiss' | 'clear' }

export type DayChange = Pick<Day, 'date' | 'revision'> & { action_id: string } & DayAction

/** A retry after a lost response must carry the same key. Edits are new requests. */
export function dayChange(day: Day, action: DayAction, retry: DayChange | null): DayChange {
  const change = { date: day.date, revision: day.revision, ...action }
  if (retry && JSON.stringify({ ...change, action_id: retry.action_id }) === JSON.stringify(retry)) {
    return retry
  }
  return { ...change, action_id: crypto.randomUUID() }
}

export function blankIntent(day: Day): Intent {
  const start = day.date === day.today && day.now > '09:00' ? day.now : '09:00'
  return {
    goal: '', outcome: '', first_step: '',
    start, end: start <= '16:00' ? '17:00' : start <= '21:00' ? '22:00' : '23:59',
    minutes: 45, minimum: null, break_minutes: 10, buffer_minutes: 0, fixed: [],
  }
}

export function dateName(date: string, style: 'long' | 'short' = 'long'): string {
  return new Intl.DateTimeFormat(undefined, {
    timeZone: 'UTC', weekday: style, month: style, day: 'numeric',
  }).format(new Date(date + 'T00:00:00Z'))
}

const time = new Intl.DateTimeFormat(undefined, { timeZone: 'UTC', hour: 'numeric', minute: '2-digit' })

export function clock(hhmm: string): string {
  return time.format(new Date(`2000-01-01T${hhmm}:00Z`))
}

/** The planner returns its own explanation and backup in HH:MM. Keep the same
 * display clock as the schedule. This never receives the person's own labels. */
export function localTimes(text: string): string {
  return text.replace(/\b(?:[01]\d|2[0-3]):[0-5]\d\b/g, clock)
}

export function span(block: Fixed): string {
  return `${clock(block.start)} – ${clock(block.end)}`
}

export const reviewLabel = {
  done: 'Done',
  partial: 'Partly done',
  missed: 'Missed it',
  skip: 'Skip',
}

/** Recovery reuses the whole task and the existing end time. */
export function canRecover(day: Day): boolean {
  return day.date === day.today && !!day.accepted && day.now < day.accepted.intent.end && !day.proposal &&
    day.review?.status !== 'done' && day.review?.status !== 'partial'
}
