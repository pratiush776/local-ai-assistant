import { APP_CLOSE_ID } from './apps'
import { eventDeleteId, eventEditId } from './calendar'
import { reminderDeleteId, reminderEditId, reminderTickId } from './reminders'
import type { CalendarRow, ReminderRow } from './types'

/*
 * The controls of a row of Reminders or of Calendar, whose lists hold events and reminders
 * side by side, and which of them takes the focus after a change by hand.
 */

/** Whether a row of Calendar is a reminder, by its ref's kind. */
export const isReminder = (row: CalendarRow): row is ReminderRow => row.ref.kind === 'reminder'

/** The id of the row's Edit, or of its Delete. */
export function rowControlId(row: CalendarRow, control: 'edit' | 'delete'): string {
  if (isReminder(row)) return control === 'edit' ? reminderEditId(row.pos) : reminderDeleteId(row.pos)
  return control === 'edit' ? eventEditId(row.pos) : eventDeleteId(row.pos)
}

/**
 * Where the focus goes once the row at `pos` has left the list, as it is read again
 * (`after`, `null` when it is not there): to the row that took its place, whichever kind
 * that is (a reminder's tick, an event's Edit), else to the last row, else to the close
 * button. The rows of a list the assistant showed keep their positions: there the next one
 * down took its place.
 */
export function focusAfterTick(after: readonly CalendarRow[] | null, pos: number): string {
  if (!after || after.length === 0) return APP_CLOSE_ID
  const row = after.find((each) => each.pos >= pos) ?? after[after.length - 1]
  return isReminder(row) ? reminderTickId(row.pos) : eventEditId(row.pos)
}

/**
 * Where the focus goes after the item of `row` was edited, deleted, or its form or confirm
 * closed by the backend's answer, once the list is read again (`after`, `null` when it is
 * not there): to the Edit of the row where it is now, else (it left the tab, or is gone) as
 * after a tick.
 */
export function focusAfterEdit(after: readonly CalendarRow[] | null, row: CalendarRow): string {
  const now = after?.find((each) => each.ref.kind === row.ref.kind && each.ref.id === row.ref.id)
  return now ? rowControlId(now, 'edit') : focusAfterTick(after, row.pos)
}
