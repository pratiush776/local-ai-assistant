import { useId, useRef, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { clock, dateName, type Morning, type MorningAction } from '../core/day'
import { AppIcon, RetryIcon, RowChevronIcon } from './Icons'
import { useDayIsland } from './dayNotices'

const control = 'flex min-h-11 w-full cursor-pointer items-center justify-between gap-2 rounded-row px-3 text-row font-semibold hover:bg-tint disabled:cursor-default'

/** A lab control alongside the shell, outside the user's timeline and scroll pane.
 * Native popovers supply light dismissal, Escape and focus return. */
export function DemoDock({ morning, disabled, change, back }: {
  morning: Morning; disabled: boolean; change: (action: MorningAction) => void; back?: ReactNode
}) {
  const { dockSlot } = useDayIsland()
  const menu = useRef<HTMLDivElement>(null)
  const id = useId()
  const next = morning.next_time
  function run(action: 'advance' | 'next_day' | 'reset') {
    menu.current?.hidePopover()
    change(action)
  }
  const dock = (
    <fieldset disabled={disabled} className="min-w-0">
      <button type="button" popoverTarget={id} aria-label="Demo clock" title="Demo clock"
        className="flex min-h-11 cursor-pointer items-center justify-center gap-1.5 rounded-full bg-paper px-3.5 text-chip font-semibold text-ink-muted hover:text-ink">
        <AppIcon app="clock" /> Demo
      </button>
      <div popover="auto" ref={menu} id={id} role="group" aria-label="Demo controls"
        className="fixed inset-auto end-3 top-16 m-0 max-h-[calc(100dvh-5rem)] w-[min(17rem,100vw-1.5rem)] origin-top-right overflow-y-auto overscroll-contain rounded-card border border-rule bg-paper p-2 text-ink motion-safe:transition-[opacity,scale] motion-safe:duration-(--motion-fast) starting:scale-95 starting:opacity-0">
        <p className="px-3 py-2 text-meta text-ink-muted">{dateName(morning.at.slice(0, 10))} · {clock(morning.at.slice(11, 16))}</p>
        {next && <button type="button" className={control} onClick={() => run('advance')}>
          Advance to {clock(next)} <RowChevronIcon />
        </button>}
        {morning.next_date && <button type="button" className={control} onClick={() => run('next_day')}>
          Next day <RowChevronIcon />
        </button>}
        <button type="button" className={control} onClick={() => run('reset')}>Reset demo <RetryIcon /></button>
        {back && <div className="px-3">{back}</div>}
      </div>
    </fieldset>
  )
  return dockSlot ? createPortal(dock, dockSlot) : dock
}
