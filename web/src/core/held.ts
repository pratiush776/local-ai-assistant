/**
 * How long a wait for a turn to end goes on before it is given up.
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
