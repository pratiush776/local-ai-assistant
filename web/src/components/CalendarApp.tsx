import { useRef } from 'react'
import { carriesDay } from '../core/time'
import type { CalendarView } from '../core/types'
import { listName, useRowsArrive } from '../theme/motion'
import { ASKING } from './AppList'

const ROW =
  'min-h-12 content-center items-baseline border-t border-rule px-5 py-2.5 text-row leading-[1.4] @max-[32rem]:px-3.5 @max-[32rem]:py-3'

/**
 * The events of the list. Each row: its number (quiet), then its time and its title, with
 * where it is under the title, quieter, when the event says. In a list of one day the
 * times are a column as wide as the longest one, each on one line, so the titles line up;
 * in a list of several days, where a time carries its day, it goes under the title
 * instead, quiet, so neither is squeezed. The rows are not controls; each is marked with
 * its number (AppList). A new list's rows, and a batch's, come in (useRowsArrive).
 */
export function CalendarRows({ view }: { view: CalendarView }) {
  const dated = view.rows.some((row) => carriesDay(row.when))
  const list = useRef<HTMLUListElement>(null)
  useRowsArrive(list, listName(view))
  return (
    <ul
      ref={list}
      className={
        dated ? '' : 'grid grid-cols-[1.25rem_max-content_minmax(0,1fr)] gap-x-3 @max-[32rem]:gap-x-2.5'
      }
    >
      {view.rows.map((row) => (
        <li
          key={row.n}
          className={`${ROW} grid ${
            dated ? 'grid-cols-[1.25rem_minmax(0,1fr)] gap-x-3 @max-[32rem]:gap-x-2.5' : 'col-span-3 grid-cols-subgrid'
          } ${view.asking === row.n ? 'bg-tint' : ''}`}
          data-row={row.n}
        >
          <span className="text-end text-meta text-ink-muted tabular-nums">{row.n}</span>
          {!dated && <span className="text-meta whitespace-nowrap text-ink-muted tabular-nums">{row.when}</span>}
          <span className="flex min-w-0 flex-col gap-0.5">
            <span className="wrap-break-word text-ink">{row.title}</span>
            {dated && <span className="text-meta text-ink-muted tabular-nums">{row.when}</span>}
            {row.where && <span className="text-meta wrap-break-word text-ink-muted">{row.where}</span>}
            {view.asking === row.n && <span className="text-meta text-ink-muted">{ASKING}</span>}
          </span>
        </li>
      ))}
    </ul>
  )
}
