import { useState } from 'react'
import { flushSync } from 'react-dom'
import type { ChangeOutcome } from '../core/hand'
import { handFocusBack } from '../theme/panel'

/** What a row has open in its place: its form, or the confirm before a delete. */
export type RowMode = 'edit' | 'delete'

/**
 * The one row of a Reminders or a Calendar list (by its key) whose form or delete confirm
 * is open (`open`), and its two ends. `change` sends an edit or a delete of the row's item
 * (`onEdit`); made, or closed by its answer, the form goes at once, so the focus the island
 * hands on finds the row drawn again. `cancel` closes it, the focus back on the control
 * that opened it (`controlId`), unless a press elsewhere took the focus.
 */
export function useRowModes<R, F>(
  onEdit: (action: 'edit' | 'delete', row: R, fields?: F) => Promise<ChangeOutcome>,
  controlId: (mode: RowMode, pos: number) => string,
) {
  const [open, setOpen] = useState<{ key: string; mode: RowMode } | null>(null)
  const close = (key: string) => setOpen((now) => (now?.key === key ? null : now))

  async function change(key: string, row: R, action: 'edit' | 'delete', fields?: F) {
    const outcome = await onEdit(action, row, fields)
    if (outcome.done || outcome.close) flushSync(() => close(key))
    return outcome
  }

  function cancel(key: string, pos: number, mode: RowMode) {
    close(key)
    handFocusBack(controlId(mode, pos))
  }

  return { open, setOpen, change, cancel }
}
