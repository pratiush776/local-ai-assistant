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

const MINUTE_MS = 60_000
const DAY_MINUTES = 24 * 60

/**
 * The Clock's face, split for drawing: the time ("9:30"), its half of the day ("AM";
 * `null` on a 24-hour clock or a time that could not be read), and the date ("Friday,
 * December 5"; `null` when none came).
 */
export interface ClockFace {
  time: string
  period: string | null
  date: string | null
}

/**
 * The Clock's face at `at` (ms): the time and date the backend wrote (`now`, "9:30 AM ·
 * Friday, December 5"), which the page received at `received` (ms), moved on by every
 * minute the page's own clock has turned since. Past midnight the date is the page's own
 * day, written the backend's way. A time it can not read is shown as written, unmoved.
 */
export function clockFace(now: string, received: number, at: number): ClockFace {
  const [written, ...rest] = now.split(' · ')
  const date = rest.length > 0 ? rest.join(' · ') : null
  const parts = /^(\d{1,2}):(\d{2})(?:\s*([AaPp][Mm]))?$/.exec(written.trim())
  if (!parts) return { time: written.trim(), period: null, date }
  const [, hours, minutes, half] = parts
  const twelve = half !== undefined
  const start =
    ((Number(hours) % (twelve ? 12 : 24)) + (half?.toUpperCase() === 'PM' ? 12 : 0)) * 60 +
    Number(minutes)
  const total = start + Math.floor(at / MINUTE_MS) - Math.floor(received / MINUTE_MS)
  const minute = ((total % DAY_MINUTES) + DAY_MINUTES) % DAY_MINUTES
  const hour = Math.floor(minute / 60)
  const shownHour = twelve ? String(hour % 12 || 12) : String(hour).padStart(hours.length, '0')
  const sameDay = Math.floor(total / DAY_MINUTES) === 0
  return {
    time: `${shownHour}:${String(minute % 60).padStart(2, '0')}`,
    period: twelve ? (hour < 12 ? 'AM' : 'PM') : null,
    date:
      sameDay || date === null
        ? date
        : new Date(at).toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' }),
  }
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
