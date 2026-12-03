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
