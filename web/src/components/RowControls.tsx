import { useEffect, useRef, useState, type ReactNode, type Ref } from 'react'
import type { ChangeOutcome } from '../core/hand'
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
 * The look of a quiet confirm's text buttons: small words with a 2.75rem target from their
 * padding (web/DESIGN.md: every target 2.75rem). The action is `ink` at weight 600, "Keep
 * it" is muted; neither is a pill.
 */
const TEXT_BUTTON =
  'flex min-h-11 min-w-11 cursor-pointer items-center justify-center px-2 text-row aria-disabled:cursor-default aria-disabled:text-ink-muted'
const CONFIRM_ACTION = `${TEXT_BUTTON} font-semibold text-ink underline-offset-4 pointer-fine:hover:underline`
const CONFIRM_KEEP = `${TEXT_BUTTON} text-ink-muted pointer-fine:hover:text-ink`

/**
 * A quiet confirm, inline where its action was: the question (its element is the caller's,
 * holding the id `id` that names the group), then the action and "Keep it" (or
 * `keepLabel`) as small text buttons, any `detail` under them, and the line of a refusal
 * (`line`, unless the caller draws it).
 * The action is drawn with `actionClass` (a draft's Send keeps its filled button). Escape
 * keeps, as "Keep it" does, and leaves the island open. While `saving` both are off.
 */
export function QuietConfirm({
  id,
  question,
  action,
  actionClass = CONFIRM_ACTION,
  keepLabel = 'Keep it',
  keepRef,
  saving,
  line,
  detail,
  onAction,
  onKeep,
}: {
  id: string
  question: ReactNode
  action: ReactNode
  actionClass?: string
  keepLabel?: string
  keepRef?: Ref<HTMLButtonElement>
  saving: boolean
  /** The line of a refusal; left out where the caller draws it. */
  line?: string | null
  detail?: ReactNode
  onAction: () => void
  onKeep: () => void
}) {
  return (
    <div
      role="group"
      aria-labelledby={id}
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return
        event.stopPropagation()
        if (!saving) onKeep()
      }}
      className="flex min-w-0 flex-col gap-1"
    >
      <div className="flex min-w-0 flex-wrap items-center gap-x-1">
        {question}
        <button type="button" aria-disabled={saving || undefined} onClick={onAction} className={actionClass}>
          {action}
        </button>
        <button
          ref={keepRef}
          type="button"
          aria-disabled={saving || undefined}
          onClick={() => {
            if (!saving) onKeep()
          }}
          className={CONFIRM_KEEP}
        >
          {keepLabel}
        </button>
      </div>
      {detail}
      {/* Said as it comes: always there, empty until then, so it is heard. */}
      {line !== undefined && (
        <p role="status" className="text-meta text-ink-muted empty:hidden">
          {line ?? ''}
        </p>
      )}
    </div>
  )
}

/**
 * The confirm a row's Delete puts in place of the row's two controls, the row's text still
 * in sight beside it: "Delete?", then "Delete" and "Keep it" (the group is named by the
 * whole `question`), and the line of a refusal. Where the island is narrow it wraps under
 * the text (`className` places it). The focus starts on "Keep it". "Keep it", Escape or a
 * press anywhere outside it keeps the item (Escape leaves the island open); a refusal that
 * closes, or a delete made, ends it (`onDelete`'s answer: the island then hands the focus
 * on).
 */
export function RowConfirm({
  question,
  id,
  onDelete,
  onKeep,
  className = '',
}: {
  question: string
  /** The id of the question, which names the confirm. */
  id: string
  onDelete: () => Promise<ChangeOutcome>
  onKeep: () => void
  className?: string
}) {
  const [saving, setSaving] = useState(false)
  const [line, setLine] = useState<string | null>(null)
  const keep = useRef<HTMLButtonElement>(null)
  const area = useRef<HTMLDivElement>(null)
  useEffect(() => {
    keep.current?.focus()
  }, [])

  // A press anywhere outside the confirm keeps the item, and then does its own thing. A
  // control that is off (the row's own tick) is no press: kept, it would be on again by the
  // time the click lands, and tick the item.
  const now = useRef({ saving, onKeep })
  useEffect(() => {
    now.current = { saving, onKeep }
  })
  useEffect(() => {
    function away(event: PointerEvent) {
      if (now.current.saving) return
      if (event.target instanceof Node && area.current?.contains(event.target)) return
      if (event.target instanceof Element && event.target.closest('[aria-disabled="true"]')) return
      now.current.onKeep()
    }
    document.addEventListener('pointerdown', away, true)
    return () => document.removeEventListener('pointerdown', away, true)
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
    <div ref={area} className={`flex min-w-0 justify-end ${className}`}>
      <QuietConfirm
        id={id}
        question={
          <p id={id} className="me-1 text-meta text-ink-muted">
            <span aria-hidden="true">Delete?</span>
            <span className="sr-only">{question}</span>
          </p>
        }
        action="Delete"
        keepRef={keep}
        saving={saving}
        line={line}
        onAction={() => void send()}
        onKeep={onKeep}
      />
    </div>
  )
}
