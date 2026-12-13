import type { ChangeOutcome } from '../core/hand'
import {
  DELETE_REMINDER_QUESTION,
  REMINDER_FIELDS,
  reminderFieldId,
  reminderFields,
  type ReminderFields,
} from '../core/reminders'
import type { ReminderRow } from '../core/types'
import { RowEdit } from './RowEdit'

/**
 * A reminder's row edited in place (RowEdit): its text, its notes (may be left empty), its
 * day and its time of day (the time may be left empty); the focus starts in the text.
 */
export function ReminderEdit({
  row,
  onChange,
  onCancel,
}: {
  row: ReminderRow
  /** An edit or a delete of the reminder (`.../act`), answered with how it was taken. */
  onChange: (action: 'edit' | 'delete', fields?: ReminderFields) => Promise<ChangeOutcome>
  /** "Cancel" or Escape: the form closes, nothing changed. */
  onCancel: () => void
}) {
  return (
    <RowEdit
      label={`Edit "${row.text}"`}
      fields={REMINDER_FIELDS}
      start={reminderFields(row)}
      fieldId={reminderFieldId}
      question={DELETE_REMINDER_QUESTION}
      onChange={onChange}
      onCancel={onCancel}
    />
  )
}
