import { useSyncExternalStore } from 'react'
import { clockFace } from '../core/time'
import type { ClockRow } from '../core/types'
import { WaitingLine } from './AppList'
import type { RowWait } from './AppShell'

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
 * and the date under it: the page's own, turning with each minute of its clock. The Clock
 * is an app of this device. Not read out as it turns.
 */
export function ClockFace() {
  const minute = useSyncExternalStore(subscribeMinute, currentMinute, currentMinute)
  const face = clockFace(minute * MINUTE_MS)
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
      <p className="text-message text-ink-muted">{face.date}</p>
    </div>
  )
}

/**
 * What is still to come today: each row its position (quiet), its text, and its time at
 * the right; one a waiting question is about says so. Each is marked with its position (AppList).
 */
export function ClockRows({ rows, wait }: { rows: ClockRow[]; wait: RowWait }) {
  return (
    <ul>
      {rows.map((row) => {
        const waiting = wait(row.ref)
        return (
          <li
            key={row.ref.id}
            data-row={row.pos}
            className={`grid min-h-12 grid-cols-[1.25rem_minmax(0,1fr)] content-center items-baseline gap-x-3 border-t border-rule px-5 py-2.5 text-row leading-[1.4] @max-[32rem]:gap-x-2.5 @max-[32rem]:px-3.5 @max-[32rem]:py-3 ${
              waiting ? 'bg-tint' : ''
            }`}
          >
            <span className="text-end text-meta text-ink-muted tabular-nums">{row.pos}</span>
            {/* The time at the right while both fit on one line, under the text when not. */}
            <span className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-0.5">
              <span className="min-w-0 grow wrap-break-word text-ink">{row.text}</span>
              <span className="min-w-0 text-meta text-ink-muted tabular-nums">{row.when}</span>
              {waiting && <WaitingLine onGoTo={waiting.onGoTo} className="basis-full" />}
            </span>
          </li>
        )
      })}
    </ul>
  )
}
