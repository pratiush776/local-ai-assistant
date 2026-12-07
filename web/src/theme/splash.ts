import { useLayoutEffect, type RefObject } from 'react'
import { motionMs } from './motion'

/** Splash at home travels from the greeting only when it left the greeting this recently. */
const TRAVEL_FRESH_MS = 1000

/** Where Splash's body was beside the greeting as the first message left, and when. */
let leaving: { box: DOMRect; at: number } | null = null

/**
 * Splash beside the greeting (`body`, its body) is about to leave the new-chat screen with
 * the first message: the Splash drawn at home next travels there from where this one is.
 */
export function sendSplashHome(body: Element): void {
  leaving = { box: body.getBoundingClientRect(), at: performance.now() }
}

/**
 * Splash at home (`home`), as it is first drawn: when it has just left the greeting
 * (`sendSplashHome`), it travels from there, at the greeting's size, down to its home on
 * the message box (`splash` is the whole character, `body` its body), on the drawer curve.
 * Where motion is reduced it is simply there.
 */
export function useTravelHome(
  splash: RefObject<HTMLElement | null>,
  body: RefObject<HTMLElement | null>,
  home: boolean,
): void {
  useLayoutEffect(() => {
    if (!home) return
    const from = leaving
    leaving = null
    const element = splash.current
    const to = body.current?.getBoundingClientRect()
    if (!from || performance.now() - from.at > TRAVEL_FRESH_MS || !element || !to) return
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const dx = from.box.left + from.box.width / 2 - (to.left + to.width / 2)
    const dy = from.box.top + from.box.height / 2 - (to.top + to.height / 2)
    const root = getComputedStyle(document.documentElement)
    element.animate(
      [{ transform: `translate(${dx}px, ${dy}px) scale(${from.box.width / to.width})` }, { transform: 'none' }],
      {
        duration: motionMs('--motion-travel'),
        easing: root.getPropertyValue('--ease-drawer'),
      },
    )
  }, [splash, body, home])
}
