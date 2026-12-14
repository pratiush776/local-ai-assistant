import type { ListQuery } from './api'
import type { Look } from './looks'
import type { CalendarRow, ReminderRow, WaitingQuestion } from './types'

/**
 * The person's day on the new-chat screen, made by code from their own items: today's
 * events (Calendar's Today tab), the reminders due today or overdue (Reminders' Today tab)
 * and the questions waiting for their yes across the chats (`GET /v0/waiting`).
 */

/** The list each app's part of the day is read from: its Today tab. */
export const TODAY: ListQuery = { tab: 'today' }

/** The most rows a part of the day shows: the rest are "and N more". */
export const MOST_DAY_ROWS = 5

/** One part of the day: the rows it shows, and how many more it holds (`more`; `atLeast`, when the list goes on past what was read). */
export interface DayPart<R> {
  rows: R[]
  more: number
  atLeast: boolean
}

/** The day's parts; a part with no rows is not shown. */
export interface Day {
  events: DayPart<CalendarRow>
  reminders: DayPart<ReminderRow>
  waiting: DayPart<WaitingQuestion>
}

/**
 * A part of the day from the rows read (`null`: not read, or the read failed: the part is
 * empty, and so not shown), at most `MOST_DAY_ROWS`; `goesOn` when the list has a next batch.
 */
export function dayPart<R>(rows: readonly R[] | null, goesOn = false): DayPart<R> {
  const all = rows ?? []
  return {
    rows: all.slice(0, MOST_DAY_ROWS),
    more: Math.max(0, all.length - MOST_DAY_ROWS),
    atLeast: rows !== null && goesOn,
  }
}

/** Whether the day has anything to show: a part with at least one row. */
export const hasDay = (day: Day): boolean =>
  day.events.rows.length > 0 || day.reminders.rows.length > 0 || day.waiting.rows.length > 0

/** The line under the greeting while the day shows: "Thursday, December 10. Here's your day." */
export function dayLine(now: Date, locale?: string): string {
  const date = new Intl.DateTimeFormat(locale, { weekday: 'long', month: 'long', day: 'numeric' }).format(now)
  return `${date}. Here's your day.`
}

/** "and 3 more", or "and 20+ more" when the list goes on past what was read. */
export const moreLine = ({ more, atLeast }: DayPart<unknown>): string => `and ${more}${atLeast ? '+' : ''} more`

/** The day `date` (`YYYY-MM-DD`, as stored) at midnight in the device's time zone; `null` for one that is not a day. */
function localDay(date: string): Date | null {
  const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date)
  if (!parts) return null
  const [year, month, day] = parts.slice(1).map(Number)
  const at = new Date(year, month - 1, day)
  return at.getFullYear() === year && at.getMonth() === month - 1 && at.getDate() === day ? at : null
}

/**
 * The day a reminder due is for, beside its text: "today", "yesterday", or its day ("Dec
 * 9") for one before; `null` for a day that can not be read.
 */
export function dueDay(date: string, now: Date, locale?: string): string | null {
  const day = localDay(date)
  if (day === null) return null
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  // Rounding absorbs the 23- and 25-hour days around a daylight-saving change.
  const before = Math.round((today.getTime() - day.getTime()) / 86_400_000)
  if (before === 0) return 'today'
  if (before === 1) return 'yesterday'
  return new Intl.DateTimeFormat(locale, { month: 'short', day: 'numeric' }).format(day)
}

/**
 * What a row of Today or Reminders due (or its "and N more") opens in the screen's own
 * island: the app at its Today tab, the list the row is on, nothing open (neither app has
 * an item that opens).
 */
export const dayLook = (app: 'calendar' | 'reminders'): Look => ({ app, list: { tab: 'today' }, open: null })

/** Where a waiting question's row goes: its chat, where its card and its Yes and No are. */
export const waitingPath = (question: WaitingQuestion): string => `/c/${encodeURIComponent(question.thread_id)}`
