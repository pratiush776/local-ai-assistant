import { motionMs } from './motion'

/*
 * The new-chat screen's change of layout (routes/NewChat.tsx) as one motion with Splash
 * island's: its parts move from where they were seen into their places in the other layout.
 */

/**
 * How the new-chat screen is laid out: `welcome`, centred; `chat`, a chat's layout, while
 * an app is open over it.
 */
export type Layout = 'welcome' | 'chat'

/** How far the greeting, Splash beside it and the suggestions drift as they leave or come back, in rem. */
const DRIFT_REM = 1.25
/** Between the greeting, Splash beside it and the suggestions, each in turn. */
const STAGGER_MS = 40
/** The turn of the last of those three: the day, after them, leaves and comes back with the suggestions. */
const LAST_TURN = 2
/** The part of Splash island's opening over which they leave. */
const LEAVE_SHARE = 0.4
/** The part of its closing over which they come back. */
const RETURN_SHARE = 0.45

/** A part of the screen as it was seen just before the layout changed: where, and how visible. */
interface Seen {
  top: number
  opacity: number
}

/** The parts of the screen that move as its layout changes. */
export interface Parts {
  /** The message box, with Splash at home on it: one element in both layouts. */
  box: HTMLElement
  /**
   * What steps out of the way in a chat's layout, in the order it leaves and comes back:
   * the greeting, Splash beside it, the suggestions, and the day while it is drawn.
   */
  steps: HTMLElement[]
}

/** The parts as they were seen just before the layout changed, and Splash island's own visibility (0 when it is not drawn). */
export interface Before {
  box: Seen
  steps: Seen[]
  island: number
}

/** Where `element` is seen now, and how visible, part way through a move included. */
export function seen(element: Element): Seen {
  return { top: element.getBoundingClientRect().top, opacity: Number(getComputedStyle(element).opacity) }
}

/**
 * Moves the parts of the screen from where they were seen (`start`) into their places in
 * the layout it now has (`into`), as one motion with Splash island's, by transform and
 * opacity alone. The box glides over the island's opening or closing on its curve. The
 * greeting, Splash beside it and the suggestions, each in turn, leave over the first part
 * of the opening and come back over the last part of the closing, drifting a little the way
 * the box goes; one still in sight (a change of mind soon after) turns back from where it
 * is at once. Where motion is reduced nothing travels: the box fades in where it now is,
 * and the rest fades out or in. While they move `scroller` does not scroll, so the move
 * shows no scroll bar.
 */
export function relayout(into: Layout, { box, steps }: Parts, start: Before, scroller: HTMLElement): void {
  const root = getComputedStyle(document.documentElement)
  const moves: Animation[] = []
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
    const fade = { duration: motionMs('--motion-fast'), easing: 'linear' }
    moves.push(box.animate([{ opacity: 0 }, { opacity: 1 }], fade))
    steps.forEach((step, index) => {
      const from = start.steps[index] ?? seen(step)
      moves.push(step.animate([{ opacity: from.opacity }, { opacity: into === 'chat' ? 0 : 1 }], fade))
    })
  } else {
    const duration = motionMs(into === 'chat' ? '--motion-island-open' : '--motion-island-close')
    const shift = (element: Element, from: Seen) => from.top - element.getBoundingClientRect().top
    moves.push(
      box.animate([{ transform: `translateY(${shift(box, start.box)}px)` }, { transform: 'none' }], {
        duration,
        easing: root.getPropertyValue('--ease-in-out-expo'),
      }),
    )
    const drift = DRIFT_REM * parseFloat(root.fontSize) * (into === 'chat' ? 1 : -1)
    const easing = root.getPropertyValue('--ease-out')
    steps.forEach((step, index) => {
      // The day, drawn between the measure and this move, moves on from where it is.
      const from = start.steps[index] ?? seen(step)
      const there = shift(step, from)
      const turn = Math.min(index, LAST_TURN)
      if (into === 'chat') {
        const keyframes = [
          { transform: `translateY(${there}px)`, opacity: from.opacity },
          { transform: `translateY(${there + drift}px)`, opacity: 0 },
        ]
        moves.push(
          step.animate(keyframes, { duration: duration * LEAVE_SHARE, delay: turn * STAGGER_MS, easing, fill: 'backwards' }),
        )
        return
      }
      const inSight = from.opacity > 0
      const length = duration * RETURN_SHARE
      const keyframes = [
        { transform: `translateY(${inSight ? there : -drift}px)`, opacity: from.opacity },
        { transform: 'none', opacity: 1 },
      ]
      const delay = inSight ? 0 : duration - length - (LAST_TURN - turn) * STAGGER_MS
      moves.push(step.animate(keyframes, { duration: length, delay, easing, fill: 'backwards' }))
    })
  }
  scroller.style.overflowY = 'hidden'
  // A move called off for another leaves the scroller to the one that took its place.
  const done = () => {
    if ([box, ...steps].every((part) => part.getAnimations().length === 0)) scroller.style.overflowY = ''
  }
  for (const move of moves) move.finished.then(done, done)
}

/**
 * Splash island, by its outer box (`wrap`), fades in from how visible it was (`from`) as it
 * leaves Splash's home on the box, and out over the last moment of its closing, as it comes
 * back to it: on this screen Splash is not drawn at home once the island is home. Where
 * motion is reduced the island fades in its place already (index.css).
 */
export function fadeIsland(into: Layout, wrap: HTMLElement, from: number): void {
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return
  const root = getComputedStyle(document.documentElement)
  const fast = motionMs('--motion-fast')
  if (into === 'chat') {
    wrap.animate([{ opacity: from }, { opacity: 1 }], { duration: fast, easing: root.getPropertyValue('--ease-out') })
    return
  }
  const closing = motionMs('--motion-island-close')
  wrap.animate([{ opacity: from }, { opacity: from, offset: 1 - fast / closing }, { opacity: 0 }], {
    duration: closing,
    easing: 'linear',
    fill: 'forwards',
  })
}
