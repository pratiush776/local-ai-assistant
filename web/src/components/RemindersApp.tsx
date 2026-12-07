import { reminderTickId } from '../core/reminders'
import type { ReminderRow, RemindersView } from '../core/types'
import { ASKING } from './AppList'
import { CheckIcon } from './Icons'

/**
 * The reminders of the list. Each row: its number (quiet), a round tick, the text, and
 * when it is due, at the right while the two fit on one line and under the text when they
 * do not. The tick marks the reminder done (or, ticked already, not done) at once: there
 * is no question first. A done row has its tick filled and its text quieter. An overdue
 * reminder says so in words, its time at weight 600, in the same muted ink: no colour of
 * its own. Each row is marked with its number (AppList).
 */
export function ReminderRows({
  view,
  locked,
  onTick,
}: {
  view: RemindersView
  locked: boolean
  onTick: (action: 'done' | 'undone', n: number) => void
}) {
  return (
    <ul>
      {view.rows.map((row) => (
        <Row key={row.n} row={row} asking={view.asking === row.n} locked={locked} onTick={onTick} />
      ))}
    </ul>
  )
}

function Row({
  row,
  asking,
  locked,
  onTick,
}: {
  row: ReminderRow
  asking: boolean
  locked: boolean
  onTick: (action: 'done' | 'undone', n: number) => void
}) {
  return (
    <li
      className={`grid grid-cols-[1.25rem_2.75rem_minmax(0,1fr)] items-start gap-x-1 border-t border-rule px-5 py-0.5 text-row leading-[1.4] @max-[32rem]:px-3.5 ${
        asking ? 'bg-tint' : ''
      }`}
      data-row={row.n}
    >
      {/* Each text sits level with the middle of the tick's 2.75rem target. */}
      <span className="pt-3 text-end text-meta text-ink-muted tabular-nums">{row.n}</span>
      <button
        type="button"
        id={reminderTickId(row.n)}
        aria-label={`Mark "${row.text}" as ${row.done ? 'not done' : 'done'}`}
        aria-disabled={locked || undefined}
        // Excluded from the press motion of index.css while the rows wait.
        data-disabled={locked ? '' : undefined}
        onClick={locked ? undefined : () => onTick(row.done ? 'undone' : 'done', row.n)}
        className={`group flex size-11 items-center justify-center rounded-full ${
          locked ? 'cursor-default' : 'cursor-pointer'
        }`}
      >
        <span
          className={`flex size-4.5 items-center justify-center rounded-full border-[0.09375rem] ${
            row.done ? 'border-ink bg-ink text-paper' : 'border-ink-muted'
          } ${locked ? '' : 'pointer-fine:group-hover:border-ink'}`}
        >
          {row.done && <CheckIcon />}
        </span>
      </button>
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-0.5 pt-3 pb-2.5">
        <span className={`min-w-0 grow wrap-break-word ${row.done ? 'text-ink-muted' : 'text-ink'}`}>
          {row.text}
        </span>
        <span
          className={`min-w-0 text-meta text-ink-muted tabular-nums ${row.overdue ? 'font-semibold' : ''}`}
        >
          {row.overdue && 'Overdue · '}
          {row.when}
        </span>
        {row.done && <span className="sr-only">Done.</span>}
        {asking && <span className="basis-full text-meta text-ink-muted">{ASKING}</span>}
      </div>
    </li>
  )
}
