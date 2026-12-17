/**
 * A newly acquired track can start muted while the device connects. Wait
 * briefly for the first input. The caller rechecks the track and its request
 * afterwards. Stopping a stream ourselves does not fire the ended event.
 */
export function waitForInput(track: MediaStreamTrack, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (!track.muted || track.readyState === 'ended' || signal.aborted) return resolve()
    const done = () => {
      clearTimeout(timer)
      track.removeEventListener('unmute', done)
      track.removeEventListener('ended', done)
      signal.removeEventListener('abort', done)
      resolve()
    }
    const timer = setTimeout(done, 3000)
    track.addEventListener('unmute', done)
    track.addEventListener('ended', done)
    signal.addEventListener('abort', done)
  })
}
