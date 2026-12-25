import type { ThreadSummary } from './types'

/** The greeting for the local hour of the displayed day. */
export function greeting(now: Date, name?: string): string {
  const hour = now.getHours()
  const part = hour >= 5 && hour < 12 ? 'morning' : hour >= 12 && hour < 18 ? 'afternoon' : 'evening'
  return `Good ${part}${name ? ', ' + name : ''}.`
}

const PERIOD_LABELS = {
  today: 'Today',
  yesterday: 'Yesterday',
  'this-week': 'This week',
  'last-week': 'Last week',
  earlier: 'Earlier',
} as const

export type ChatPeriod = keyof typeof PERIOD_LABELS
export type GroupLabel = (typeof PERIOD_LABELS)[ChatPeriod]

export interface ChatGroup {
  period: ChatPeriod
  label: GroupLabel
  threads: ThreadSummary[]
}

const DAY_MS = 86_400_000

function startOfDay(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()
}

/** Calendar days from `then` to `now` in the device's time zone (0 = the same day). */
function daysBefore(now: Date, then: Date): number {
  // Rounding absorbs the 23- and 25-hour days around a daylight-saving change.
  return Math.round((startOfDay(now) - startOfDay(then)) / DAY_MS)
}

/**
 * The sidebar uses the last message's local date. Weeks begin on Monday,
 * with yesterday always shown separately. Today is also home, even before the first chat.
 */
export function groupThreads(threads: ThreadSummary[], now: Date): ChatGroup[] {
  const groups: Record<ChatPeriod, ThreadSummary[]> = {
    today: [], yesterday: [], 'this-week': [], 'last-week': [], earlier: [],
  }
  const daysSinceMonday = (now.getDay() + 6) % 7
  for (const thread of threads) {
    const days = daysBefore(now, new Date(thread.last_message_at))
    if (days <= 0) groups.today.push(thread)
    else if (days === 1) groups.yesterday.push(thread)
    else if (days <= daysSinceMonday) groups['this-week'].push(thread)
    else if (days <= daysSinceMonday + 7) groups['last-week'].push(thread)
    else groups.earlier.push(thread)
  }
  return (Object.keys(PERIOD_LABELS) as ChatPeriod[])
    .filter((period) => period === 'today' || groups[period].length > 0)
    .map((period) => ({ period, label: PERIOD_LABELS[period], threads: groups[period] }))
}

/**
 * The Clock's face, split for drawing: the time ("9:30"), its half of the day ("AM";
 * `null` on a 24-hour clock), and the date ("Friday, December 5").
 */
export interface ClockFace {
  time: string
  period: string | null
  date: string
}

/**
 * The Clock's face at `at` (ms) by the page's own clock, in the device's language and time
 * zone, as the page writes a time for the person (`formatStarted`). `locale` and
 * `timeZone` are the device's when left out.
 */
export function clockFace(at: number, locale?: string, timeZone?: string): ClockFace {
  const parts = new Intl.DateTimeFormat(locale, { hour: 'numeric', minute: '2-digit', timeZone }).formatToParts(at)
  return {
    time: parts
      .filter((part) => part.type !== 'dayPeriod')
      .map((part) => part.value)
      .join('')
      .trim(),
    period: parts.find((part) => part.type === 'dayPeriod')?.value ?? null,
    date: new Intl.DateTimeFormat(locale, { weekday: 'long', month: 'long', day: 'numeric', timeZone }).format(at),
  }
}

/**
 * Whether when a row of Calendar is carries its day ("Monday, December 7, 2:00–3:30 PM"),
 * as the backend writes it in a list of several days, and not only its times
 * ("10:00–11:00 AM", "14:00–15:00") or that a reminder has none ("Any time"): words in it
 * besides those.
 */
export function carriesDay(when: string): boolean {
  return /\p{L}/u.test(when.replace(/\b[AP]M\b|^Any time$/gi, ''))
}

/** The backend names a chat after the start of its first message (web/API.md). */
const TITLE_CHARS = 60

/**
 * A chat's name in the list and the title bar. `pending` is the message being answered:
 * it names a chat the backend has not named yet, by the backend's own rule, so the name
 * is there from the first moment and does not change when the backend's arrives.
 */
export function chatTitle(title: string, pending?: string): string {
  return title || (pending ?? '').slice(0, TITLE_CHARS).trim() || 'Untitled chat'
}
