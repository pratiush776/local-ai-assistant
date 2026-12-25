import type { MouseEvent, RefObject } from 'react'

const BOX = 'relative flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-full px-3'
/** As wide as "Undone", so nothing beside it moves when that takes its place. */
const ROOM = "flex-col before:invisible before:h-0 before:font-normal before:content-['Undone']"

/**
 * Undo at the end of a line that says what was done: of what was noted, or of a change.
 * Pressed on a line that stays, the word **Undone** stands in its place and can hold the focus.
 */
export function UndoControl({ line, undone, onUndo, place }: {
  /** The line it stands on, which it is named by. */
  line: string
  /** Of a line that stays: whether it was undone. */
  undone?: boolean
  onUndo: (event: MouseEvent<HTMLButtonElement>) => void
  place?: RefObject<HTMLElement | null>
}) {
  if (undone) {
    return (
      <span ref={place} tabIndex={-1} className={BOX}>
        Undone
      </span>
    )
  }
  return (
    <button
      ref={place as RefObject<HTMLButtonElement | null> | undefined}
      type="button"
      aria-label={`Undo: ${line}`}
      onClick={onUndo}
      className={`${BOX} ${undone === false ? ROOM : ''} cursor-pointer font-medium text-ink after:absolute after:inset-x-0 after:top-1/2 after:h-13 after:-translate-y-1/2 pointer-fine:hover:bg-tint`}
    >
      Undo
    </button>
  )
}
