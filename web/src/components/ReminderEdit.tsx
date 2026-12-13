import { useEffect, useRef, useState } from 'react'
import { FILLED, QUIET, type ChangeOutcome } from '../core/hand'
import {
  DELETE_REMINDER_QUESTION,
  REMINDER_FIELDS,
  reminderFieldId,
  reminderFields,
  type ReminderFields,
} from '../core/reminders'
import type { ReminderRow } from '../core/types'
import { EraseIcon } from './Icons'

/** The look of the form's fields (as a draft's, in MailDrafts.tsx). */
const FIELD =
  'min-h-11 w-full rounded-row border border-rule bg-transparent px-3.5 py-2 text-message text-ink aria-invalid:border-ink'

/**
 * A reminder's row edited in place: its text, its notes (may be left empty), its day and its
 * time of day (native pickers; the time may be left empty), each labelled; under them "Save", "Cancel" and, apart,
 * "Delete", and the line of a refusal. The focus starts in the text. Escape cancels (in the
 * confirm, it keeps the reminder). "Delete" puts its confirm in the buttons' place. A
 * refusal about one field puts the focus in it; one that closes the form, or a change made,
 * ends it (`onChange`'s answer: the island then hands the focus on).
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
  const [form, setForm] = useState(() => reminderFields(row))
  const [deleting, setDeleting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [line, setLine] = useState<string | null>(null)
  const [flagged, setFlagged] = useState<keyof ReminderFields | null>(null)
  const fields = useRef<Partial<Record<keyof ReminderFields, HTMLInputElement | HTMLTextAreaElement | null>>>({})
  const deleteButton = useRef<HTMLButtonElement>(null)
  const keepButton = useRef<HTMLButtonElement>(null)

  // Opened, the focus is in the text; the confirm puts it on "Keep it", and "Keep it" back
  // on "Delete".
  useEffect(() => {
    fields.current.text?.focus()
  }, [])
  const wasDeleting = useRef(false)
  useEffect(() => {
    if (deleting) keepButton.current?.focus()
    else if (wasDeleting.current) deleteButton.current?.focus()
    wasDeleting.current = deleting
  }, [deleting])
  useEffect(() => {
    if (flagged !== null) fields.current[flagged]?.focus()
  }, [flagged])

  async function send(action: 'edit' | 'delete', sent?: ReminderFields) {
    if (saving) return
    setSaving(true)
    setLine(null)
    setFlagged(null)
    const outcome = await onChange(action, sent)
    // Made, or closed by its answer: the row is drawn again without the form.
    if (outcome.done || outcome.close) return
    setSaving(false)
    setLine(outcome.line)
    if (outcome.field !== undefined) setFlagged(outcome.field as keyof ReminderFields)
  }

  const lineId = `${reminderFieldId('text')}-line`
  const confirmId = `${reminderFieldId('text')}-confirm`
  return (
    <form
      aria-label={`Edit "${row.text}"`}
      // The backend checks the fields and says what is wrong, in the island's words.
      noValidate
      onSubmit={(event) => {
        event.preventDefault()
        if (!deleting) void send('edit', form)
      }}
      onKeyDown={(event) => {
        // Escape here closes the confirm, or the form, and leaves the island open.
        if (event.key !== 'Escape') return
        event.stopPropagation()
        if (saving) return
        if (deleting) setDeleting(false)
        else onCancel()
      }}
      className="col-span-2 flex min-w-0 flex-col gap-3 pt-2 pb-3"
    >
      <div className="flex flex-wrap gap-x-3 gap-y-3">
        {REMINDER_FIELDS.map(({ name, label, type }) => {
          const shared = {
            ref: (element: HTMLInputElement | HTMLTextAreaElement | null) => {
              fields.current[name] = element
            },
            value: form[name],
            readOnly: saving || deleting,
            autoComplete: 'off',
            'aria-invalid': flagged === name || undefined,
            'aria-describedby': flagged === name && line !== null ? lineId : undefined,
            onChange: (event: { target: { value: string } }) => setForm({ ...form, [name]: event.target.value }),
          }
          return (
            <div
              key={name}
              // The text and the notes take the whole line; the day and the time share one
              // while each has its 9rem, else stack.
              className={`flex flex-col gap-1.5 ${
                type === 'text' || type === 'textarea' ? 'min-w-0 basis-full' : 'min-w-[9rem] flex-1'
              }`}
            >
              <label htmlFor={reminderFieldId(name)} className="text-meta font-medium text-ink-muted">
                {label}
              </label>
              {type === 'textarea' ? (
                <textarea id={reminderFieldId(name)} {...shared} rows={2} className={`${FIELD} resize-y`} />
              ) : (
                <input id={reminderFieldId(name)} type={type} {...shared} className={`${FIELD} ${type === 'text' ? '' : 'tabular-nums'}`} />
              )}
            </div>
          )
        })}
      </div>
      {deleting ? (
        <div role="group" aria-labelledby={confirmId} className="flex flex-col gap-2">
          <p id={confirmId} className="font-display text-title">
            {DELETE_REMINDER_QUESTION}
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              aria-disabled={saving || undefined}
              onClick={() => void send('delete')}
              className={FILLED}
            >
              Delete
            </button>
            <button
              ref={keepButton}
              type="button"
              aria-disabled={saving || undefined}
              onClick={() => {
                if (!saving) setDeleting(false)
              }}
              className={QUIET}
            >
              Keep it
            </button>
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap gap-2">
          <button type="submit" aria-disabled={saving || undefined} className={FILLED}>
            Save
          </button>
          <button
            type="button"
            aria-disabled={saving || undefined}
            onClick={() => {
              if (!saving) onCancel()
            }}
            className={QUIET}
          >
            Cancel
          </button>
          <button
            ref={deleteButton}
            type="button"
            aria-disabled={saving || undefined}
            onClick={() => {
              if (saving) return
              setLine(null)
              setFlagged(null)
              setDeleting(true)
            }}
            className={`${QUIET} ms-auto`}
          >
            <EraseIcon />
            Delete
          </button>
        </div>
      )}
      {/* Said as it comes: always there, empty until then, so it is heard. */}
      <p id={lineId} role="status" className="text-meta text-ink-muted empty:hidden">
        {line ?? ''}
      </p>
    </form>
  )
}
