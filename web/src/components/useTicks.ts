import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { isReminder } from '../core/rowFocus'
import type { CalendarRow, ReminderRow, Ref } from '../core/types'
import { curve, motionMs, reducedMotion, useRowsArrive } from '../theme/motion'

/** How long a ticked row stays on its list, ticked, before it leaves (ms). */
export const TICK_HOLD_MS = 600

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

/** A row by the id it keeps while its position changes. */
interface KeyedRow<R> {
  key: string
  row: R
}

/** A row the list no longer holds, kept in its place, ticked, until its time is up. */
interface Leaving<R> extends KeyedRow<R> {
  /** Its place among the rows drawn when it left. */
  index: number
  /** When the person ticked it; `null`: the assistant's change ticked it, as it left. */
  at: number | null
}

interface Drawn<R> extends KeyedRow<R> {
  leaving: boolean
}

/** The rows as drawn: the list's, each as the person's tick has it, and the rows leaving in their places. */
function drawnRows<R extends CalendarRow>(list: R[], ticks: Record<string, Tick>, leaving: Leaving<R>[]): Drawn<R>[] {
  const rows: Drawn<R>[] = list.map((row) => {
    const key = row.ref.id
    return { key, row: key in ticks ? { ...row, done: ticks[key].done } : row, leaving: false }
  })
  for (const row of [...leaving].sort((a, b) => a.index - b.index)) {
    rows.splice(Math.min(row.index, rows.length), 0, { key: row.key, row: row.row, leaving: true })
  }
  return rows
}

/**
 * The ticks of a list's reminders (Reminders' rows, or Calendar's, where events stand among
 * them): the rows as they are drawn (`rows`), whether a row's tick is out (`ticking`), the
 * press of one (`tick`), and what the list's elements are found by (`place`, `ul`).
 *
 * A tick shows at once. Refused or failed, the row is drawn back. A row ticked that the list
 * no longer holds stays in its place, ticked, `TICK_HOLD_MS` from the tick, then fades, and
 * the rows under it close up; each row goes its own way. A reminder the assistant's change
 * marks done or not done (`changing`) leaves the same way. Rows of a new list and of a batch
 * come in (`useRowsArrive`; `name`, the list's).
 */
export function useTicks<R extends CalendarRow>({
  list,
  name,
  changing,
  onTick,
  onEmptied,
}: {
  list: R[]
  /** The list's name (`listName`). */
  name: string
  /** The reminders the newest question marks done or not done, its yes given. */
  changing: Ref[]
  /** Sends the tick of `row`; true once the backend has made it. */
  onTick: (action: 'done' | 'undone', row: ReminderRow) => Promise<boolean>
  /** The last row has left and the list is empty; `byHand`: a tick of the person's own did it. */
  onEmptied?: (byHand: boolean) => void
}) {
  const [ticks, setTicks] = useState<Record<string, Tick>>({})
  const [leaving, setLeaving] = useState<Leaving<R>[]>([])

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
      else if (isReminder(item.row) && changing.some((ref) => ref.id === item.key)) {
        next.push({ ...item, row: { ...item.row, done: !item.row.done }, index, at: null })
      }
      delete left[item.key]
    })
    // Once answered, the list draws the row as it is.
    for (const row of list) if (left[row.ref.id]?.answered) delete left[row.ref.id]
    setLeaving(next)
    setTicks(left)
  }

  const items = useRef(new Map<string, HTMLLIElement>())
  const timers = useRef(new Map<string, number>())
  // Where each row was drawn just before one left, so the rows under it close up from there.
  const closeFrom = useRef<Map<string, number> | null>(null)
  const latest = useRef({ list, leaving, onEmptied })
  const alive = useRef(true)
  useEffect(() => {
    latest.current = { list, leaving, onEmptied }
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
          const { list: now, leaving: rows, onEmptied: emptied } = latest.current
          setLeaving((all) => all.filter((row) => row.key !== key))
          if (rows.every((row) => row.key === key) && now.length === 0) emptied?.(rows.some((row) => row.at !== null))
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
  }, [leaving])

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

  function tick(row: ReminderRow) {
    const key = row.ref.id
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
        return drawn && isReminder(drawn) && drawn.done === sent.done ? rest : { ...rest, [key]: { ...sent, answered: true } }
      }),
    )
  }

  return {
    rows: drawnRows(list, ticks, leaving),
    ticking: (key: string) => key in ticks,
    tick,
    place: (key: string) => (item: HTMLLIElement | null) => {
      if (item) items.current.set(key, item)
      else items.current.delete(key)
    },
    ul,
  }
}
