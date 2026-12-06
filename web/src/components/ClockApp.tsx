import { useState, useSyncExternalStore } from 'react'
import { clockFace } from '../core/time'
import type { ClockView } from '../core/types'

const MINUTE_MS = 60_000

/** Calls `onMinute` as each minute of the page's own clock turns. */
function subscribeMinute(onMinute: () => void): () => void {
  let timer = 0
  const next = () => {
    timer = window.setTimeout(() => {
      onMinute()
      next()
    }, MINUTE_MS - (Date.now() % MINUTE_MS))
  }
  next()
  return () => clearTimeout(timer)
}

/** The minute it is by the page's own clock, as minutes since 1970: the same all minute long. */
const currentMinute = () => Math.floor(Date.now() / MINUTE_MS)

/**
 * The time, large (the display face, figures of one width, its half of the day smaller),
 * and the date under it. It shows the time the backend wrote (`now`) and then keeps it
 * going by the page's own clock, from when this face was first drawn; a new time from the
 * backend draws a new face. Not read out as it turns.
 */
export function ClockFace({ now }: { now: string }) {
  const [received] = useState(() => Date.now())
  const minute = useSyncExternalStore(subscribeMinute, currentMinute, currentMinute)
  const face = clockFace(now, received, minute * MINUTE_MS)
  return (
    <div className="flex shrink-0 flex-col gap-1 px-5 pt-3 pb-1 @max-[32rem]:px-3.5 @max-[32rem]:pt-2">
      <p className="font-display text-display tabular-nums">
        {face.time}
        {face.period !== null && (
          <>
            {' '}
            <span className="text-[0.45em] tracking-normal">{face.period}</span>
          </>
        )}
      </p>
      {face.date !== null && <p className="text-message text-ink-muted">{face.date}</p>}
    </div>
  )
}

/** What is still to come today: each row its number (quiet), its text, and its time at the right. */
export function ClockRows({ view }: { view: ClockView }) {
  return (
    <ul>
      {view.rows.map((row) => (
        <li
          key={row.n}
          className="grid min-h-12 grid-cols-[1.25rem_minmax(0,1fr)] content-center items-baseline gap-x-3 border-t border-rule px-5 py-2.5 text-row leading-[1.4] @max-[32rem]:gap-x-2.5 @max-[32rem]:px-3.5 @max-[32rem]:py-3"
        >
          <span className="text-end text-meta text-ink-muted tabular-nums">{row.n}</span>
          {/* The time at the right while both fit on one line, under the text when not. */}
          <span className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-0.5">
            <span className="min-w-0 grow wrap-break-word text-ink">{row.text}</span>
            <span className="min-w-0 text-meta text-ink-muted tabular-nums">{row.when}</span>
          </span>
        </li>
      ))}
    </ul>
  )
}
