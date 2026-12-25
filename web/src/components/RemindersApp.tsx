import { useContext, useState } from 'react'
import type { ChangeOutcome } from '../core/hand'
import {
  DELETE_REMINDER_QUESTION,
  reminderDeleteId,
  reminderEditId,
  type ReminderFields,
} from '../core/reminders'
import type { ReminderRow, Ref, Status } from '../core/types'
import { IslandCheer } from '../theme/island'
import { WaitingLine } from './AppList'
import type { RowWait } from './AppShell'
import { ReminderEdit } from './ReminderEdit'
import { ROW_CONTROLS_WIDTH, RowConfirm, RowControls } from './RowControls'
import { useRowModes, type RowMode } from './rowModes'
import { RowTick, StruckText } from './TickMark'
import { useTicks } from './useTicks'

/** Share the page's status query, including the pause during media work. */
export function ReminderAlerts({ data }: { data: Status | undefined }) {
  let line = 'Mac alert status unavailable.'
  if (data?.reminder_alerts === false) line = 'Mac alerts are off. Reminders stay in this list.'
  if (data?.reminder_alerts === true) {
    line = data.away ? 'Mac alerts are paused during media work.' : 'Timed reminders use Mac notifications while Splash runs.'
  }
  return <p className="shrink-0 px-5 text-meta text-ink-muted @max-[32rem]:px-3.5">{line}</p>
}

/** The line of the Today list once the person has ticked it empty. */
const FINISHED = 'All done for today.'

/**
 * The reminders of the list. Each row: its position (quiet), a round tick, the text, and
 * when it is due, at the right while the two fit on one line and under the text when they
 * do not. An overdue reminder says so in words, its time at weight 600, in the same muted
 * ink: no colour of its own. A done row has its tick filled and its text struck through
 * and quieter. Each row is marked with its position (AppList), but a row leaving.
 *
 * The tick marks the reminder done (or, ticked already, not done) at once: there is no
 * question first. It gives under the press, and the row shows the tick before the backend
 * answers: the disc fills, the check is drawn in and the strike is drawn along the text,
 * left to right. A tick refused or failed is drawn back out, and the row stays (the
 * island's line says why). The list is read again after the backend's answer (the
 * positions change then), but the ticked row stays in its place, ticked, 600ms from the
 * tick; then it fades and the rows under it close up. Several rows ticked one after
 * another each go their own way. A row the assistant's change marks done or not done (a
 * question about it answered yes, `changing`) is ticked the same way as it leaves. A row a
 * waiting question is about takes no tick, and says so. When ticks empty Today, the list
 * says it is all done; when the person's own tick did, Splash cheers on the island too. A
 * list opened empty only says it is empty.
 *
 * Each row has two quiet controls at its right, named for the reminder (RowControls): Edit
 * (a pencil) and Delete (a bin). Where a fine pointer has room they show under the pointer
 * or the focus, elsewhere they are always there; the keyboard reaches them on every row.
 * Edit opens the row's form in place (ReminderEdit); Delete puts its confirm in place of
 * the controls, in their width, the reminder still in sight (RowConfirm: a filled Delete
 * and a cross, named "Delete this reminder?"). One row at a time: the other rows' controls
 * are put away meanwhile, their width kept (`ROW_CONTROLS_WIDTH`), so no row moves; the
 * row's tick waits. Cancel, the cross or Escape closes it, the focus back on the control
 * that opened it; a press elsewhere keeps the reminder too, the focus where the press put
 * it. A row a waiting question is about has no controls.
 */
export function ReminderRows({
  rows: list,
  name,
  tab,
  wait,
  changing,
  onTick,
  onEdit,
}: {
  rows: ReminderRow[]
  /** The list's name (`listName`). */
  name: string
  /** The list's tab: Today's says when it is all done. */
  tab: string | null
  wait: RowWait
  /** The reminders the newest question marks done or not done, its yes given. */
  changing: Ref[]
  /** Sends the tick of `row`; true once the backend has made it. */
  onTick: (action: 'done' | 'undone', row: ReminderRow) => Promise<boolean>
  /**
   * Sends an edit or a delete of `row`, answered with how it was taken; made, or closed by
   * the answer, the island hands the focus on once the form is gone.
   */
  onEdit: (action: 'edit' | 'delete', row: ReminderRow, fields?: ReminderFields) => Promise<ChangeOutcome>
}) {
  const cheer = useContext(IslandCheer)
  // The row whose form or delete confirm is open, by its key; one at a time.
  const { open, setOpen, change, cancel } = useRowModes()
  const [finished, setFinished] = useState(false)
  const { rows, ticking, tick, place, ul } = useTicks({
    list,
    name,
    changing,
    onTick,
    onEmptied: (byHand) => {
      if (tab !== 'today') return
      setFinished(true)
      // A celebration for the person's own tick, not for the assistant's change.
      if (byHand) cheer()
    },
  })
  if (finished && list.length > 0) setFinished(false)
  // A form or a confirm whose row has left the list closes.
  if (open !== null && !rows.some((each) => each.key === open.key && !each.leaving)) setOpen(null)
  if (rows.length === 0) {
    return (
      <p
        className={`border-t border-rule px-5 py-4 text-message text-ink-muted @max-[32rem]:px-3.5 ${
          finished
            ? 'transition-[opacity,translate] duration-(--motion-base) ease-out starting:translate-y-1 starting:opacity-0'
            : ''
        }`}
      >
        {finished ? FINISHED : 'Nothing here.'}
      </p>
    )
  }
  return (
    <ul ref={ul} className={ROW_CONTROLS_WIDTH}>
      {rows.map(({ key, row, leaving: going }) => (
        <Row
          key={key}
          row={row}
          asking={going ? null : wait(row.ref)}
          waiting={ticking(key)}
          leaving={going}
          mode={open?.key === key ? open.mode : null}
          editable={open === null}
          onOpen={(mode) => setOpen({ key, mode })}
          onCancel={(mode) => cancel(row, mode)}
          onEdit={(action, fields) => change(key, () => onEdit(action, row, fields))}
          place={place(key)}
          onTick={() => tick(row)}
        />
      ))}
    </ul>
  )
}

function Row({
  row,
  asking,
  waiting,
  leaving,
  mode,
  editable,
  place,
  onTick,
  onOpen,
  onCancel,
  onEdit,
}: {
  row: ReminderRow
  /** A question waits on it (`RowWait`): it takes no tick; `null` while none does. */
  asking: ReturnType<RowWait>
  /** Its tick is out: a second press waits for it. */
  waiting: boolean
  /** It has left the list and is on its way out: not a control any more. */
  leaving: boolean
  /** Its form (`edit`) or its delete confirm (`delete`) is open in its place, or neither. */
  mode: RowMode | null
  /** No row's form or confirm is open: its controls are there. */
  editable: boolean
  place: (item: HTMLLIElement | null) => void
  onTick: () => void
  onOpen: (mode: RowMode) => void
  onCancel: (mode: RowMode) => void
  onEdit: (action: 'edit' | 'delete', fields?: ReminderFields) => Promise<ChangeOutcome>
}) {
  const locked = asking !== null
  const editing = mode !== null
  const canEdit = editable && !locked && !waiting && !leaving
  return (
    <li
      ref={place}
      inert={leaving}
      aria-hidden={leaving || undefined}
      className={`group/row grid grid-cols-[1.25rem_var(--spacing-11)_minmax(0,1fr)_var(--row-controls)] items-start gap-x-1 border-t border-rule ps-5 pe-3 py-0.5 text-row leading-[1.4] @max-[32rem]:ps-3.5 @max-[32rem]:pe-1.5 ${
        locked ? 'bg-tint' : ''
      }`}
      data-row={leaving ? undefined : row.pos}
    >
      {/* Each text sits level with the middle of the tick's 2.75rem target. A row leaving
          has no position on the list any more. */}
      <span
        className={`pt-3 text-end text-meta text-ink-muted tabular-nums transition-opacity duration-(--motion-fast) ease-out ${
          leaving ? 'opacity-0' : ''
        }`}
      >
        {row.pos}
      </span>
      <RowTick row={row} locked={locked || editing} waiting={waiting} leaving={leaving} onTick={onTick} />
      {mode === 'edit' ? (
        <ReminderEdit row={row} onChange={onEdit} onCancel={() => onCancel('edit')} />
      ) : (
        <>
          <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-0.5 pt-3 pb-2.5">
            <StruckText text={row.text} done={row.done} />
            <span
              className={`min-w-0 text-meta text-ink-muted tabular-nums ${row.overdue ? 'font-semibold' : ''}`}
            >
              {row.overdue && 'Overdue · '}
              {row.when}
            </span>
            {row.note && (
              // Quiet, under the text: it wraps, and stops at two lines with an ellipsis.
              <span className="line-clamp-2 basis-full text-meta break-words text-ink-muted">{row.note}</span>
            )}
            {row.done && <span className="sr-only">Done.</span>}
            {asking && <WaitingLine onGoTo={asking.onGoTo} className="basis-full" />}
          </div>
          {mode === 'delete' ? (
            <RowConfirm
              question={DELETE_REMINDER_QUESTION}
              id={`${reminderDeleteId(row.pos)}-question`}
              onDelete={() => onEdit('delete')}
              onKeep={() => onCancel('delete')}
              lineClassName="col-span-2 col-start-3 -mt-1.5 pb-2.5"
            />
          ) : canEdit && (
            <RowControls
              name={row.text}
              editId={reminderEditId(row.pos)}
              deleteId={reminderDeleteId(row.pos)}
              onEdit={() => onOpen('edit')}
              onDelete={() => onOpen('delete')}
            />
          )}
        </>
      )}
    </li>
  )
}
