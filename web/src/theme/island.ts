import { createContext, useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import type { Look } from '../core/looks'

/**
 * Where the island is in its morph: `closed` (not drawn; Splash at home), `home` (drawn
 * for one frame as Splash, at Splash's place, so the growing starts from there), `open`
 * (growing, or grown), `pill` (folded in its place into its own title, a pill with
 * Splash's eyes, while another app takes the open one's place), `closing` (folding back
 * into Splash on its way home).
 */
export type IslandPhase = 'closed' | 'home' | 'open' | 'pill' | 'closing'

/**
 * How long the pill holds, at least, once it has folded: long enough to read as a moment,
 * and as long as it takes to ease to the next app's title (`--motion-island-hold`).
 * Where motion is reduced there is no pill, and nothing to hold.
 */
export const PILL_HOLD_MS = 120

/** The app's title at the head of the island, which the island folds into. */
export const ISLAND_TITLE = '[data-island-title]'

/**
 * Makes Splash cheer on the island, once (Island.tsx): for a beat (`--motion-cheer`) its
 * eyes take the app's title's place, squint happily, and a few droplets kick out
 * (index.css). For a list finished by the person (Reminders, its Today ticked empty).
 * Nothing where motion is reduced, or outside an island.
 */
export const IslandCheer = createContext<() => void>(() => {})

/** A Today panel shares the island's motion without becoming an app in the chat's history. */
type IslandView = { app: string }

/** The island as drawn. */
export interface IslandState<View extends IslandView = Look> {
  phase: IslandPhase
  /**
   * The look it draws: the place's, except that the app leaving is drawn until the pill
   * has folded over it; closed or closing, the last one it drew.
   */
  shown: View | null
  /**
   * In the pill: it has folded, and draws the newest look from then on, out of sight; the
   * next app opens out of it once the pill has held its beat.
   */
  folded: boolean
  /** Opening out of the pill, not out of Splash: it has its own timing (index.css). */
  unfolding: boolean
}

/** The island as it is drawn on arriving in a place: open with its look, or closed. */
export function arrivedIsland<View extends IslandView>(view: View | null): IslandState<View> {
  return { phase: view ? 'open' : 'closed', shown: view, folded: false, unfolding: false }
}

/**
 * The island once the place's look (`view`, `null` when no app is open) changes. Opening
 * starts from Splash at home, or turns a closing island back from where it is; closing
 * folds the island home from wherever it is. Another app's look folds an open island into
 * the pill, still drawing the app that leaves; once folded it draws the newest look, and
 * it opens out of the pill once the pill has held its beat (`useIsland`). A look of the
 * same app is drawn in place.
 */
export function islandAfter<View extends IslandView>(state: IslandState<View>, view: View | null): IslandState<View> {
  const settled = { folded: false, unfolding: false }
  if (view === null) {
    const home = state.phase === 'closed' || state.phase === 'home'
    return { ...state, ...settled, phase: home ? 'closed' : 'closing' }
  }
  switch (state.phase) {
    case 'closed':
    case 'home':
      return { ...settled, phase: 'home', shown: view }
    case 'closing':
      return { ...settled, phase: 'open', shown: view }
    case 'open':
      return view.app !== state.shown?.app ? { ...state, phase: 'pill', folded: false } : { ...state, shown: view }
    case 'pill':
      return state.folded ? { ...state, shown: view } : state
  }
}

/**
 * The island's morph, as the place's look (`view`) changes (`islandAfter`): one surface
 * that is Splash at home and the island at the top centre. Arriving in a place it is drawn
 * as it is, never with the morph. Opening, the island is drawn for one frame exactly where
 * Splash is (`splash`, its body), as Splash (its paper, its eyes) and in Splash's place;
 * then it rises and grows into the island while the eyes give way to the app. Closing is
 * the same way back, and Splash takes its place again once it is home. Switching app, it
 * folds in its place into the pill, the size and place of the leaving app's title
 * (`writeTitle`), and the eyes come into its middle; once folded it draws the next app out
 * of sight, eases to that app's title, holds for at least `PILL_HOLD_MS`, then opens out of
 * the pill with it. All of these are transitions of the island's transform and clip
 * (index.css), so a change of mind turns them back from where they are. `island` is for
 * the island's section.
 */
export function useIsland<View extends IslandView>(
  view: View | null,
  splash: RefObject<HTMLElement | null>,
): IslandState<View> & { island: RefObject<HTMLElement | null> } {
  const island = useRef<HTMLElement>(null)
  const [state, setState] = useState(() => arrivedIsland(view))
  const [was, setWas] = useState(view)
  if (view !== was) {
    setWas(view)
    setState(islandAfter(state, view))
  }
  const { phase, shown, folded } = state
  // The newest look, for the moment the pill has folded.
  const latest = useRef(view)
  useEffect(() => {
    latest.current = view
  })
  // When the pill folded, for its beat.
  const foldedAt = useRef(0)

  // The title of the app drawn is the pill it would fold into: kept on the section as it
  // changes, and as the island's width does.
  useLayoutEffect(() => {
    const section = island.current
    if (!section || (phase !== 'open' && phase !== 'pill')) return
    writeTitle(section)
    const observer = new ResizeObserver(() => writeTitle(section))
    observer.observe(section)
    const title = section.querySelector(ISLAND_TITLE)
    if (title) observer.observe(title)
    return () => observer.disconnect()
  }, [phase, shown])

  // At home, and on the way home, the island is moved onto Splash; otherwise it is in its place.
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
    const frame = requestAnimationFrame(() => {
      // A Today detail mounts through a portal after the shell. Measure
      // again before starting the clip, even if ResizeObserver hasn't run.
      const content = section.querySelector<HTMLElement>('.island-content')
      if (content) writeHeight(section, content)
      setState(now => now.phase === 'home' ? { ...now, phase: 'open' } : now)
    })
    return () => cancelAnimationFrame(frame)
  }, [phase, splash])

  useEffect(() => {
    if (phase !== 'closing') return
    const section = island.current
    let current = true
    void (section ? afterMorph(section) : Promise.resolve()).then(() => {
      if (current) setState(now => now.phase === 'closing' ? { ...now, phase: 'closed' } : now)
    })
    return () => {
      current = false
    }
  }, [phase])

  // The pill folds; from then on it draws the newest look, out of sight, and eases to that
  // app's title.
  useEffect(() => {
    if (phase !== 'pill' || folded) return
    const section = island.current
    let current = true
    void (section ? afterMorph(section) : Promise.resolve()).then(() => {
      if (!current) return
      foldedAt.current = performance.now()
      setState(now => now.phase === 'pill' ? { ...now, folded: true, shown: latest.current ?? now.shown } : now)
    })
    return () => {
      current = false
    }
  }, [phase, folded])

  // It opens out of the pill once the look it draws is the newest, the pill has held its
  // beat and is at that app's title: on the next frame, so the island has measured that
  // look's height first.
  useEffect(() => {
    if (phase !== 'pill' || !folded || view === null || shown !== view) return
    const section = island.current
    let current = true
    let timer = 0
    let frame = 0
    const hold = matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : PILL_HOLD_MS
    const beat = new Promise((resolve) => {
      timer = window.setTimeout(resolve, foldedAt.current + hold - performance.now())
    })
    void Promise.all([beat, section ? afterMorph(section) : null]).then(() => {
      if (!current) return
      frame = requestAnimationFrame(() =>
        setState((now) =>
          now.phase === 'pill' ? { ...now, phase: 'open', folded: false, unfolding: true } : now,
        ),
      )
    })
    return () => {
      current = false
      clearTimeout(timer)
      cancelAnimationFrame(frame)
    }
  }, [phase, folded, view, shown])

  return { ...state, island }
}

// Hidden questions and empty portal slots have no layout yet. Retain
// the last real height until the next visible panel can be measured.
function writeHeight(section: HTMLElement, content: HTMLElement) {
  const height = content.offsetHeight
  if (height > 0) section.style.setProperty('--island-h', `${height}px`)
}

/**
 * Keeps the island's shown height (`--island-h` on its section, which its clip reads) at
 * the height of its content (`content`), which CSS holds between the floor and the cap.
 * The first height is drawn at once; every later change is a transition of the clip
 * (index.css), so it eases and never snaps, while the section's own height stays the
 * taller of the two caps (a Knowledge page may grow to the taller).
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
    const write = () => writeHeight(section, box)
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

/** The card of a question that waits, in the chat. */
export const QUESTION = '[data-question]'

/** Kept free between the island and the question card, in px. */
const QUESTION_GAP = 12

/**
 * Keeps the island off the card of the question that waits (`asked`, its id): the room above
 * that card, as the chat rests at its end, caps the island (`--island-room`, index.css).
 * `chat` is the box the chat scrolls in.
 */
export function useQuestionRoom(
  asked: string | undefined,
  island: RefObject<HTMLElement | null>,
  chat: RefObject<HTMLElement | null> | undefined,
): void {
  useLayoutEffect(() => {
    const wrap = island.current?.parentElement
    const box = chat?.current
    if (!asked || !wrap || !box) return
    const write = () => {
      // Looked up each time: the card is drawn anew once its turn is recorded.
      const card = [...box.querySelectorAll<HTMLElement>(QUESTION)].at(-1)
      if (!card) return
      // Where the card is laid out, whatever moves it while it comes in.
      let top = 0
      for (let at: Element | null = card; at instanceof HTMLElement && at !== box; at = at.offsetParent) top += at.offsetTop
      const resting = box.getBoundingClientRect().bottom - (box.scrollHeight - top)
      wrap.style.setProperty('--island-room', `${resting - wrap.getBoundingClientRect().top - QUESTION_GAP}px`)
    }
    write()
    const observer = new ResizeObserver(write)
    for (const each of [box, ...box.children]) observer.observe(each)
    return () => {
      observer.disconnect()
      wrap.style.removeProperty('--island-room')
    }
  }, [asked, island, chat])
}

/**
 * Whether the island has grown: it is open and its opening morph (out of Splash or out of
 * the pill) is over (at once when it was drawn open on arriving). From then on a change of
 * its height takes the shorter `island-fit` motion instead of the opening's.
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
  // The face and the closed clip share --splash-size. Read the unscaled
  // layout width so a press or hop can still change the starting transform.
  const size = parseFloat(getComputedStyle(body).width)
  if (!size) return ''
  const splash = body.getBoundingClientRect()
  const x = splash.left + splash.width / 2 - (wrap.left + section.offsetLeft + section.offsetWidth / 2)
  const y = splash.top + splash.height / 2 - (wrap.top + section.offsetTop + size / 2)
  return `translate(${x}px, ${y}px) scale(${splash.width / size})`
}

/** The properties `writeTitle` keeps on the island's section. */
const TITLE_PROPERTIES = ['--title-x', '--title-y', '--title-w', '--title-h', '--title-r', '--title-eyes']

/**
 * Keeps the box of the app's title at the head of the island (`ISLAND_TITLE`) on the
 * island's section, in its own box whatever its transform: `--title-x` and `--title-y`
 * (from its left and top), `--title-w`, `--title-h`, its corner `--title-r`, and
 * `--title-eyes`, the way from where Splash's eyes on it are to the title's middle. The
 * pill the island folds into is that box (index.css). With no title drawn, the section
 * has none, and the pill is the one index.css gives.
 */
function writeTitle(section: HTMLElement) {
  const title = section.querySelector<HTMLElement>(ISLAND_TITLE)
  const eyes = section.querySelector<HTMLElement>('.island-eyes')
  const box = section.getBoundingClientRect()
  if (!title || !eyes || section.offsetWidth === 0) {
    for (const name of TITLE_PROPERTIES) section.style.removeProperty(name)
    return
  }
  const scale = box.width / section.offsetWidth
  // A press dips the title with its button (`scale`, index.css): the pill is the title at
  // rest, about its middle, which the dip (about the button's middle, the title's) keeps.
  let dip = 1
  for (let node: Element | null = title; node && node !== section; node = node.parentElement) {
    const own = parseFloat(getComputedStyle(node).scale)
    if (own > 0) dip *= own
  }
  const at = title.getBoundingClientRect()
  const width = at.width / scale / dip
  const height = at.height / scale / dip
  const x = (at.left + at.width / 2 - box.left) / scale - width / 2
  const y = (at.top + at.height / 2 - box.top) / scale - height / 2
  const corner = Math.min(parseFloat(getComputedStyle(title).borderTopLeftRadius) || 0, height / 2)
  const px = (value: number) => `${Math.round(value * 100) / 100}px`
  const values = [x, y, width, height, corner].map(px)
  values.push(
    `${px(x + width / 2 - (eyes.offsetLeft + eyes.offsetWidth / 2))} ${px(y + height / 2 - (eyes.offsetTop + eyes.offsetHeight / 2))}`,
  )
  TITLE_PROPERTIES.forEach((name, index) => section.style.setProperty(name, values[index]))
}

/**
 * Resolves once the morph's transitions running now (the island's own, its face's, its
 * content's and its eyes'; not those of the app's buttons) have ended or were called off.
 */
export async function afterMorph(section: HTMLElement): Promise<void> {
  const layers = [section, ...section.querySelectorAll('.island-face, .island-content, .island-eyes')]
  // Asking for the animations brings the style up to date first, so the transitions the
  // phase just started are among them.
  const moving = layers.flatMap((layer) => layer.getAnimations()).filter((a) => a instanceof CSSTransition)
  await Promise.allSettled(moving.map((animation) => animation.finished))
}
