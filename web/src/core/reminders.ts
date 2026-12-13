import { APP_CLOSE_ID, REFUSED_LINE } from './apps'
import type { ChangeOutcome } from './hand'
import type { Part, ReminderRow, Ref } from './types'

/** The id of a Reminders row's tick, of its Edit and of its Delete, by its position. */
export const reminderTickId = (pos: number) => `reminder-tick-${pos}`
export const reminderEditId = (pos: number) => `reminder-edit-${pos}`
export const reminderDeleteId = (pos: number) => `reminder-delete-${pos}`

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

/*
 * A reminder edited or deleted by hand in its row (web/API.md): its text, its notes, its day
 * and its time of day. Drawn by components/ReminderEdit.tsx.
 */

/** What a reminder edited holds: the four fields of its form, as the inputs hold them. */
export interface ReminderFields {
  text: string
  /** Its notes, or `''` for none. */
  note: string
  /** The day, `YYYY-MM-DD`. */
  date: string
  /** The time of day, `HH:MM`, or `''` for none. */
  time: string
}

/** The fields of a reminder, in the form's order, with their labels and their inputs' types. */
export const REMINDER_FIELDS: readonly {
  name: keyof ReminderFields
  label: string
  type: 'text' | 'textarea' | 'date' | 'time'
}[] = [
  { name: 'text', label: 'Reminder', type: 'text' },
  { name: 'note', label: 'Notes', type: 'textarea' },
  { name: 'date', label: 'Date', type: 'date' },
  { name: 'time', label: 'Time', type: 'time' },
]

/** The fields of the reminder of `row` as it is stored. */
export const reminderFields = (row: ReminderRow): ReminderFields => ({
  text: row.text,
  note: row.note ?? '',
  date: row.date,
  time: row.time ?? '',
})

/** The id of a field of the one row's form open. */
export const reminderFieldId = (name: keyof ReminderFields) => `reminder-${name}`

/** The confirm that takes the buttons' place (or the row's) before a reminder is deleted. */
export const DELETE_REMINDER_QUESTION = 'Delete this reminder?'

/**
 * Why an edit or a delete of a reminder was not made, as the line under the row's form, by
 * the refusal's word (web/API.md; `null` when the backend was not reached), with the field
 * it is about: an empty text, a day or a time that can not be read, the reminder's own
 * fields again (the form closes, saying nothing), the reminder changed meanwhile or gone
 * (the form closes, and the island says so: the list is read again), the three refusals
 * of any hand change, and anything else.
 */
export function refusedReminder(action: 'edit' | 'delete', word: string | null): ChangeOutcome {
  const line = (said: string, field?: keyof ReminderFields): ChangeOutcome => ({ done: false, line: said, close: false, field })
  switch (word) {
    case 'text':
      return line('A reminder needs some text.', 'text')
    case 'date':
      return line("That isn't a date.", 'date')
    case 'time':
      return line("That isn't a time.", 'time')
    case 'unchanged':
      return { done: false, line: null, close: true }
    case 'changed':
      return { done: false, line: 'This reminder just changed. Look at it again.', close: true }
    case 'not_found':
      return { done: false, line: 'This reminder is no longer there.', close: true }
    case 'waiting':
    case 'busy':
    case 'away':
      return line(REFUSED_LINE[word])
    default:
      return line(action === 'edit' ? "Couldn't save that just now." : "Couldn't delete that just now.")
  }
}

/**
 * Where the focus goes after a reminder of `row` was edited, deleted, or its form closed by
 * the backend's answer, once the list is read again (`after`, `null` when it is not there):
 * to the Edit of the row where it is now, else (it left the tab, or is gone) as after a tick.
 */
export function focusAfterEdit(after: ReminderRow[] | null, row: ReminderRow): string {
  const now = after?.find((each) => each.ref.kind === row.ref.kind && each.ref.id === row.ref.id)
  return now ? reminderEditId(now.pos) : focusAfterTick(after, row.pos)
}
