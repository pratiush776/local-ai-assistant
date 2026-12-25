import {
  deleteEventQuestion,
  EVENT_FIELDS,
  eventFieldId,
  eventFields,
  type EventFields,
} from '../core/calendar'
import type { ChangeOutcome } from '../core/hand'
import { DELETE_REMINDER_QUESTION, type ReminderFields } from '../core/reminders'
import { isReminder, rowControlId } from '../core/rowFocus'
import { carriesDay } from '../core/time'
import type { CalendarRow, EventRow, ReminderRow, Ref } from '../core/types'
import { WaitingLine } from './AppList'
import type { RowWait } from './AppShell'
import { ReminderEdit } from './ReminderEdit'
import { ROW_CONTROLS_WIDTH, RowConfirm, RowControls } from './RowControls'
import { RowEdit } from './RowEdit'
import { useRowModes, type RowMode } from './rowModes'
import { RowTick, StruckText } from './TickMark'
import { useTicks } from './useTicks'

const ROW =
  'group/row min-h-12 content-center items-baseline border-t border-rule ps-5 pe-3 py-2.5 text-row leading-[1.4] @max-[32rem]:ps-3.5 @max-[32rem]:pe-1.5 @max-[32rem]:py-3'

/**
 * The events and the reminders of the list, in the order of the day, with no number. An
 * event's row is its time and its title, with where it is under the title, quieter, when the
 * event says, and, for an invitation, who invited, as quiet (a long address wraps). A
 * reminder's row has its round tick before its words, the tick where an event's title
 * begins, and its note under them, two lines at most.
 *
 * In a list of one day the times lead, a column as wide as the longest one, each on one
 * line, so the titles line up; a reminder's says its time, "Any time" when it has none, or
 * "Overdue", and then its day and time stand under its words. In a list of several days,
 * where a time carries its day, the words lead and the time goes under them, quiet, so
 * neither is squeezed. Each row is marked with its position (AppList) for the assistant,
 * never drawn, and one a waiting question is about says so. A new list's rows, and a
 * batch's, come in; `name` is the list's.
 *
 * The tick is the one of Reminders (RowTick, useTicks): it shows at once, and the row, which
 * this list no longer holds once it is done, stays a moment, ticked, then fades and the rows
 * under it close up. `empty` is said once no row is drawn.
 *
 * Each row has two quiet controls at its right, named for what it is (RowControls): Edit
 * opens its form in place (an event's RowEdit: Title, Date, Start time and End time; a
 * reminder's ReminderEdit, its tick beside it, off), Delete puts its confirm in place of the
 * controls, in their width, the row still in sight (RowConfirm: a filled Delete and a cross,
 * named "Delete this event?", an invitation's naming who sent it, or "Delete this
 * reminder?"). One row at a time, whichever kind: the other rows' controls are put away
 * meanwhile, the column's width kept (`ROW_CONTROLS_WIDTH`), so no row moves. Cancel, the
 * cross or Escape closes it, the focus back on the control that opened it; a press elsewhere
 * keeps the item too, the focus where the press put it. A row a waiting question is about
 * has no controls, and its tick takes no press.
 */
export function CalendarRows({
  rows: list,
  name,
  empty,
  wait,
  changing,
  onTick,
  onReminder,
  onEvent,
}: {
  rows: CalendarRow[]
  name: string
  /** The line that says the list is empty; `null` while something else is said of it. */
  empty: string | null
  wait: RowWait
  /** The reminders the newest question marks done or not done, its yes given. */
  changing: Ref[]
  /** Sends the tick of `row`; true once the backend has made it. */
  onTick: (action: 'done' | 'undone', row: ReminderRow) => Promise<boolean>
  /**
   * Sends an edit or a delete of a reminder's row, or of an event's, answered with how it was
   * taken; made, or closed by the answer, the island hands the focus on once the form is gone.
   */
  onReminder: (action: 'edit' | 'delete', row: ReminderRow, fields?: ReminderFields) => Promise<ChangeOutcome>
  onEvent: (action: 'edit' | 'delete', row: EventRow, fields?: EventFields) => Promise<ChangeOutcome>
}) {
  // The row whose form or delete confirm is open, by its id; one at a time.
  const { open, setOpen, change, cancel } = useRowModes()
  const { rows, ticking, tick, place, ul } = useTicks({ list, name, changing, onTick })
  // A form or a confirm whose row has left the list closes.
  if (open !== null && !rows.some((each) => each.key === open.key && !each.leaving)) setOpen(null)
  if (rows.length === 0) {
    return empty !== null && <p className="border-t border-rule px-5 py-4 text-message text-ink-muted @max-[32rem]:px-3.5">{empty}</p>
  }
  // An overdue reminder is written with its day in a list of one day too.
  const dated = rows.some(({ row }) => !(isReminder(row) && row.overdue) && carriesDay(row.when))

  return (
    // In a list of one day the rows share the list's columns: its last one holds a row's
    // end padding (ROW's pe-3, narrow pe-1.5) besides the controls.
    <ul
      ref={ul}
      className={`${ROW_CONTROLS_WIDTH} ${
        dated
          ? ''
          : 'grid grid-cols-[max-content_minmax(0,1fr)_calc(var(--row-controls)+0.75rem)] gap-x-3 @max-[32rem]:grid-cols-[max-content_minmax(0,1fr)_calc(var(--row-controls)+0.375rem)] @max-[32rem]:gap-x-2.5'
      }`}
    >
      {rows.map(({ key, row, leaving }) => {
        const asking = leaving ? null : wait(row.ref)
        const mode = open?.key === key ? open.mode : null
        const late = isReminder(row) && row.overdue
        const quiet = asking === null && !leaving && !ticking(key)
        return (
          <li
            key={key}
            ref={place(key)}
            inert={leaving}
            aria-hidden={leaving || undefined}
            className={`${ROW} grid ${
              dated ? 'grid-cols-[minmax(0,1fr)_var(--row-controls)] gap-x-3' : 'col-span-3 grid-cols-subgrid'
            } ${asking ? 'bg-tint' : ''}`}
            // A row leaving has no position on the list any more.
            data-row={leaving ? undefined : row.pos}
          >
            {!dated && (
              <span className={`text-meta whitespace-nowrap text-ink-muted tabular-nums${late ? ' font-semibold' : ''}`}>
                {late ? 'Overdue' : row.when}
              </span>
            )}
            {isReminder(row) ? (
              // The tick stands level with the first line of the words, which alone give the
              // row its line; its 2.75rem target reaches out around it.
              <div className={`flex min-w-0 gap-2.5 ${mode === 'edit' ? 'col-span-2' : ''}`}>
                <span className="flex h-[1lh] shrink-0 items-center">
                  <RowTick
                    row={row}
                    locked={asking !== null || mode !== null}
                    waiting={ticking(key)}
                    leaving={leaving}
                    onTick={() => tick(row)}
                    className="-m-[0.8125rem]"
                  />
                </span>
                {mode === 'edit' ? (
                  <ReminderEdit
                    row={row}
                    onChange={(action, fields) => change(key, () => onReminder(action, row, fields))}
                    onCancel={() => cancel(row, 'edit')}
                  />
                ) : (
                  <ReminderWords row={row} dated={dated} asking={asking} />
                )}
              </div>
            ) : mode === 'edit' ? (
              <RowEdit
                label={`Edit "${row.title}"`}
                fields={EVENT_FIELDS}
                start={eventFields(row)}
                fieldId={eventFieldId}
                question={deleteEventQuestion(row)}
                onChange={(action, fields) => change(key, () => onEvent(action, row, fields))}
                onCancel={() => cancel(row, 'edit')}
              />
            ) : (
              <EventWords row={row} dated={dated} asking={asking} />
            )}
            {mode !== 'edit' && (
              <RowEnd
                row={row}
                confirming={mode === 'delete'}
                offered={open === null && quiet}
                onOpen={(next) => setOpen({ key, mode: next })}
                onDelete={() => change(key, () => (isReminder(row) ? onReminder('delete', row) : onEvent('delete', row)))}
                onKeep={() => cancel(row, 'delete')}
                lineClassName={dated ? 'col-span-2 pt-1' : 'col-span-2 col-start-2 pt-1'}
              />
            )}
          </li>
        )
      })}
    </ul>
  )
}

interface WordsProps<R> {
  row: R
  /** The list is of several days: the time, with its day, goes under the words. */
  dated: boolean
  /** A question waits on it (`RowWait`), or `null`. */
  asking: ReturnType<RowWait>
}

/** An event's title and what is said under it. */
function EventWords({ row, dated, asking }: WordsProps<EventRow>) {
  return (
    <span className="flex min-w-0 flex-col gap-0.5">
      <span className="wrap-break-word text-ink">{row.title}</span>
      {row.origin === 'demo' && <span className="text-meta text-ink-muted">Sample event</span>}
      {dated && <span className="text-meta text-ink-muted tabular-nums">{row.when}</span>}
      {row.where && <span className="text-meta wrap-break-word text-ink-muted">{row.where}</span>}
      {row.invited_by && <span className="text-meta wrap-break-word text-ink-muted">{`Invited by ${row.invited_by}`}</span>}
      {asking && <WaitingLine onGoTo={asking.onGoTo} />}
    </span>
  )
}

/** A reminder's words, when it is due where the time column does not say it, and its note. */
function ReminderWords({ row, dated, asking }: WordsProps<ReminderRow>) {
  return (
    <div className="flex min-w-0 grow flex-col gap-0.5 self-baseline">
      <StruckText text={row.text} done={row.done} />
      {(dated || row.overdue) && (
        <span className={`text-meta text-ink-muted tabular-nums ${dated && row.overdue ? 'font-semibold' : ''}`}>
          {dated && row.overdue && 'Overdue · '}
          {row.when}
        </span>
      )}
      {row.note && <span className="line-clamp-2 text-meta wrap-break-word text-ink-muted">{row.note}</span>}
      {row.done && <span className="sr-only">Done.</span>}
      {asking && <WaitingLine onGoTo={asking.onGoTo} />}
    </div>
  )
}

/** The end of a row: its two controls, the confirm of its delete in their place, or neither. */
function RowEnd({
  row,
  confirming,
  offered,
  onOpen,
  onDelete,
  onKeep,
  lineClassName,
}: {
  row: CalendarRow
  confirming: boolean
  /** Its controls are there: no row's form or confirm is open, and nothing holds the row. */
  offered: boolean
  onOpen: (mode: RowMode) => void
  onDelete: () => Promise<ChangeOutcome>
  onKeep: () => void
  /** Where the line of a refused delete goes in the row's grid. */
  lineClassName: string
}) {
  const deleteId = rowControlId(row, 'delete')
  if (confirming) {
    return (
      // In the controls' place, as they are placed.
      <RowConfirm
        question={isReminder(row) ? DELETE_REMINDER_QUESTION : deleteEventQuestion(row)}
        id={`${deleteId}-question`}
        onDelete={onDelete}
        onKeep={onKeep}
        className="-my-2.5 self-start @max-[32rem]:-my-3"
        lineClassName={lineClassName}
      />
    )
  }
  return (
    // The 2.75rem targets reach into the row's padding, so the row keeps its height. The
    // cell stays, empty, while the controls are put away: the row's text is centred with it,
    // and so does not move.
    <div className="-my-2.5 min-h-11 self-start @max-[32rem]:-my-3">
      {offered && (
        <RowControls
          name={isReminder(row) ? row.text : row.title}
          editId={rowControlId(row, 'edit')}
          deleteId={deleteId}
          onEdit={() => onOpen('edit')}
          onDelete={() => onOpen('delete')}
        />
      )}
    </div>
  )
}
