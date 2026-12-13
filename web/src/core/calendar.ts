/*
 * A calendar event edited or deleted by hand in its row (web/API.md): its title, its day,
 * and its start and end times. Drawn by components/CalendarApp.tsx (RowEdit, RowConfirm).
 */

import { APP_CLOSE_ID, REFUSED_LINE } from './apps'
import type { ChangeOutcome } from './hand'
import type { CalendarRow } from './types'

/** The id of a Calendar row's Edit and of its Delete, by its position. */
export const eventEditId = (pos: number) => `event-edit-${pos}`
export const eventDeleteId = (pos: number) => `event-delete-${pos}`

/** What an event edited holds: the four fields of its form, as the inputs hold them. */
export interface EventFields {
  title: string
  /** The day it starts, `YYYY-MM-DD`. */
  date: string
  /** The times of day it starts and ends, `HH:MM`. */
  start: string
  end: string
}

/** The fields of an event, in the form's order, with their labels and their inputs' types. */
export const EVENT_FIELDS: readonly { name: keyof EventFields; label: string; type: 'text' | 'date' | 'time' }[] = [
  { name: 'title', label: 'Title', type: 'text' },
  { name: 'date', label: 'Date', type: 'date' },
  { name: 'start', label: 'Start time', type: 'time' },
  { name: 'end', label: 'End time', type: 'time' },
]

/** The fields of the event of `row` as it is stored. */
export const eventFields = (row: CalendarRow): EventFields => ({
  title: row.title,
  date: row.date,
  start: row.start,
  end: row.end,
})

/** The id of a field of the one row's form open. */
export const eventFieldId = (name: keyof EventFields) => `event-${name}`

/**
 * The confirm that takes the row's place (or the form's buttons') before an event is
 * deleted: an invitation names who sent it.
 */
export function deleteEventQuestion(row: CalendarRow): string {
  return row.invited_by ? `Delete this invitation from ${row.invited_by}?` : 'Delete this event?'
}

/**
 * Why an edit or a delete of an event was not made, as the line under the row's form, by
 * the refusal's word (web/API.md; `null` when the backend was not reached), with the field
 * it is about: an empty title, a day or a time that can not be read, an end not after the
 * start, the event's own fields again (the form closes, saying nothing), the event changed
 * meanwhile or gone (the form closes, and the island says so: the list is read again), the
 * three refusals of any hand change, and anything else.
 */
export function refusedEvent(action: 'edit' | 'delete', word: string | null): ChangeOutcome {
  const line = (said: string, field?: keyof EventFields): ChangeOutcome => ({ done: false, line: said, close: false, field })
  switch (word) {
    case 'title':
      return line('An event needs a title.', 'title')
    case 'date':
      return line("That isn't a date.", 'date')
    case 'start':
      return line("That isn't a time.", 'start')
    case 'end':
      return line('The end needs to be a time after the start.', 'end')
    case 'unchanged':
      return { done: false, line: null, close: true }
    case 'changed':
      return { done: false, line: 'This event just changed. Look at it again.', close: true }
    case 'not_found':
      return { done: false, line: 'This event is no longer there.', close: true }
    case 'waiting':
    case 'busy':
    case 'away':
      return line(REFUSED_LINE[word])
    default:
      return line(action === 'edit' ? "Couldn't save that just now." : "Couldn't delete that just now.")
  }
}

/**
 * Where the focus goes after the event of `row` was edited, deleted, or its form or confirm
 * closed by the backend's answer, once the list is read again (`after`, `null` when it is
 * not there): to the Edit of the row where it is now, else (it left the tab, or is gone) to
 * the Edit of the row that took its place, else of the last row, else to the close button.
 */
export function focusAfterEventEdit(after: CalendarRow[] | null, row: CalendarRow): string {
  if (!after || after.length === 0) return APP_CLOSE_ID
  const now = after.find((each) => each.ref.kind === row.ref.kind && each.ref.id === row.ref.id)
  const next = now ?? after.find((each) => each.pos === row.pos) ?? after[after.length - 1]
  return eventEditId(next.pos)
}
