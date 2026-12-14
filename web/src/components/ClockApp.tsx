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
 * The time, large (the display face, figures of one width, its half of the day smaller),
 * and the date under it: the page's own, turning with each minute of its clock. The Clock
 * is an app of this device, and this is all it draws. Not read out as it turns.
 */
export function ClockFace() {
  const minute = useSyncExternalStore(subscribeMinute, currentMinute, currentMinute)
  const face = clockFace(minute * MINUTE_MS)
  return (
    <div className="flex shrink-0 flex-col gap-1 px-5 pt-3 pb-5 @max-[32rem]:px-3.5 @max-[32rem]:pt-2 @max-[32rem]:pb-3.5">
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
