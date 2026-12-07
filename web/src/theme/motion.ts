import { useLayoutEffect, useRef, type RefObject } from 'react'
import type { View } from '../core/types'

/*
 * The motion of web/DESIGN.md that a component needs in code. The tokens and the reduced
 * motion rule are in src/index.css: where motion is reduced every transition is instant
 * but a few fades (Splash's, the island's, a popup's), so what waits here on any other
 * transition waits for nothing.
 */

/**
 * A small popup that opens from its button (the Apps menus, the chat menu, chat details):
 * it grows from the button as it fades in, and closes faster, fading only. The menu marks
 * its first frame (`data-starting-style`) and clears the mark a frame later; where the
 * browser draws the popup only after that, its first style (`starting:`) is the same
 * starting point, so the entrance runs either way. Where motion is reduced it fades in and
 * out and does not grow (`popup-motion` in src/index.css).
 */
export const POPUP_MOTION =
  'popup-motion origin-(--transform-origin) transition-[opacity,scale] duration-(--motion-fast) ease-out data-starting-style:scale-96 data-starting-style:opacity-0 starting:scale-96 starting:opacity-0 data-ending-style:opacity-0 data-ending-style:duration-(--motion-press)'

/** Whether the person asks for less motion. */
export const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches

/**
 * A duration token of index.css (`--motion-base`), in ms. Every script reads one through
 * here: the built page's CSS writes `520ms` as `.52s`.
 */
export function motionMs(token: string): number {
  return cssTimeMs(getComputedStyle(document.documentElement).getPropertyValue(token))
}

/** A CSS time (`520ms`, `.52s`), in ms; 0 for anything else. */
export function cssTimeMs(value: string): number {
  const time = value.trim().match(/^([\d.]+)(ms|s)$/)
  if (!time) return 0
  const number = Number(time[1])
  if (!Number.isFinite(number)) return 0
  return time[2] === 's' ? number * 1000 : number
}

/** A curve token of index.css (`--ease-out`), as an easing an animation takes. */
export function curve(token: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(token).trim() || 'ease-out'
}

/** The name of the list a view shows (its app, title, tab and search), as the island keys its scrolling part. */
export function listName(view: View): string {
  return `${view.app}|${view.title}|${view.filter.tab}|${view.filter.search}`
}

/** How many rows come in one after another, at most, and the beat between two. */
const ARRIVING_ROWS = 8
const ARRIVE_STAGGER_MS = 30

/** The list whose rows came in last (an app's tab or search), so a list come back to does not come in again. */
let arrivedList = ''

/**
 * Rows come in: once the island has grown, when a list takes the place of another (a tab,
 * a search), its first eight rows fade up a little, one after another, at 30ms apart; when
 * a batch adds rows to the list (as it scrolls), the first eight of those come in the same
 * way. Where motion is reduced they only fade in, together. Not while the island opens
 * (its app fades in with it), and not for the same list come back to (Mail's, after an
 * email): a row already seen never comes in again. `list` is the rows' list, named `name`
 * (the app, its title, tab and search); its rows are looked at each time it is drawn.
 */
export function useRowsArrive(list: RefObject<HTMLElement | null>, name: string): void {
  // The rows of this list seen so far; `null` until it is first drawn.
  const seen = useRef<WeakSet<Element> | null>(null)
  useLayoutEffect(() => {
    const element = list.current
    if (!element) return
    const rows = [...element.children]
    const known = seen.current
    let coming = rows.filter((row) => !known?.has(row))
    seen.current = known ?? new WeakSet()
    for (const row of rows) seen.current.add(row)
    if (known === null) {
      const before = arrivedList
      arrivedList = name
      if (name === before) coming = []
    }
    if (!element.closest('.island-wrap')?.hasAttribute('data-grown')) return
    const reduce = reducedMotion()
    coming.slice(0, ARRIVING_ROWS).forEach((row, index) =>
      row.animate(
        reduce
          ? [{ opacity: 0 }, { opacity: 1 }]
          : [
              { opacity: 0, transform: 'translateY(0.375rem)' },
              { opacity: 1, transform: 'none' },
            ],
        {
          id: 'arrive',
          duration: motionMs(reduce ? '--motion-fast' : '--motion-base'),
          easing: curve('--ease-out'),
          delay: reduce ? 0 : index * ARRIVE_STAGGER_MS,
          fill: 'backwards',
        },
      ),
    )
  })
}

/** Resolves once the transitions running on `element` now have ended or were called off. */
export async function afterTransitions(element: Element): Promise<void> {
  // Asking for the animations brings the element's style up to date first, so a
  // transition that a change just made is among them.
  await Promise.allSettled(element.getAnimations().map((animation) => animation.finished))
}

/**
 * Slides `element` from `shift` pixels to the side of where it now is back into its place,
 * by its own translate transition; with `fade`, it fades in as it comes.
 */
export function slideFrom(element: HTMLElement, shift: number, fade = false): void {
  const { style } = element
  style.transition = 'none'
  style.translate = `${shift}px 0`
  if (fade) style.opacity = '0'
  // Reading the style settles the start, so the transition runs from there.
  void getComputedStyle(element).translate
  style.transition = ''
  style.translate = ''
  style.opacity = ''
}
