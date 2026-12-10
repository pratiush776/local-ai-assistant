import { APP_CLOSE_ID } from './apps'
import type { Part, ReminderRow, Ref } from './types'

/** The id of a Reminders row's tick, by its position. */
export const reminderTickId = (pos: number) => `reminder-tick-${pos}`

/**
 * Where the focus goes after the tick of the row at `pos`, once the list is read again
 * (`after`, `null` when it is not there): a ticked row leaves its tab, so to the tick of
 * the row that took its place, else of the last row, else to the close button.
 */
export function focusAfterTick(after: ReminderRow[] | null, pos: number): string {
  if (!after || after.length === 0) return APP_CLOSE_ID
  const row = after.find((r) => r.pos === pos) ?? after[after.length - 1]
  return reminderTickId(row.pos)
}

/**
 * The reminders the newest question of a turn's parts marks done or not done, once the
 * yes was given (its change is being made, or made): its card carries a "Status" row (the
 * reminder tool's own words, tools/reminders.py), and `refs` names them. Each then leaves
 * the list ticked, as a tick of the person's own does. None otherwise.
 */
export function doneChanging(parts: Part[]): Ref[] {
  const last = parts.findLast((part) => part.type === 'decision')
  const changing =
    last?.type === 'decision' &&
    last.decision.kind === 'reminder' &&
    (last.outcome === 'doing' || last.outcome === 'done') &&
    last.decision.rows.some((row) => row.label === 'Status')
  return changing ? last.decision.refs : []
}
