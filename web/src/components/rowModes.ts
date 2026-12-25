import { useState } from 'react'
import { flushSync } from 'react-dom'
import type { ChangeOutcome } from '../core/hand'
import { rowControlId } from '../core/rowFocus'
import type { CalendarRow } from '../core/types'
import { handFocusBack } from '../theme/panel'

/** What a row has open in its place: its form, or the confirm before a delete. */
export type RowMode = 'edit' | 'delete'

/** Sends an edit or a delete of a row, answered with how it was taken. */
type Send = () => Promise<ChangeOutcome>

/**
 * The one row of a Reminders or a Calendar list (by its key), whichever kind it is, whose
 * form or delete confirm is open (`open`), and its two ends. `change` sends an edit or a
 * delete of the row's item (`send`); made, or closed by its answer, the form goes at once,
 * so the focus the island hands on finds the row drawn again. `cancel` closes it, the focus
 * back on the control that opened it, unless a press elsewhere took the focus.
 */
export function useRowModes() {
  const [open, setOpen] = useState<{ key: string; mode: RowMode } | null>(null)
  const close = (key: string) => setOpen((now) => (now?.key === key ? null : now))

  async function change(key: string, send: Send) {
    const outcome = await send()
    if (outcome.done || outcome.close) flushSync(() => close(key))
    return outcome
  }

  function cancel(row: CalendarRow, mode: RowMode) {
    close(row.ref.id)
    handFocusBack(rowControlId(row, mode))
  }

  return { open, setOpen, change, cancel }
}
