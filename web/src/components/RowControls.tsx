import { useEffect, useRef, useState, type ReactNode } from 'react'
import { FILLED, QUIET, type ChangeOutcome } from '../core/hand'
import { EraseIcon, PencilIcon } from './Icons'

/**
 * The look of a row's quiet control: a ghost circle. Where a fine pointer has room it shows
 * under the pointer or the focus of its row (`group/row`), elsewhere it is always there; the
 * keyboard reaches it on every row (web/DESIGN.md: hover is an extra, never the only way).
 */
const CONTROL =
  'flex size-11 cursor-pointer items-center justify-center rounded-full text-ink-muted transition-opacity duration-(--motion-fast) ease-out pointer-fine:hover:text-ink pointer-fine:@min-[32rem]:opacity-0 pointer-fine:@min-[32rem]:group-hover/row:opacity-100 pointer-fine:@min-[32rem]:group-focus-within/row:opacity-100'

/**
 * A row's two quiet controls at its right, each named for the item: Edit (a pencil) and
 * Delete (a bin), with the ids the focus is handed to.
 */
export function RowControls({
  name,
  editId,
  deleteId,
  onEdit,
  onDelete,
}: {
  /** What the row is called, as its controls name it: `Edit "Call the bank"`. */
  name: string
  editId: string
  deleteId: string
  onEdit: () => void
  onDelete: () => void
}) {
  return (
    <div className="flex">
      <button type="button" id={editId} aria-label={`Edit "${name}"`} onClick={onEdit} className={CONTROL}>
        <PencilIcon />
      </button>
      <button type="button" id={deleteId} aria-label={`Delete "${name}"`} onClick={onDelete} className={CONTROL}>
        <EraseIcon />
      </button>
    </div>
  )
}

/**
 * The confirm a row's Delete puts in the row's place: what the row is (`children`, so the
 * person sees which item the question is about), the question, then "Delete" and "Keep
 * it", and the line of a refusal. The focus starts on "Keep it". "Keep it" or Escape keeps
 * the item (Escape leaves the island open); a refusal that closes, or a delete made, ends it
 * (`onDelete`'s answer: the island then hands the focus on).
 */
export function RowConfirm({
  question,
  id,
  onDelete,
  onKeep,
  children,
}: {
  question: string
  /** The id of the question, which names the confirm. */
  id: string
  onDelete: () => Promise<ChangeOutcome>
  onKeep: () => void
  /** The row's item as it is drawn, above the question. */
  children: ReactNode
}) {
  const [saving, setSaving] = useState(false)
  const [line, setLine] = useState<string | null>(null)
  const keep = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    keep.current?.focus()
  }, [])

  async function send() {
    if (saving) return
    setSaving(true)
    setLine(null)
    const outcome = await onDelete()
    // Made, or closed by its answer: the row is drawn again without the confirm.
    if (outcome.done || outcome.close) return
    setSaving(false)
    setLine(outcome.line)
  }

  return (
    <div
      role="group"
      aria-labelledby={id}
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return
        event.stopPropagation()
        if (!saving) onKeep()
      }}
      className="col-span-2 flex min-w-0 flex-col gap-2 pt-3 pb-3"
    >
      {children}
      <p id={id} className="font-display text-title wrap-break-word">
        {question}
      </p>
      <div className="flex flex-wrap gap-2">
        <button type="button" aria-disabled={saving || undefined} onClick={() => void send()} className={FILLED}>
          Delete
        </button>
        <button
          ref={keep}
          type="button"
          aria-disabled={saving || undefined}
          onClick={() => {
            if (!saving) onKeep()
          }}
          className={QUIET}
        >
          Keep it
        </button>
      </div>
      {/* Said as it comes: always there, empty until then, so it is heard. */}
      <p role="status" className="text-meta text-ink-muted empty:hidden">
        {line ?? ''}
      </p>
    </div>
  )
}
