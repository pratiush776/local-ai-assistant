import { useEffect, useRef, useState } from 'react'
import { FILLED, QUIET, type ChangeOutcome } from '../core/hand'
import { EraseIcon } from './Icons'

/** The look of the form's fields (as a draft's, in MailDrafts.tsx). */
const FIELD =
  'min-h-11 w-full rounded-row border border-rule bg-transparent px-3.5 py-2 text-message text-ink aria-invalid:border-ink'

/** A field of a row's form: its name in the item's fields, its label and its input's type. */
export interface RowField<F> {
  name: keyof F & string
  label: string
  type: 'text' | 'textarea' | 'date' | 'time'
}

/**
 * A row of an app edited in place (a reminder's, an event's): its fields, each labelled (a
 * text and a textarea take the whole line; native day and time pickers share one while
 * each has its 9rem, else stack); under them "Save", "Cancel" and, apart, "Delete", and the
 * line of a refusal. The focus starts in the first field. Escape cancels (in the confirm, it
 * keeps the item). "Delete" puts its confirm (`question`) in the buttons' place. A refusal
 * about one field puts the focus in it; one that closes the form, or a change made, ends it
 * (`onChange`'s answer: the island then hands the focus on).
 */
export function RowEdit<F extends { [K in keyof F]: string }>({
  label,
  fields: shape,
  start,
  fieldId,
  question,
  onChange,
  onCancel,
}: {
  /** The form's accessible name: `Edit "Call the bank"`. */
  label: string
  fields: readonly RowField<F>[]
  /** The fields as the item holds them. */
  start: F
  /** The id of a field of the one row's form open. */
  fieldId: (name: keyof F & string) => string
  /** The confirm before a delete. */
  question: string
  /** An edit or a delete of the item (`.../act`), answered with how it was taken. */
  onChange: (action: 'edit' | 'delete', fields?: F) => Promise<ChangeOutcome>
  /** "Cancel" or Escape: the form closes, nothing changed. */
  onCancel: () => void
}) {
  const [form, setForm] = useState(start)
  const [deleting, setDeleting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [line, setLine] = useState<string | null>(null)
  const [flagged, setFlagged] = useState<keyof F | null>(null)
  const inputs = useRef<Partial<Record<keyof F, HTMLInputElement | HTMLTextAreaElement | null>>>({})
  const deleteButton = useRef<HTMLButtonElement>(null)
  const keepButton = useRef<HTMLButtonElement>(null)
  const first = shape[0].name

  // Opened, the focus is in the first field; the confirm puts it on "Keep it", and "Keep
  // it" back on "Delete".
  useEffect(() => {
    inputs.current[first]?.focus()
  }, [first])
  const wasDeleting = useRef(false)
  useEffect(() => {
    if (deleting) keepButton.current?.focus()
    else if (wasDeleting.current) deleteButton.current?.focus()
    wasDeleting.current = deleting
  }, [deleting])
  useEffect(() => {
    if (flagged !== null) inputs.current[flagged]?.focus()
  }, [flagged])

  async function send(action: 'edit' | 'delete', sent?: F) {
    if (saving) return
    setSaving(true)
    setLine(null)
    setFlagged(null)
    const outcome = await onChange(action, sent)
    // Made, or closed by its answer: the row is drawn again without the form.
    if (outcome.done || outcome.close) return
    setSaving(false)
    setLine(outcome.line)
    if (outcome.field !== undefined) setFlagged(outcome.field as keyof F)
  }

  const lineId = `${fieldId(first)}-line`
  const confirmId = `${fieldId(first)}-confirm`
  return (
    <form
      aria-label={label}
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
        {shape.map(({ name, label: named, type }) => {
          const shared = {
            ref: (element: HTMLInputElement | HTMLTextAreaElement | null) => {
              inputs.current[name] = element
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
              className={`flex flex-col gap-1.5 ${
                type === 'text' || type === 'textarea' ? 'min-w-0 basis-full' : 'min-w-[9rem] flex-1'
              }`}
            >
              <label htmlFor={fieldId(name)} className="text-meta font-medium text-ink-muted">
                {named}
              </label>
              {type === 'textarea' ? (
                <textarea id={fieldId(name)} {...shared} rows={2} className={`${FIELD} resize-y`} />
              ) : (
                <input id={fieldId(name)} type={type} {...shared} className={`${FIELD} ${type === 'text' ? '' : 'tabular-nums'}`} />
              )}
            </div>
          )
        })}
      </div>
      {deleting ? (
        <div role="group" aria-labelledby={confirmId} className="flex flex-col gap-2">
          <p id={confirmId} className="font-display text-title wrap-break-word">
            {question}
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
