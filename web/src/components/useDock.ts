import { useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { afterTransitions, curve, motionMs, reducedMotion, slideFrom } from '../theme/motion'

/** What stands docked at the left of the screen: the chats panel, the first meeting's paper, or nothing. */
export type Docked = 'chats' | 'paper' | 'none'

/** The sideways shift an element is drawn at now, in pixels. */
const shiftOf = (element: HTMLElement) => parseFloat(getComputedStyle(element).translate) || 0

/**
 * The dock at the left of a wide window. When what stands there comes or goes, the screen
 * beside it (`side`) is drawn in its new place and slides there from where it was, and the
 * dock with it; one that takes another's place fades in. `drawn` is what the dock holds:
 * what goes stays in the page, out of the flow (`leaving`), until it has slid out. While
 * `wanted` is not known yet (`null`) nothing stands there, and what comes then is drawn at
 * once. Where motion is reduced everything is.
 */
export function useDock(wanted: Docked | null): {
  drawn: Docked
  leaving: boolean
  dock: RefObject<HTMLDivElement | null>
  side: RefObject<HTMLDivElement | null>
} {
  const dock = useRef<HTMLDivElement>(null)
  const side = useRef<HTMLDivElement>(null)
  const [drawn, setDrawn] = useState<Docked>(wanted ?? 'none')
  if (wanted === null ? drawn !== 'none' : wanted !== 'none' && wanted !== drawn) setDrawn(wanted ?? 'none')
  const leaving = wanted === 'none' && drawn !== 'none'

  /** What was wanted before, and whether the dock was in the page then. */
  const before = useRef({ wanted, there: drawn !== 'none' })
  useLayoutEffect(() => {
    const was = before.current
    before.current = { wanted, there: drawn !== 'none' }
    if (wanted === was.wanted || wanted === null || was.wanted === null) return
    const panel = dock.current
    const screen = side.current
    // In a narrow window nothing is docked.
    if (!panel || !screen || panel.offsetWidth === 0) return
    if (wanted !== 'none' && was.wanted !== 'none') {
      if (!reducedMotion()) {
        panel.animate([{ opacity: 0 }, { opacity: 1 }], { duration: motionMs('--motion-base'), easing: curve('--ease-out') })
      }
      return
    }
    const gap = parseFloat(getComputedStyle(panel.parentElement!).columnGap) || 0
    const room = panel.offsetWidth + gap
    const shift = (wanted === 'none' ? room : -room) + shiftOf(screen)
    if (shift !== 0) slideFrom(screen, shift)
    // A panel still sliding out turns back from where it is by its own transition.
    if (wanted !== 'none' && !was.there) slideFrom(panel, shift, true)
  }, [wanted, drawn])

  // What goes is let go once it has slid out (at once where motion is reduced).
  useLayoutEffect(() => {
    if (!leaving || !dock.current) return
    let current = true
    void afterTransitions(dock.current).then(() => {
      if (current) setDrawn('none')
    })
    return () => {
      current = false
    }
  }, [leaving])

  return { drawn, leaving, dock, side }
}
