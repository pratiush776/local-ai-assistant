import { APP_CLOSE_ID } from './apps'
import type { Part, ReminderRow, View } from './types'

/** The id of a Reminders row's tick. */
export const reminderTickId = (n: number) => `reminder-tick-${n}`

/**
 * Where the focus goes after the tick of row `n`, once the list is listed again (`after`):
 * a ticked row leaves its tab, so to the tick of the row that took its number, else of the
 * last row, else to the close button when the list is empty or the app is gone.
 */
export function focusAfterTick(after: View | null, n: number): string {
  if (after?.app !== 'reminders' || after.rows.length === 0) return APP_CLOSE_ID
  const row = after.rows.find((r) => r.n === n) ?? after.rows[after.rows.length - 1]
  return reminderTickId(row.n)
}

/** A row with the name it keeps while its number changes: its text and when it is due. */
export interface KeyedRow {
  key: string
  row: ReminderRow
}

/**
 * The rows of a list, each named by its text and when it is due, which stay the same when
 * the list is listed again and the numbers change; two rows alike are told apart by their
 * order.
 */
export function keyedRows(rows: ReminderRow[]): KeyedRow[] {
  const seen = new Map<string, number>()
  return rows.map((row) => {
    const name = `${row.text}\n${row.when}`
    const count = seen.get(name) ?? 0
    seen.set(name, count + 1)
    return { key: count === 0 ? name : `${name}\n${count}`, row }
  })
}

/** The row of `rows` that is `row` (the same reminder, ticked the same way), or none. */
export function sameRow(rows: ReminderRow[], row: ReminderRow): ReminderRow | undefined {
  return rows.find((r) => r.text === row.text && r.when === row.when && r.done === row.done)
}

/**
 * Whether the newest question of a turn's parts changes whether a reminder is done, and
 * the yes was given (its change is being made, or made): its card carries a "Status" row
 * (the reminder tool's own words, tools/reminders.py). The row it was about then leaves
 * the list ticked, as a tick of the person's own does.
 */
export function changesDone(parts: Part[]): boolean {
  const last = parts.findLast((part) => part.type === 'decision')
  return (
    last?.type === 'decision' &&
    last.decision.kind === 'reminder' &&
    (last.outcome === 'doing' || last.outcome === 'done') &&
    last.decision.rows.some((row) => row.label === 'Status')
  )
}
