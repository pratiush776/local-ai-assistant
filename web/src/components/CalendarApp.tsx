import { useRef } from 'react'
import { carriesDay } from '../core/time'
import type { CalendarRow } from '../core/types'
import { useRowsArrive } from '../theme/motion'
import { WaitingLine } from './AppList'
import type { RowWait } from './AppShell'

const ROW =
  'min-h-12 content-center items-baseline border-t border-rule px-5 py-2.5 text-row leading-[1.4] @max-[32rem]:px-3.5 @max-[32rem]:py-3'

/**
 * The events of the list. Each row: its position (quiet), then its time and its title,
 * with where it is under the title, quieter, when the event says, and, for an invitation,
 * who invited, as quiet (a long address wraps). In a list of one day the times are a
 * column as wide as the longest one, each on one line, so the titles line up; in a list
 * of several days, where a time carries its day, it goes under the title instead, quiet,
 * so neither is squeezed. The rows are not controls; each is marked with its position
 * (AppList), and one a waiting question is about says so. A new list's rows, and a
 * batch's, come in (useRowsArrive); `name` is the list's.
 */
export function CalendarRows({ rows, name, wait }: { rows: CalendarRow[]; name: string; wait: RowWait }) {
  const dated = rows.some((row) => carriesDay(row.when))
  const list = useRef<HTMLUListElement>(null)
  useRowsArrive(list, name)
  return (
    <ul
      ref={list}
      className={
        dated ? '' : 'grid grid-cols-[1.25rem_max-content_minmax(0,1fr)] gap-x-3 @max-[32rem]:gap-x-2.5'
      }
    >
      {rows.map((row) => {
        const waiting = wait(row.ref)
        return (
          <li
            key={row.ref.id}
            className={`${ROW} grid ${
              dated ? 'grid-cols-[1.25rem_minmax(0,1fr)] gap-x-3 @max-[32rem]:gap-x-2.5' : 'col-span-3 grid-cols-subgrid'
            } ${waiting ? 'bg-tint' : ''}`}
            data-row={row.pos}
          >
            <span className="text-end text-meta text-ink-muted tabular-nums">{row.pos}</span>
            {!dated && <span className="text-meta whitespace-nowrap text-ink-muted tabular-nums">{row.when}</span>}
            <span className="flex min-w-0 flex-col gap-0.5">
              <span className="wrap-break-word text-ink">{row.title}</span>
              {dated && <span className="text-meta text-ink-muted tabular-nums">{row.when}</span>}
              {row.where && <span className="text-meta wrap-break-word text-ink-muted">{row.where}</span>}
              {row.invited_by && (
                <span className="text-meta wrap-break-word text-ink-muted">{`Invited by ${row.invited_by}`}</span>
              )}
              {waiting && <WaitingLine onGoTo={waiting.onGoTo} />}
            </span>
          </li>
        )
      })}
    </ul>
  )
}
