import type { CalendarView } from '../core/types'
import { ASKING } from './AppList'

/**
 * The events of the list. Each row: its number (quiet), the time it starts (quiet, in a
 * column of one width, so the titles line up; a longer time wraps in it), then its title,
 * with where it is under it, quieter, when the event says. The rows are not controls.
 */
export function CalendarRows({ view }: { view: CalendarView }) {
  return (
    <ul>
      {view.rows.map((row) => (
        <li
          key={row.n}
          className={`grid min-h-12 grid-cols-[1.25rem_4.75rem_minmax(0,1fr)] content-center items-baseline gap-x-3 border-t border-rule px-5 py-2.5 text-row leading-[1.4] @max-[32rem]:gap-x-2.5 @max-[32rem]:px-3.5 @max-[32rem]:py-3 ${
            view.asking === row.n ? 'bg-tint' : ''
          }`}
        >
          <span className="text-end text-meta text-ink-muted tabular-nums">{row.n}</span>
          <span className="text-meta text-ink-muted tabular-nums">{row.when}</span>
          <span className="flex min-w-0 flex-col gap-0.5">
            <span className="wrap-break-word text-ink">{row.title}</span>
            {row.where && (
              <span className="text-meta wrap-break-word text-ink-muted">{row.where}</span>
            )}
            {view.asking === row.n && <span className="text-meta text-ink-muted">{ASKING}</span>}
          </span>
        </li>
      ))}
    </ul>
  )
}
