import type { LiveTurn } from './turn'

/**
 * How long a message or a change by hand waits for the turn before it to end before it is
 * given up: a spoken message for the turn its press stopped, a typed message or a change by
 * hand for the turn whose answer already stands (a step's `early` line).
 */
export const TURN_ENDING_MS = 5000
const TURN_ENDING_POLL_MS = 50

/** True once no turn runs (`running` is false), within `TURN_ENDING_MS`. */
export async function turnEnded(running: () => boolean): Promise<boolean> {
  const until = performance.now() + TURN_ENDING_MS
  while (running()) {
    if (performance.now() > until) return false
    await new Promise((resolve) => setTimeout(resolve, TURN_ENDING_POLL_MS))
  }
  return true
}

/**
 * Sends a change made by hand in the chat whose live turn is `turn()` (`undefined`: none is
 * drawn). While that turn runs with a step's line standing as its answer (`early`), the
 * change is held until the turn ends, then sent once; a turn that goes on past
 * `TURN_ENDING_MS` gives `busy` in place of an answer, as the backend's refusal would be.
 * Any other moment sends it at once: no turn, or a turn plainly still answering, which the
 * backend refuses.
 */
export async function sendAfterAnswer<T, B>(
  turn: () => LiveTurn | undefined,
  send: () => Promise<T>,
  busy: B,
): Promise<T | B> {
  const now = turn()
  if (now === undefined || now.ended || now.early === null) return send()
  const running = () => {
    const live = turn()
    return live !== undefined && !live.ended
  }
  return (await turnEnded(running)) ? send() : busy
}
