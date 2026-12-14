import { useSyncExternalStore } from 'react'
import { clockFace } from '../core/time'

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
 * The time as the hero, centred under the island's title: one quiet line, the weekday
 * and the date, and under it the clock face (the display face at its own size,
 * `text-clock`, figures of one width, on one line, its half of the day smaller and
 * quieter). The page's own, turning with each minute of its clock (no seconds, so
 * nothing ticks or shifts within a minute). The Clock is an app of this device, and this is all it draws;
 * the island is as high as it (`fitsContent`). Not read out as it turns.
 */
export function ClockFace() {
  const minute = useSyncExternalStore(subscribeMinute, currentMinute, currentMinute)
  const face = clockFace(minute * MINUTE_MS)
  return (
    <div className="flex shrink-0 flex-col items-center gap-1.5 px-5 pt-2 pb-3 text-center @max-[32rem]:px-3.5 @max-[32rem]:pb-2">
      <p className="text-message text-ink-muted">{face.date}</p>
      <p className="font-display text-clock whitespace-nowrap tabular-nums">
        {face.time}
        {face.period !== null && (
          <>
            {' '}
            <span className="text-[0.4em] tracking-normal text-ink-muted">{face.period}</span>
          </>
        )}
      </p>
    </div>
  )
}
