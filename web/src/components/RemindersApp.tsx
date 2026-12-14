import { useContext, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import type { ChangeOutcome } from '../core/hand'
import {
  DELETE_REMINDER_QUESTION,
  reminderDeleteId,
  reminderEditId,
  reminderTickId,
  type ReminderFields,
} from '../core/reminders'
import type { ReminderRow, Ref } from '../core/types'
import { IslandCheer } from '../theme/island'
import { curve, motionMs, reducedMotion, useRowsArrive } from '../theme/motion'
import { handFocusBack } from '../theme/panel'
import { WaitingLine } from './AppList'
import type { RowWait } from './AppShell'
import { CheckIcon } from './Icons'
import { ReminderEdit } from './ReminderEdit'
import { ROW_CONTROLS_WIDTH, RowConfirm, RowControls } from './RowControls'

/** How long a ticked row stays on its list, ticked, before it leaves (ms). */
export const TICK_HOLD_MS = 600

/** The line of the Today list once the person has ticked it empty. */
export const FINISHED = 'All done for today.'

/** The ids of a leaving row's fade, and of the rows' move as they close up under it. */
const LEAVE = 'leave'
const CLOSE_UP = 'close-up'

/** A tick of the person's own while it is out: the row is drawn as it will be. */
interface Tick {
  done: boolean
  /** When it was ticked (`performance.now()`). */
  at: number
  /** The backend said yes: the list read again draws the row from now on. */
  answered: boolean
}

/** What a row has open in its place: its form, or the confirm before a delete. */
type RowMode = 'edit' | 'delete'

/** A row by the id it keeps while its position changes. */
interface KeyedRow {
  key: string
  row: ReminderRow
}

/** A row the list no longer holds, kept in its place, ticked, until its time is up. */
interface Leaving extends KeyedRow {
  /** Its place among the rows drawn when it left. */
  index: number
  /** When the person ticked it; `null`: the assistant's change ticked it, as it left. */
  at: number | null
}

interface Drawn extends KeyedRow {
  leaving: boolean
}

/** The rows as drawn: the list's, each as the person's tick has it, and the rows leaving in their places. */
function drawnRows(list: ReminderRow[], ticks: Record<string, Tick>, leaving: Leaving[]): Drawn[] {
  const rows: Drawn[] = list.map((row) => {
    const key = row.ref.id
    return { key, row: key in ticks ? { ...row, done: ticks[key].done } : row, leaving: false }
  })
  for (const row of [...leaving].sort((a, b) => a.index - b.index)) {
    rows.splice(Math.min(row.index, rows.length), 0, { key: row.key, row: row.row, leaving: true })
  }
  return rows
}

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
  const [open, setOpen] = useState<{ key: string; mode: RowMode } | null>(null)
  const [ticks, setTicks] = useState<Record<string, Tick>>({})
  const [leaving, setLeaving] = useState<Leaving[]>([])
  const [finished, setFinished] = useState(false)

  // A new list: a row it no longer holds that was ticked (by the person, or by the
  // assistant's change to it) stays, ticked, in its place.
  const [seen, setSeen] = useState(list)
  if (list !== seen) {
    setSeen(list)
    const holds = new Set(list.map((row) => row.ref.id))
    const next = leaving.filter((row) => !holds.has(row.key))
    const left = { ...ticks }
    drawnRows(seen, ticks, leaving).forEach((item, index) => {
      if (item.leaving || holds.has(item.key)) return
      const tick = ticks[item.key]
      if (tick) next.push({ ...item, index, at: tick.at })
      else if (changing.some((ref) => ref.id === item.key)) {
        next.push({ ...item, row: { ...item.row, done: !item.row.done }, index, at: null })
      }
      delete left[item.key]
    })
    // Once answered, the list draws the row as it is.
    for (const row of list) if (left[row.ref.id]?.answered) delete left[row.ref.id]
    setLeaving(next)
    setTicks(left)
    if (list.length > 0) setFinished(false)
  }

  const items = useRef(new Map<string, HTMLLIElement>())
  const timers = useRef(new Map<string, number>())
  // Where each row was drawn just before one left, so the rows under it close up from there.
  const closeFrom = useRef<Map<string, number> | null>(null)
  const latest = useRef({ list, tab, leaving })
  const alive = useRef(true)
  useEffect(() => {
    latest.current = { list, tab, leaving }
  })
  useEffect(() => {
    const all = timers.current
    alive.current = true
    return () => {
      alive.current = false
      for (const timer of all.values()) clearTimeout(timer)
      all.clear()
    }
  }, [])

  // A row leaving fades once its time is up; then it is gone and the rows close up.
  useEffect(() => {
    const go = (key: string) => {
      const reduce = reducedMotion()
      const fade = items.current.get(key)?.animate([{ opacity: 1 }, { opacity: 0 }], {
        id: LEAVE,
        duration: motionMs('--motion-fast'),
        easing: curve('--ease-out'),
        fill: 'forwards',
      })
      void (fade ? fade.finished : Promise.resolve()).then(
        () => {
          if (!alive.current) return
          timers.current.delete(key)
          if (!reduce) {
            closeFrom.current = new Map(
              [...items.current].map(([name, item]) => [name, item.getBoundingClientRect().top]),
            )
          }
          const { list: now, tab: nowTab, leaving: rows } = latest.current
          setLeaving((all) => all.filter((row) => row.key !== key))
          if (rows.every((row) => row.key === key) && now.length === 0 && nowTab === 'today') {
            setFinished(true)
            // A celebration for the person's own tick, not for the assistant's change.
            if (rows.some((row) => row.at !== null)) cheer()
          }
        },
        () => {},
      )
    }
    for (const row of leaving) {
      if (timers.current.has(row.key)) continue
      const wait = row.at === null ? TICK_HOLD_MS : Math.max(0, row.at + TICK_HOLD_MS - performance.now())
      timers.current.set(
        row.key,
        window.setTimeout(() => go(row.key), wait),
      )
    }
  }, [leaving, cheer])

  // The rows under a row that left move from where they were into their places.
  useLayoutEffect(() => {
    const from = closeFrom.current
    if (!from) return
    closeFrom.current = null
    for (const [key, item] of items.current) {
      const top = from.get(key)
      if (top === undefined) continue
      for (const move of item.getAnimations()) if (move.id === CLOSE_UP) move.cancel()
      const shift = top - item.getBoundingClientRect().top
      if (Math.abs(shift) < 0.5) continue
      item.animate([{ transform: `translateY(${shift}px)` }, { transform: 'none' }], {
        id: CLOSE_UP,
        duration: motionMs('--motion-base'),
        easing: curve('--ease-in-out'),
      })
    }
  }, [leaving])

  const ul = useRef<HTMLUListElement>(null)
  useRowsArrive(ul, name)

  function tick(key: string, row: ReminderRow) {
    const done = !row.done
    setTicks((all) => ({ ...all, [key]: { done, at: performance.now(), answered: false } }))
    void onTick(done ? 'done' : 'undone', row).then((made) =>
      setTicks((all) => {
        if (!(key in all)) return all
        const { [key]: sent, ...rest } = all
        if (!made) return rest
        // The list drawn has the row as the tick made it already (a list the assistant
        // showed is ticked in place; a list read again before the answer came): the tick
        // is over, and the row takes a press again.
        const drawn = latest.current.list.find((each) => each.ref.id === key)
        return drawn?.done === sent.done ? rest : { ...rest, [key]: { ...sent, answered: true } }
      }),
    )
  }

  async function edit(key: string, row: ReminderRow, action: 'edit' | 'delete', fields?: ReminderFields) {
    const outcome = await onEdit(action, row, fields)
    // The form goes at once, so the focus the island hands on finds the row drawn again.
    if (outcome.done || outcome.close) flushSync(() => setOpen((now) => (now?.key === key ? null : now)))
    return outcome
  }

  function cancel(key: string, pos: number, mode: RowMode) {
    setOpen((now) => (now?.key === key ? null : now))
    const back = mode === 'edit' ? reminderEditId(pos) : reminderDeleteId(pos)
    handFocusBack(back)
  }

  const rows = drawnRows(list, ticks, leaving)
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
          waiting={key in ticks}
          leaving={going}
          mode={open?.key === key ? open.mode : null}
          editable={open === null}
          onOpen={(mode) => setOpen({ key, mode })}
          onCancel={(mode) => cancel(key, row.pos, mode)}
          onEdit={(action, fields) => edit(key, row, action, fields)}
          place={(item) => {
            if (item) items.current.set(key, item)
            else items.current.delete(key)
          }}
          onTick={() => tick(key, row)}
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
  const off = locked || waiting || leaving || editing
  const canEdit = editable && !locked && !waiting && !leaving
  return (
    <li
      ref={place}
      inert={leaving}
      aria-hidden={leaving || undefined}
      className={`group/row grid grid-cols-[1.25rem_2.75rem_minmax(0,1fr)_var(--row-controls)] items-start gap-x-1 border-t border-rule ps-5 pe-3 py-0.5 text-row leading-[1.4] @max-[32rem]:ps-3.5 @max-[32rem]:pe-1.5 ${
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
      <button
        type="button"
        id={leaving ? undefined : reminderTickId(row.pos)}
        aria-label={`Mark "${row.text}" as ${row.done ? 'not done' : 'done'}`}
        aria-disabled={locked || editing || undefined}
        // Excluded from the press motion of index.css while the row waits.
        data-disabled={off ? '' : undefined}
        onClick={off ? undefined : onTick}
        className={`group flex size-11 items-center justify-center rounded-full ${
          locked || editing ? 'cursor-default' : 'cursor-pointer'
        } ${off ? '' : 'active:scale-94'}`}
      >
        <TickMark done={row.done} hover={!off} />
      </button>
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

/** All of it shown, and none of it, from its right edge: what a wipe left to right reveals. */
const SHOWN = '[clip-path:inset(0)]'
const HIDDEN = '[clip-path:inset(0_100%_0_0)]'
const TICK_MOTION = 'duration-(--motion-tick) ease-out'

/**
 * The round tick: a ring; ticked, a disc fills it from its middle and the check is drawn
 * in, left to right, in the island's colours. Unticked, both go back the way they came.
 */
function TickMark({ done, hover }: { done: boolean; hover: boolean }) {
  return (
    <span className="relative size-4.5">
      <span
        className={`absolute inset-0 rounded-full border-[0.09375rem] border-ink-muted ${
          hover ? 'pointer-fine:group-hover:border-ink' : ''
        }`}
      />
      <span
        data-fill=""
        className={`absolute inset-0 rounded-full bg-ink transition-[opacity,scale] ${TICK_MOTION} ${
          done ? '' : 'scale-50 opacity-0'
        }`}
      />
      <span
        data-check=""
        className={`absolute inset-0 flex items-center justify-center text-paper transition-[clip-path] ${TICK_MOTION} ${
          done ? SHOWN : HIDDEN
        }`}
      >
        <CheckIcon />
      </span>
    </span>
  )
}

/**
 * A reminder's text. Done, it is struck through and in muted ink: a copy so drawn is wiped
 * in over it from the left as the text itself is wiped away, so the strike is drawn along
 * the text and the ink quiets with it; not done again, the strike goes back to the left.
 * The copy is drawn by CSS from an attribute, so the page holds the words once.
 */
function StruckText({ text, done }: { text: string; done: boolean }) {
  return (
    <span className="min-w-0 grow grid wrap-break-word">
      <span
        className={`col-start-1 row-start-1 text-ink transition-[clip-path] ${TICK_MOTION} ${
          done ? '[clip-path:inset(0_0_0_100%)]' : SHOWN
        }`}
      >
        {text}
      </span>
      <span
        aria-hidden="true"
        data-struck={text}
        className={`col-start-1 row-start-1 text-ink-muted line-through transition-[clip-path] before:content-[attr(data-struck)] ${TICK_MOTION} ${
          done ? SHOWN : HIDDEN
        }`}
      />
    </span>
  )
}
