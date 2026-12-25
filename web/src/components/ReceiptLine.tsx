import { useEffect, useRef, type RefObject } from 'react'
import { receiptText, type Receipt } from '../core/decisions'
import type { Undo } from '../core/types'
import { drawnUndo, type UndoPress } from '../core/undo'
import { AlertIcon, DoneIcon, UndoIcon } from './Icons'
import { UndoControl } from './UndoControl'

const MOTION = {
  still: '',
  // It comes as its card fades out over it.
  settling: 'transition-opacity duration-(--motion-fast) ease-out starting:opacity-0',
  // As a sent message arrives: it fades in and rises 0.5rem.
  arriving:
    'transition-[opacity,translate] duration-(--motion-base) ease-out starting:translate-y-2 starting:opacity-0',
}

interface Props {
  receipt: Receipt
  undo: Undo
  /** Its Undo was pressed on this screen. */
  press?: UndoPress
  onUndo: () => void
  /** How it comes: in its card's place, or by itself; read back with the chat, it is just there. */
  motion: keyof typeof MOTION
  /** What was pressed for it on this screen is gone: the keyboard focus stays at its place. */
  holdsFocus: boolean
  /** Where the focus may be taken from besides nowhere: its card, else the line itself. */
  within?: RefObject<HTMLElement | null>
}

/**
 * What stays of a change (DESIGN.md, "A receipt"): one made at once, or an answered card's.
 * It offers Undo while the change can be taken back; undone, it stays as it is, quiet.
 */
export function ReceiptLine({ receipt, undo, press, onUndo, motion, holdsFocus, within }: Props) {
  const line = useRef<HTMLDivElement>(null)
  const control = useRef<HTMLElement>(null)
  const offers = drawnUndo(undo, press)
  const pressed = press !== undefined

  // The focus follows to what stands where the press was: Undone, or Undo again; the line
  // itself after its card, or once nothing is offered. Never when the person has moved on.
  useEffect(() => {
    if (!holdsFocus) return
    const active = document.activeElement
    const lost = active === null || active === document.body
    if (!lost && !(within ?? line).current?.contains(active)) return
    const target = pressed ? (control.current ?? line.current) : line.current
    target?.focus({ preventScroll: true })
  }, [holdsFocus, pressed, offers, within])

  const place = `col-start-1 row-start-1 min-w-0 self-start wrap-anywhere ${MOTION[motion]}`
  const focus = { 'data-receipt': '', ref: line, tabIndex: holdsFocus ? -1 : undefined }
  if (receipt.look === 'quiet') {
    return (
      <div {...focus} className={`${place} py-0.5 text-meta text-ink-muted`}>
        {receipt.words}
      </div>
    )
  }
  if (receipt.look === 'alert') {
    return (
      <div {...focus} className={`${place} flex items-start gap-2.5 text-status leading-[1.45] font-normal text-ink`}>
        <AlertIcon />
        <p className="min-w-0">{receipt.words}</p>
      </div>
    )
  }
  const undone = offers === 'done'
  return (
    <div {...focus} className={`reply-control ${place} text-status leading-[1.45] font-normal`}>
      {/* As high as two lines, so nothing moves when the words of its end change. */}
      <div className={`flex min-h-[max(var(--spacing-11),2lh)] items-center ${undone ? 'text-ink-muted' : 'text-ink'}`}>
        {undone ? (
          <span className="mr-2.5 flex shrink-0">
            <UndoIcon />
          </span>
        ) : (
          // Made here, its tick is drawn in, left to right, as it comes.
          <span
            data-draw={motion === 'still' ? undefined : ''}
            className={`mr-2.5 flex shrink-0 *:mt-0 ${
              motion === 'still'
                ? ''
                : '[clip-path:inset(0)] transition-[clip-path] duration-(--motion-tick) ease-out starting:[clip-path:inset(0_100%_0_0)]'
            }`}
          >
            <DoneIcon />
          </span>
        )}
        <p className="line-clamp-2 min-w-0">
          <span className={undone ? '' : 'font-semibold'}>{receipt.words}</span>
          <span className="text-ink-muted"> · {receipt.values}</span>
        </p>
        {offers !== null && (
          <UndoControl line={receiptText(receipt)} undone={undone} onUndo={onUndo} place={control} />
        )}
      </div>
      {/* There from the press on, so a screen reader hears what its answer puts in it. */}
      {press && (
        <p role="status" className="pl-7 text-meta text-ink-muted not-empty:pb-2">
          {press.undo === offers ? press.line : null}
        </p>
      )}
    </div>
  )
}
