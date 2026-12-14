import { useId, useState } from 'react'
import { openWords, summaryOf } from '../core/trail'
import type { ShownList, ShownPart, Step } from '../core/types'
import { CheckIcon, ChevronIcon, CrossIcon } from './Icons'

/** The steps a turn took, one muted line each: a tick for one done, a cross for one that was not. */
function StepList({
  steps,
  id,
  hidden = false,
  className = '',
}: {
  steps: Step[]
  id?: string
  hidden?: boolean
  className?: string
}) {
  return (
    <ul id={id} hidden={hidden} className={`flex flex-col gap-1 ${className}`.trim()}>
      {steps.map((step, index) => (
        <li key={index} className="flex items-baseline gap-2 text-meta wrap-anywhere text-ink-muted">
          <span className={step.ok ? 'flex shrink-0 self-center' : 'flex shrink-0 self-center text-ink'}>
            {step.ok ? <CheckIcon /> : <CrossIcon />}
          </span>
          <span className="min-w-0">{step.line}</span>
        </li>
      ))}
    </ul>
  )
}

/**
 * The line of an ended turn: one quiet row, the summary of what Splash did
 * (`summaryOf`). With more than one step it is a button that opens the list of them
 * (`onToggle`). When the turn showed a list or an item, **Open**, a control of its own at
 * the row's end, opens it again in the island (`onShow`, its last shown).
 */
export function TrailLine({
  steps,
  shown,
  open,
  listId,
  onToggle,
  onShow,
}: {
  steps: Step[]
  shown: ShownPart | undefined
  open: boolean
  listId: string
  onToggle: () => void
  /** Opens what was shown; `opener` is the button pressed, which takes the focus back when the island closes. */
  onShow?: (show: ShownList, opener: HTMLElement) => void
}) {
  const summary = summaryOf(steps, shown)
  const expands = steps.length > 1
  return (
    <div className="reply-control flex flex-col">
      <div className="flex min-w-0 items-center">
        {expands ? (
          <button
            type="button"
            aria-expanded={open}
            aria-controls={listId}
            onClick={onToggle}
            className="-ms-3 flex min-h-11 min-w-0 cursor-pointer items-center gap-1.5 rounded-full px-3 text-meta text-ink-muted pointer-fine:hover:bg-tint"
          >
            <span className="min-w-0 truncate">{summary}</span>
            <span
              className={`flex shrink-0 transition-transform duration-(--motion-fast) ease-out ${open ? '' : '-rotate-90'}`}
            >
              <ChevronIcon />
            </span>
          </button>
        ) : (
          <p className="flex min-h-11 min-w-0 items-center text-meta text-ink-muted">
            <span className="min-w-0 truncate">{summary}</span>
          </p>
        )}
        {shown && (
          <button
            type="button"
            aria-label={`Open ${openWords(shown.show)}`}
            onClick={onShow && ((event) => onShow(shown.show, event.currentTarget))}
            className="flex min-h-11 shrink-0 cursor-pointer items-center rounded-full px-3 text-meta font-medium text-ink pointer-fine:hover:bg-tint"
          >
            Open
          </button>
        )}
      </div>
      {expands && <StepList steps={steps} id={listId} hidden={!open} />}
    </div>
  )
}

/**
 * What Splash did in a turn, above its answer. While the turn runs (`live`), each step that
 * ended is listed as it ends, in the lines code wrote for it, above the working line; once
 * it has ended, the turn's one line (`TrailLine`) takes its place. A turn with no step and
 * nothing shown has none.
 */
export function Trail({
  steps,
  shown,
  live,
  onShow,
}: {
  steps: Step[]
  /** The last list or item the turn showed, if any. */
  shown?: ShownPart
  live: boolean
  onShow?: (show: ShownList, opener: HTMLElement) => void
}) {
  const [open, setOpen] = useState(false)
  const listId = useId()
  // Live, in the reply's column (`reply-steps`, index.css).
  if (live) return steps.length > 0 ? <StepList steps={steps} className="reply-steps" /> : null
  if (steps.length === 0 && !shown) return null
  return (
    <TrailLine
      steps={steps}
      shown={shown}
      open={open}
      listId={listId}
      onToggle={() => setOpen(!open)}
      onShow={onShow}
    />
  )
}
