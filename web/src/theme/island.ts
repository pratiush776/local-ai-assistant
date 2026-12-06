import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'

/**
 * Where the island is in its morph: `closed` (not drawn; Splash at home), `home` (drawn
 * for one frame as Splash, at Splash's place, so the growing starts from there), `open`
 * (growing, or grown), `closing` (folding back into Splash on its way home).
 */
export type IslandPhase = 'closed' | 'home' | 'open' | 'closing'

/** Splash's body, in rem: the size of the island at home. */
const SPLASH_REM = 2.1

/**
 * The phase when the island is asked to open or close in `phase`. Opening starts from
 * Splash at home, or turns a closing island back from where it is; closing folds an open
 * (or still growing) island back home.
 */
export function phaseFor(phase: IslandPhase, open: boolean): IslandPhase {
  if (open) return phase === 'closed' || phase === 'home' ? 'home' : 'open'
  return phase === 'closed' || phase === 'home' ? 'closed' : 'closing'
}

/**
 * The phase once the chat's view, or whether the chat was read since you arrived in it,
 * changes. Until that read, and on the read itself, the island is drawn as it is: arriving
 * in a chat never plays the morph.
 */
export function nextPhase(
  phase: IslandPhase,
  was: { open: boolean; loaded: boolean },
  open: boolean,
): IslandPhase {
  return was.loaded ? phaseFor(phase, open) : open ? 'open' : 'closed'
}

/**
 * The island's morph, as `open` changes: one surface that is Splash at home and the island
 * at the top centre. Opening, the island is drawn for one frame exactly where Splash is
 * (`splash`, its body), as Splash (its paper, its eyes) and in Splash's place; then it
 * rises and grows into the island while the eyes give way to the app. Closing is the same
 * way back, and Splash takes its place again once it is home. Both are transitions of the
 * island's transform and clip (index.css), so a change of mind turns them back from where
 * they are. `loaded`: the chat was read since you arrived (see `nextPhase`). `island` is
 * for the island's section.
 */
export function useIslandPhase(
  open: boolean,
  loaded: boolean,
  splash: RefObject<HTMLElement | null>,
): { phase: IslandPhase; island: RefObject<HTMLElement | null> } {
  const island = useRef<HTMLElement>(null)
  const [phase, setPhase] = useState<IslandPhase>(open ? 'open' : 'closed')
  const [was, setWas] = useState({ open, loaded })
  if (open !== was.open || loaded !== was.loaded) {
    setWas({ open, loaded })
    setPhase(nextPhase(phase, was, open))
  }

  // At home, and on the way home, the island is moved onto Splash; open, it is in its place.
  useLayoutEffect(() => {
    const section = island.current
    if (!section) return
    const body = splash.current
    const homeward = phase === 'home' || phase === 'closing'
    section.style.transform = homeward && body ? towardSplash(section, body) : ''
    // The island's eyes start where Splash's look, and turn to the centre as it rises.
    const eyes = section.querySelector<HTMLElement>('.island-eyes')
    const looking = body?.querySelector<HTMLElement>('.splash-eyes')?.style.transform ?? ''
    if (eyes) eyes.style.transform = phase === 'home' ? looking : ''
    if (phase !== 'home') return
    // Reading the layout settles home as the start, where the island looks just as Splash
    // did; it grows from there on the next frame.
    void section.offsetWidth
    const frame = requestAnimationFrame(() => setPhase('open'))
    return () => cancelAnimationFrame(frame)
  }, [phase, splash])

  useEffect(() => {
    if (phase !== 'closing') return
    const section = island.current
    let current = true
    void (section ? afterMorph(section) : Promise.resolve()).then(() => {
      if (current) setPhase('closed')
    })
    return () => {
      current = false
    }
  }, [phase])

  return { phase, island }
}

/**
 * Keeps the island's shown height (`--island-h` on its section, which its clip reads) at
 * the height of its content (`content`), which CSS holds between the floor and the cap.
 * The first height is drawn at once; every later change is a transition of the clip
 * (index.css), so it eases and never snaps, while the section's own height stays the cap.
 */
export function useIslandHeight(
  island: RefObject<HTMLElement | null>,
  content: RefObject<HTMLElement | null>,
): void {
  useLayoutEffect(() => {
    const section = island.current
    const box = content.current
    const face = section?.querySelector<HTMLElement>('.island-face')
    if (!section || !box || !face) return
    // Whole pixels, the same on every write: an unchanged height is no change of style.
    const write = () => section.style.setProperty('--island-h', `${box.offsetHeight}px`)
    for (const layer of [section, face]) layer.style.transition = 'none'
    write()
    // Reading the clip settles the first height with no transition; then the rules' own.
    for (const layer of [section, face]) void getComputedStyle(layer).clipPath
    for (const layer of [section, face]) layer.style.transition = ''
    const observer = new ResizeObserver(write)
    observer.observe(box)
    return () => observer.disconnect()
  }, [island, content])
}

/**
 * Whether the island has grown: it is open and its opening morph is over (at once when it
 * was drawn open on arriving). From then on a change of its height takes the shorter
 * `island-fit` motion instead of the opening's.
 */
export function useGrown(island: RefObject<HTMLElement | null>, phase: IslandPhase): boolean {
  const [grown, setGrown] = useState(phase === 'open')
  if (grown && phase !== 'open') setGrown(false)

  useEffect(() => {
    if (phase !== 'open') return
    const section = island.current
    let current = true
    void (section ? afterMorph(section) : Promise.resolve()).then(() => {
      if (current) setGrown(true)
    })
    return () => {
      current = false
    }
  }, [island, phase])

  return grown
}

/**
 * The transform that puts the island's top centre, where it is Splash-sized while closed,
 * on Splash's body, at its size: from where the island is laid out, which its own
 * transform does not change.
 */
function towardSplash(section: HTMLElement, body: HTMLElement): string {
  const wrap = section.offsetParent?.getBoundingClientRect()
  if (!wrap) return ''
  const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
  const splash = body.getBoundingClientRect()
  const x = splash.left + splash.width / 2 - (wrap.left + section.offsetLeft + section.offsetWidth / 2)
  const y = splash.top + splash.height / 2 - (wrap.top + section.offsetTop + (SPLASH_REM * rem) / 2)
  return `translate(${x}px, ${y}px) scale(${splash.width / (SPLASH_REM * rem)})`
}

/**
 * Resolves once the morph's transitions running now (the island's own, its face's, its
 * content's and its eyes'; not those of the app's buttons) have ended or were called off.
 */
async function afterMorph(section: HTMLElement): Promise<void> {
  const layers = [section, ...section.querySelectorAll('.island-face, .island-content, .island-eyes')]
  // Asking for the animations brings the style up to date first, so the transitions the
  // phase just started are among them.
  const moving = layers.flatMap((layer) => layer.getAnimations()).filter((a) => a instanceof CSSTransition)
  await Promise.allSettled(moving.map((animation) => animation.finished))
}
