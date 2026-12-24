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
