import { useEffect, useState, type RefObject } from 'react'
import { afterTransitions } from './motion'

/**
 * Where the island is in its morph: `closed` (Splash at home), `travel` (Splash on its way
 * to the top centre), `open`, `closing` (folding back into the pill, Splash still away).
 */
export type IslandPhase = 'closed' | 'travel' | 'open' | 'closing'

/**
 * The phase when the island is asked to open or close in `phase`. Opening starts with
 * Splash's travel, or turns a closing island back; closing folds an open island, or sends
 * Splash home from its travel.
 */
export function phaseFor(phase: IslandPhase, open: boolean): IslandPhase {
  if (open) return phase === 'open' || phase === 'closing' ? 'open' : 'travel'
  return phase === 'open' || phase === 'closing' ? 'closing' : 'closed'
}

/** The phase once the transitions of `phase` have ended: the next step of the morph. */
export function phaseAfter(phase: IslandPhase): IslandPhase {
  return phase === 'travel' ? 'open' : phase === 'closing' ? 'closed' : phase
}

/**
 * The island's morph, as `open` changes. Opening: Splash travels to the top centre, then
 * the island grows from a pill there, with droplets once (`burst` counts the openings).
 * Closing: the island folds back into the pill, then Splash travels home. Each step waits
 * for the transitions of the one before (instant where motion is reduced). Until the chat
 * is read (`loaded`), and on the read itself, the island is drawn as it is, with no morph.
 */
export function useIslandPhase(
  open: boolean,
  loaded: boolean,
  splash: RefObject<HTMLElement | null>,
  island: RefObject<HTMLElement | null>,
): { phase: IslandPhase; burst: number } {
  const [phase, setPhase] = useState<IslandPhase>(open ? 'open' : 'closed')
  const [burst, setBurst] = useState(0)
  const [was, setWas] = useState({ open, loaded })
  if (open !== was.open || loaded !== was.loaded) {
    setWas({ open, loaded })
    setPhase(was.loaded ? phaseFor(phase, open) : open ? 'open' : 'closed')
  }

  useEffect(() => {
    if (phaseAfter(phase) === phase) return
    const moving = phase === 'travel' ? splash.current : island.current
    let current = true
    void (moving ? afterTransitions(moving) : Promise.resolve()).then(() => {
      if (!current) return
      setPhase(phaseAfter(phase))
      if (phase === 'travel') setBurst((count) => count + 1)
    })
    return () => {
      current = false
    }
  }, [phase, splash, island])

  return { phase, burst }
}
