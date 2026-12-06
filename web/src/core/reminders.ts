import { APP_CLOSE_ID } from './apps'
import type { View } from './types'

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
