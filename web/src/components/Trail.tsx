import { useId, useState } from 'react'
import type { Step } from '../core/types'
import { CheckIcon, ChevronIcon, CrossIcon } from './Icons'

/** "1 step", "3 steps". */
const counted = (count: number) => `${count} ${count === 1 ? 'step' : 'steps'}`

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
 * The trail of an ended turn, closed: one quiet line, how many steps and what they were,
 * that opens to the list of them. `onToggle` opens or closes it.
 */
export function TrailToggle({
  steps,
  open,
  listId,
  onToggle,
}: {
  steps: Step[]
  open: boolean
  listId: string
  onToggle: () => void
}) {
  return (
    <div className="reply-control flex flex-col">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={listId}
        onClick={onToggle}
        className="-ms-3 flex min-h-11 max-w-full cursor-pointer items-center gap-1.5 self-start rounded-full px-3 text-meta text-ink-muted pointer-fine:hover:bg-tint"
      >
        <span className="min-w-0 truncate">
          {counted(steps.length)} · {steps.map((step) => step.line).join(', ')}
        </span>
        <span
          className={`flex shrink-0 transition-transform duration-(--motion-fast) ease-out ${open ? '' : '-rotate-90'}`}
        >
          <ChevronIcon />
        </span>
      </button>
      <StepList steps={steps} id={listId} hidden={!open} />
    </div>
  )
}

/**
 * What Splash did in a turn, above its answer, in the lines code wrote for each step.
 * While the turn runs (`live`), each step that ended is listed as it ends, above the
 * working line; once it has ended, the trail is one closed line that opens to the list. A
 * turn with no step shows nothing.
 */
export function Trail({ steps, live }: { steps: Step[]; live: boolean }) {
  const [open, setOpen] = useState(false)
  const listId = useId()
  if (steps.length === 0) return null
  // Live, in the reply's column (`reply-steps`, index.css).
  if (live) return <StepList steps={steps} className="reply-steps" />
  return <TrailToggle steps={steps} open={open} listId={listId} onToggle={() => setOpen(!open)} />
}
