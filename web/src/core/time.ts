import type { ThreadSummary } from './types'

/** The greeting on the new-chat screen, by the device's hour. */
export function greeting(now: Date): string {
  const hour = now.getHours()
  if (hour >= 5 && hour <= 11) return 'Good morning.'
  if (hour >= 12 && hour <= 17) return 'Good afternoon.'
  return 'Good evening.'
}

export type GroupLabel = 'Today' | 'This week' | 'Earlier'

export interface ChatGroup {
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
 * Groups chats by `last_message_at` in the device's time zone: "Today", "This week" (the
 * six days before today), "Earlier". Order inside a group is kept; empty groups are left out.
 */
export function groupThreads(threads: ThreadSummary[], now: Date): ChatGroup[] {
  const groups: ChatGroup[] = [
    { label: 'Today', threads: [] },
    { label: 'This week', threads: [] },
    { label: 'Earlier', threads: [] },
  ]
  for (const thread of threads) {
    const days = daysBefore(now, new Date(thread.last_message_at))
    const group = days <= 0 ? groups[0] : days <= 6 ? groups[1] : groups[2]
    group.threads.push(thread)
  }
  return groups.filter((group) => group.threads.length > 0)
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
 * Whether an event's time carries its day ("Monday, December 7, 2:00–3:30 PM"), as the
 * backend writes it in a list of several days, and not only its times ("10:00–11:00 AM",
 * "14:00–15:00"): words in it besides AM and PM.
 */
export function carriesDay(when: string): boolean {
  return /\p{L}/u.test(when.replace(/\b[AP]M\b/gi, ''))
}

/** The backend names a chat after the start of its first message (web/API.md). */
const TITLE_CHARS = 60

/**
 * A chat's name in the list and the title bar. `pending` is the message being answered:
 * it names a chat the backend has not named yet, by the backend's own rule, so the name
 * is there from the first moment and does not change when the backend's arrives.
 */
export function chatTitle(title: string, pending?: string): string {
  return title || (pending ?? '').slice(0, TITLE_CHARS).trim() || 'New chat'
}
