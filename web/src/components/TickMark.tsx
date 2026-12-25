import { reminderTickId } from '../core/reminders'
import type { ReminderRow } from '../core/types'
import { CheckIcon } from './Icons'

/** All of it shown, and none of it, from its right edge: what a wipe left to right reveals. */
const SHOWN = '[clip-path:inset(0)]'
const HIDDEN = '[clip-path:inset(0_100%_0_0)]'
const TICK_MOTION = 'duration-(--motion-tick) ease-out'

/**
 * The round tick: a ring; ticked, a disc fills it from its middle and the check is drawn
 * in, left to right, in the colours of where it stands. Unticked, both go back the way they came.
 */
export function TickMark({ done, hover }: { done: boolean; hover: boolean }) {
  return (
    <span className="relative size-4.5">
      <span
        className={`absolute inset-0 rounded-full border-[0.09375rem] border-ink-muted ${
          hover ? 'pointer-fine:group-hover:border-ink' : ''
        }`}
      />
      <span
        data-fill=""
        className={`absolute inset-0 rounded-full bg-ink transition-[opacity,scale] ${TICK_MOTION} ${
          done ? '' : 'scale-50 opacity-0'
        }`}
      />
      <span
        data-check=""
        className={`absolute inset-0 flex items-center justify-center text-paper transition-[clip-path] ${TICK_MOTION} ${
          done ? SHOWN : HIDDEN
        }`}
      >
        <CheckIcon />
      </span>
    </span>
  )
}

/**
 * The tick of a reminder's row, on Reminders and on Calendar: `TickMark` in a 2.75rem
 * target that gives under the press, named for what the press does.
 */
export function RowTick({
  row,
  locked,
  waiting,
  leaving,
  onTick,
  className = '',
}: {
  row: ReminderRow
  /** It takes no press: a question waits on the row, or its form or confirm is open. */
  locked: boolean
  /** Its tick is out: a second press waits for it. */
  waiting: boolean
  /** The row has left the list and is on its way out: not a control any more. */
  leaving: boolean
  onTick: () => void
  className?: string
}) {
  const off = locked || waiting || leaving
  return (
    <button
      type="button"
      id={leaving ? undefined : reminderTickId(row.pos)}
      aria-label={`Mark "${row.text}" as ${row.done ? 'not done' : 'done'}`}
      aria-disabled={locked || undefined}
      // Excluded from the press motion of index.css while the row waits.
      data-disabled={off ? '' : undefined}
      onClick={off ? undefined : onTick}
      className={`group flex size-11 shrink-0 items-center justify-center rounded-full ${
        locked ? 'cursor-default' : 'cursor-pointer'
      } ${off ? '' : 'active:scale-94'} ${className}`}
    >
      <TickMark done={row.done} hover={!off} />
    </button>
  )
}

/**
 * The text beside a tick. Done, it is struck through and in muted ink: a copy so drawn is wiped
 * in over it from the left as the text itself is wiped away, so the strike is drawn along
 * the text and the ink quiets with it; not done again, the strike goes back to the left.
 * The copy is drawn by CSS from an attribute, so the page holds the words once.
 */
export function StruckText({ text, done }: { text: string; done: boolean }) {
  return (
    <span className="min-w-0 grow grid wrap-break-word">
      <span
        className={`col-start-1 row-start-1 text-ink transition-[clip-path] ${TICK_MOTION} ${
          done ? '[clip-path:inset(0_0_0_100%)]' : SHOWN
        }`}
      >
        {text}
      </span>
      <span
        aria-hidden="true"
        data-struck={text}
        className={`col-start-1 row-start-1 text-ink-muted line-through transition-[clip-path] before:content-[attr(data-struck)] ${TICK_MOTION} ${
          done ? SHOWN : HIDDEN
        }`}
      />
    </span>
  )
}
