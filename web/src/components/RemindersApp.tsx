import { useContext, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { keyedRows, reminderTickId, type KeyedRow } from '../core/reminders'
import type { ReminderRow, RemindersView } from '../core/types'
import { IslandCheer } from '../theme/island'
import { curve, listName, motionMs, reducedMotion, useRowsArrive } from '../theme/motion'
import { ASKING } from './AppList'
import { CheckIcon } from './Icons'

/** How long a ticked row stays on its list, ticked, before it leaves (ms). */
export const TICK_HOLD_MS = 600

/** The line of the Today list once the person has ticked it empty. */
export const FINISHED = 'All done for today.'

/** The ids of a leaving row's fade, and of the rows' move as they close up under it. */
const LEAVE = 'leave'
const CLOSE_UP = 'close-up'

/** A tick of the person's own while its click is out: the row is drawn as it will be. */
interface Tick {
  done: boolean
  /** When it was ticked (`performance.now()`). */
  at: number
  /** The backend said yes: the list it answered with draws the row from now on. */
  answered: boolean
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
function drawnRows(view: RemindersView, ticks: Record<string, Tick>, leaving: Leaving[]): Drawn[] {
  const rows: Drawn[] = keyedRows(view.rows).map(({ key, row }) => ({
    key,
    row: key in ticks ? { ...row, done: ticks[key].done } : row,
    leaving: false,
  }))
  for (const row of [...leaving].sort((a, b) => a.index - b.index)) {
    rows.splice(Math.min(row.index, rows.length), 0, { key: row.key, row: row.row, leaving: true })
  }
  return rows
}

/**
 * The reminders of the list. Each row: its number (quiet), a round tick, the text, and
 * when it is due, at the right while the two fit on one line and under the text when they
 * do not. An overdue reminder says so in words, its time at weight 600, in the same muted
 * ink: no colour of its own. A done row has its tick filled and its text struck through
 * and quieter. Each row is marked with its number (AppList), but a row leaving.
 *
 * The tick marks the reminder done (or, ticked already, not done) at once: there is no
 * question first. It gives under the press, and the row shows the tick before the backend
 * answers: the disc fills, the check is drawn in and the strike is drawn along the text,
 * left to right. A tick refused or failed is drawn back out, and the row stays (the failed
 * click's line says why). The list is listed again with the backend's answer (the numbers
 * change then), but the ticked row stays in its place, ticked, 600ms from the tick; then
 * it fades and the rows under it close up. Several rows ticked one after another each go
 * their own way. A row the assistant's change marks done or not done (a question about it
 * answered yes) is ticked the same way as it leaves. When ticks empty Today, the list
 * says it is all done; when the person's own tick did, Splash cheers on the island too. A
 * list opened empty only says it is empty.
 */
export function ReminderRows({
  view,
  locked,
  changing,
  onTick,
}: {
  view: RemindersView
  locked: boolean
  /** The newest question changes whether a reminder is done, and the yes was given. */
  changing: boolean
  /** Sends the tick of `row`; true once the backend has made it. */
  onTick: (action: 'done' | 'undone', row: ReminderRow) => Promise<boolean>
}) {
  const cheer = useContext(IslandCheer)
  const [ticks, setTicks] = useState<Record<string, Tick>>({})
  const [leaving, setLeaving] = useState<Leaving[]>([])
  // The row a question is about, kept while its change is made.
  const [asked, setAsked] = useState(
    () => keyedRows(view.rows).find(({ row }) => row.n === view.asking)?.key ?? null,
  )
  const [finished, setFinished] = useState(false)

  // A new list: a row it no longer holds that was ticked (by the person, or by the
  // assistant's change to the row its question was about) stays, ticked, in its place.
  const [seen, setSeen] = useState(view)
  if (view !== seen) {
    setSeen(view)
    const listed = keyedRows(view.rows)
    const holds = new Set(listed.map(({ key }) => key))
    const next = leaving.filter((row) => !holds.has(row.key))
    const left = { ...ticks }
    drawnRows(seen, ticks, leaving).forEach((item, index) => {
      if (item.leaving || holds.has(item.key)) return
      const tick = ticks[item.key]
      if (tick) next.push({ ...item, index, at: tick.at })
      else if (item.key === asked && changing) {
        next.push({ ...item, row: { ...item.row, done: !item.row.done }, index, at: null })
      }
      delete left[item.key]
    })
    // Once answered, the list draws the row as it is.
    for (const { key } of listed) if (left[key]?.answered) delete left[key]
    setLeaving(next)
    setTicks(left)
    const marked = listed.find(({ row }) => row.n === view.asking)?.key
    setAsked(marked ?? (asked !== null && holds.has(asked) && changing ? asked : null))
    if (view.rows.length > 0) setFinished(false)
  }

  const items = useRef(new Map<string, HTMLLIElement>())
  const timers = useRef(new Map<string, number>())
  // Where each row was drawn just before one left, so the rows under it close up from there.
  const closeFrom = useRef<Map<string, number> | null>(null)
  const latest = useRef({ view, leaving })
  const alive = useRef(true)
  useEffect(() => {
    latest.current = { view, leaving }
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
          const { view: now, leaving: rows } = latest.current
          setLeaving((all) => all.filter((row) => row.key !== key))
          if (rows.every((row) => row.key === key) && now.rows.length === 0 && now.filter.tab === 'today') {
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

  const list = useRef<HTMLUListElement>(null)
  useRowsArrive(list, listName(view))

  function tick(key: string, row: ReminderRow) {
    const done = !row.done
    setTicks((all) => ({ ...all, [key]: { done, at: performance.now(), answered: false } }))
    void onTick(done ? 'done' : 'undone', row).then((made) =>
      setTicks((all) => {
        if (!(key in all)) return all
        const { [key]: sent, ...rest } = all
        return made ? { ...rest, [key]: { ...sent, answered: true } } : rest
      }),
    )
  }

  const rows = drawnRows(view, ticks, leaving)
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
    <ul ref={list}>
      {rows.map(({ key, row, leaving: going }) => (
        <Row
          key={key}
          row={row}
          asking={!going && view.asking === row.n}
          locked={locked}
          waiting={key in ticks}
          leaving={going}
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
  locked,
  waiting,
  leaving,
  place,
  onTick,
}: {
  row: ReminderRow
  asking: boolean
  locked: boolean
  /** Its tick is out: a second press waits for it. */
  waiting: boolean
  /** It has left the list and is on its way out: not a control any more. */
  leaving: boolean
  place: (item: HTMLLIElement | null) => void
  onTick: () => void
}) {
  const off = locked || waiting || leaving
  return (
    <li
      ref={place}
      inert={leaving}
      aria-hidden={leaving || undefined}
      className={`grid grid-cols-[1.25rem_2.75rem_minmax(0,1fr)] items-start gap-x-1 border-t border-rule px-5 py-0.5 text-row leading-[1.4] @max-[32rem]:px-3.5 ${
        asking ? 'bg-tint' : ''
      }`}
      data-row={leaving ? undefined : row.n}
    >
      {/* Each text sits level with the middle of the tick's 2.75rem target. A row leaving
          has no number on the list any more. */}
      <span
        className={`pt-3 text-end text-meta text-ink-muted tabular-nums transition-opacity duration-(--motion-fast) ease-out ${
          leaving ? 'opacity-0' : ''
        }`}
      >
        {row.n}
      </span>
      <button
        type="button"
        id={leaving ? undefined : reminderTickId(row.n)}
        aria-label={`Mark "${row.text}" as ${row.done ? 'not done' : 'done'}`}
        aria-disabled={locked || undefined}
        // Excluded from the press motion of index.css while the rows wait.
        data-disabled={off ? '' : undefined}
        onClick={off ? undefined : onTick}
        className={`group flex size-11 items-center justify-center rounded-full ${
          locked ? 'cursor-default' : 'cursor-pointer'
        } ${off ? '' : 'active:scale-94'}`}
      >
        <TickMark done={row.done} hover={!off} />
      </button>
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-0.5 pt-3 pb-2.5">
        <StruckText text={row.text} done={row.done} />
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
