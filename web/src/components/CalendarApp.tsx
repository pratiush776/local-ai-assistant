import { useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import {
  deleteEventQuestion,
  EVENT_FIELDS,
  eventDeleteId,
  eventEditId,
  eventFieldId,
  eventFields,
  type EventFields,
} from '../core/calendar'
import type { ChangeOutcome } from '../core/hand'
import { carriesDay } from '../core/time'
import type { CalendarRow } from '../core/types'
import { useRowsArrive } from '../theme/motion'
import { handFocusBack } from '../theme/panel'
import { WaitingLine } from './AppList'
import type { RowWait } from './AppShell'
import { ROW_CONTROLS_WIDTH, RowConfirm, RowControls } from './RowControls'
import { RowEdit } from './RowEdit'

const ROW =
  'group/row min-h-12 content-center items-baseline border-t border-rule ps-5 pe-3 py-2.5 text-row leading-[1.4] @max-[32rem]:ps-3.5 @max-[32rem]:pe-1.5 @max-[32rem]:py-3'

/** What a row has open in its place: its form, or the confirm before a delete. */
type RowMode = 'edit' | 'delete'

/**
 * The events of the list, in the order of their times, with no number: each row is its
 * time and its title, with where it is under the title, quieter, when the event says,
 * and, for an invitation, who invited, as quiet (a long address wraps). In a list of one
 * day the times lead, a column as wide as the longest one, each on one line, so the titles
 * line up; in a list of several days, where a time carries its day, the title leads and
 * the time goes under it, quiet, so neither is squeezed. Each row is marked with its
 * position (AppList) for the assistant, never drawn, and one a waiting question is about
 * says so. A new list's rows, and a batch's, come in (useRowsArrive); `name` is the list's.
 *
 * Each row has two quiet controls at its right, named for the event (RowControls), as a
 * reminder's row has: Edit opens the row's form in place (RowEdit: Title, Date, Start time
 * and End time; Save, Cancel and Delete), Delete puts its confirm in place of the controls,
 * in their width, the event still in sight (RowConfirm: a filled Delete and a cross, named
 * "Delete this event?", an invitation's naming who sent it). One row at a time: the other
 * rows' controls are put away meanwhile, the column's width kept (`ROW_CONTROLS_WIDTH`), so
 * no row moves. Cancel, the cross or Escape closes it, the focus back on the control that
 * opened it; a press elsewhere keeps the event too, the focus where the press put it. A row
 * a waiting question is about has no controls.
 */
export function CalendarRows({
  rows,
  name,
  wait,
  onEdit,
}: {
  rows: CalendarRow[]
  name: string
  wait: RowWait
  /**
   * Sends an edit or a delete of `row`, answered with how it was taken; made, or closed by
   * the answer, the island hands the focus on once the form is gone.
   */
  onEdit: (action: 'edit' | 'delete', row: CalendarRow, fields?: EventFields) => Promise<ChangeOutcome>
}) {
  const dated = rows.some((row) => carriesDay(row.when))
  const list = useRef<HTMLUListElement>(null)
  useRowsArrive(list, name)
  // The row whose form or delete confirm is open, by its id; one at a time.
  const [open, setOpen] = useState<{ key: string; mode: RowMode } | null>(null)
  // A form or a confirm whose row has left the list closes.
  if (open !== null && !rows.some((row) => row.ref.id === open.key)) setOpen(null)

  async function edit(key: string, row: CalendarRow, action: 'edit' | 'delete', fields?: EventFields) {
    const outcome = await onEdit(action, row, fields)
    // The form goes at once, so the focus the island hands on finds the row drawn again.
    if (outcome.done || outcome.close) flushSync(() => setOpen((now) => (now?.key === key ? null : now)))
    return outcome
  }

  function cancel(key: string, pos: number, mode: RowMode) {
    setOpen((now) => (now?.key === key ? null : now))
    const back = mode === 'edit' ? eventEditId(pos) : eventDeleteId(pos)
    handFocusBack(back)
  }

  return (
    // In a list of one day the rows share the list's columns: its last one holds a row's
    // end padding (ROW's pe-3, narrow pe-1.5) besides the controls.
    <ul
      ref={list}
      className={`${ROW_CONTROLS_WIDTH} ${
        dated
          ? ''
          : 'grid grid-cols-[max-content_minmax(0,1fr)_calc(var(--row-controls)+0.75rem)] gap-x-3 @max-[32rem]:grid-cols-[max-content_minmax(0,1fr)_calc(var(--row-controls)+0.375rem)] @max-[32rem]:gap-x-2.5'
      }`}
    >
      {rows.map((row) => {
        const key = row.ref.id
        const waiting = wait(row.ref)
        const mode = open?.key === key ? open.mode : null
        return (
          <li
            key={key}
            className={`${ROW} grid ${
              dated ? 'grid-cols-[minmax(0,1fr)_var(--row-controls)] gap-x-3' : 'col-span-3 grid-cols-subgrid'
            } ${waiting ? 'bg-tint' : ''}`}
            data-row={row.pos}
          >
            {!dated && <span className="text-meta whitespace-nowrap text-ink-muted tabular-nums">{row.when}</span>}
            {mode === 'edit' ? (
              <RowEdit
                label={`Edit "${row.title}"`}
                fields={EVENT_FIELDS}
                start={eventFields(row)}
                fieldId={eventFieldId}
                question={deleteEventQuestion(row)}
                onChange={(action, fields) => edit(key, row, action, fields)}
                onCancel={() => cancel(key, row.pos, 'edit')}
              />
            ) : (
              <>
                <span className="flex min-w-0 flex-col gap-0.5">
                  <span className="wrap-break-word text-ink">{row.title}</span>
                  {dated && <span className="text-meta text-ink-muted tabular-nums">{row.when}</span>}
                  {row.where && <span className="text-meta wrap-break-word text-ink-muted">{row.where}</span>}
                  {row.invited_by && (
                    <span className="text-meta wrap-break-word text-ink-muted">{`Invited by ${row.invited_by}`}</span>
                  )}
                  {waiting && <WaitingLine onGoTo={waiting.onGoTo} />}
                </span>
                {mode === 'delete' ? (
                  // In the controls' place, as they are placed.
                  <RowConfirm
                    question={deleteEventQuestion(row)}
                    id={`${eventDeleteId(row.pos)}-question`}
                    onDelete={() => edit(key, row, 'delete')}
                    onKeep={() => cancel(key, row.pos, 'delete')}
                    className="-my-2.5 self-start @max-[32rem]:-my-3"
                    lineClassName={dated ? 'col-span-2 pt-1' : 'col-span-2 col-start-2 pt-1'}
                  />
                ) : (
                  // The 2.75rem targets reach into the row's padding, so the row keeps its
                  // height. The cell stays, empty, while the controls are put away: the
                  // row's text is centred with it, and so does not move.
                  <div className="-my-2.5 min-h-11 self-start @max-[32rem]:-my-3">
                    {open === null && !waiting && (
                      <RowControls
                        name={row.title}
                        editId={eventEditId(row.pos)}
                        deleteId={eventDeleteId(row.pos)}
                        onEdit={() => setOpen({ key, mode: 'edit' })}
                        onDelete={() => setOpen({ key, mode: 'delete' })}
                      />
                    )}
                  </div>
                )}
              </>
            )}
          </li>
        )
      })}
    </ul>
  )
}
