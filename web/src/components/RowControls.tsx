import { useEffect, useRef, useState, type ReactNode, type Ref } from 'react'
import { ownPress, type ChangeOutcome } from '../core/hand'
import { CloseIcon, EraseIcon, PencilIcon } from './Icons'

/**
 * The look of a row's quiet control: a ghost circle. Where a fine pointer has room it shows
 * under the pointer or the focus of its row (`group/row`), elsewhere it is always there; the
 * keyboard reaches it on every row (web/DESIGN.md: hover is an extra, never the only way).
 */
const CONTROL =
  'flex size-11 cursor-pointer items-center justify-center rounded-full text-ink-muted transition-opacity duration-(--motion-fast) ease-out pointer-fine:hover:text-ink pointer-fine:@min-[32rem]:opacity-0 pointer-fine:@min-[32rem]:group-hover/row:opacity-100 pointer-fine:@min-[32rem]:group-focus-within/row:opacity-100'

/**
 * The width a list's rows keep for their controls, the same in every row and in every
 * state: the two icons at its right end, or in their place the confirm's "Delete" and its
 * cross (where the island is narrow the Delete is a filled bin, and the two take the icons'
 * own width). Set on the list; a row's last column is `var(--row-controls)`. So nothing
 * moves when one row confirms and the others put their controls away.
 */
export const ROW_CONTROLS_WIDTH = '[--row-controls:7rem] @max-[32rem]:[--row-controls:5.5rem]'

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
    <div className="flex justify-end">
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
 * A button's words, changed in place without changing its size: both are laid in one cell,
 * the one not shown kept invisible (and so not read either), and the button is as wide as
 * the wider. A foot's neighbour of Delete or Erase says "Cancel" while it confirms.
 */
export function SwapLabel({ swapped, to, children }: { swapped: boolean; to: string; children: ReactNode }) {
  return (
    <span className="grid">
      <span className={`col-start-1 row-start-1 flex items-center justify-center gap-2 ${swapped ? 'invisible' : ''}`}>
        {children}
      </span>
      <span className={`col-start-1 row-start-1 flex items-center justify-center ${swapped ? '' : 'invisible'}`}>{to}</span>
    </span>
  )
}

/**
 * The question before a draft is sent, inline in the draft's foot: the question (its
 * element is the caller's, holding the id `id` that names the group), then the action,
 * drawn with `actionClass` (Send keeps its filled button), and the way back (`keepLabel`)
 * as a small text button, any `detail` under them, and the line of a refusal. Escape
 * keeps, as the way back does, and leaves the island open. While `saving` both are off.
 */
export function QuietConfirm({
  id,
  question,
  action,
  actionClass,
  keepLabel,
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
  actionClass: string
  keepLabel: string
  keepRef?: Ref<HTMLButtonElement>
  saving: boolean
  line: string | null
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
          className="flex min-h-11 min-w-11 cursor-pointer items-center justify-center px-2 text-row text-ink-muted aria-disabled:cursor-default pointer-fine:hover:text-ink"
        >
          {keepLabel}
        </button>
      </div>
      {detail}
      {/* Said as it comes: always there, empty until then, so it is heard. */}
      <p role="status" className="text-meta text-ink-muted empty:hidden">
        {line ?? ''}
      </p>
    </div>
  )
}

/**
 * The confirm a row's Delete puts in place of the row's two controls, in their width
 * (`ROW_CONTROLS_WIDTH`), so the row and the rows around it do not move: a small filled
 * "Delete" in the danger colour (where the island is narrow, a filled bin named "Delete")
 * and, where the bin was, a quiet round cross, "Keep it". No words besides: the group is
 * named by the whole `question` for a screen reader. The focus starts on Delete, so a
 * second, separate press deletes. The cross, Escape or a press anywhere outside it keeps
 * the item (Escape leaves the island open); a refusal that closes, or a delete made, ends
 * it (`onDelete`'s answer: the island then hands the focus on). The line of a refusal that
 * keeps it open goes under the row's text (`lineClassName` places it in the row's grid, as
 * `className` places the confirm).
 */
export function RowConfirm({
  question,
  id,
  onDelete,
  onKeep,
  className = '',
  lineClassName,
}: {
  question: string
  /** The id of the question, which names the confirm. */
  id: string
  onDelete: () => Promise<ChangeOutcome>
  onKeep: () => void
  className?: string
  lineClassName: string
}) {
  const [saving, setSaving] = useState(false)
  const [line, setLine] = useState<string | null>(null)
  const remove = useRef<HTMLButtonElement>(null)
  const area = useRef<HTMLDivElement>(null)
  useEffect(() => {
    remove.current?.focus()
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
    <>
      <div
        ref={area}
        role="group"
        aria-labelledby={id}
        onKeyDown={(event) => {
          if (event.key !== 'Escape') return
          event.stopPropagation()
          if (!saving) onKeep()
        }}
        className={`flex justify-end ${className}`}
      >
        <span id={id} className="sr-only">
          {question}
        </span>
        <button
          ref={remove}
          type="button"
          aria-label="Delete"
          aria-disabled={saving || undefined}
          {...ownPress(() => void send())}
          className="group/delete flex h-11 min-w-11 shrink-0 cursor-pointer items-center justify-center aria-disabled:cursor-default"
        >
          <span className="flex h-8 items-center justify-center rounded-full bg-danger px-2.5 text-chip font-semibold text-on-danger group-aria-disabled/delete:bg-tint group-aria-disabled/delete:text-ink-muted @max-[32rem]:w-8 @max-[32rem]:px-0">
            <span className="@max-[32rem]:hidden">Delete</span>
            <span className="hidden @max-[32rem]:contents">
              <EraseIcon />
            </span>
          </span>
        </button>
        <button
          type="button"
          aria-label="Keep it"
          aria-disabled={saving || undefined}
          onClick={() => {
            if (!saving) onKeep()
          }}
          className="group/keep flex size-11 shrink-0 cursor-pointer items-center justify-center aria-disabled:cursor-default"
        >
          <span className="flex size-8 items-center justify-center rounded-full bg-tint text-ink-muted transition-colors duration-(--motion-fast) ease-out pointer-fine:group-hover/keep:text-ink">
            <CloseIcon />
          </span>
        </button>
      </div>
      {/* Said as it comes: always there, empty until then, so it is heard. */}
      <p role="status" className={`text-meta text-ink-muted empty:hidden ${lineClassName}`}>
        {line ?? ''}
      </p>
    </>
  )
}
