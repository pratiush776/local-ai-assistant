import { useCallback, useEffect, useEffectEvent, useLayoutEffect, useRef } from 'react'
import { curve, motionMs, reducedMotion } from '../theme/motion'
import { rem } from '../theme/rem'

// Keep a single live panel. In particular, a hidden second Schedule would
// measure the wrong scroll position and register duplicate Island controls.
export function useDaySwipe(overview: boolean, blocked: boolean, flip: () => void, setBusy: (busy: boolean) => void) {
  const host = useRef<HTMLDivElement>(null)
  const panel = useRef<HTMLDivElement>(null)
  const previous = useRef(overview)
  const dragging = useRef(false)
  const onDrag = useCallback((active: boolean) => {
    dragging.current = active
    setBusy(active)
  }, [setBusy])

  useLayoutEffect(() => {
    if (previous.current === overview) return
    previous.current = overview
    if (reducedMotion()) return
    const entry = panel.current?.animate([
      { transform: `translateX(${overview ? -1.25 : 1.25}rem)`, opacity: 0.35 },
      { transform: 'none', opacity: 1 },
    ], { duration: motionMs('--motion-base'), easing: curve('--ease-out') })
    return () => entry?.cancel()
  }, [overview])

  // The listeners stay in place across a tab change so momentum from one
  // trackpad gesture can never switch the new panel straight back.
  const direction = useEffectEvent(() => blocked || dragging.current ? 0 : overview ? 1 : -1)
  const switchTab = useEffectEvent(flip)
  useEffect(() => {
    const day = host.current!
    const content = panel.current!
    const threshold = () => Math.min(day.clientWidth * 0.16, rem(4))
    function available(target: EventTarget | null) {
      if (!(target instanceof Element) || target.closest('input, textarea, select, [contenteditable], [inert]') ||
        day.closest('main')?.querySelector('[data-day-overlay]:not([hidden])') ||
        (window.visualViewport?.scale ?? 1) > 1 || window.getSelection()?.isCollapsed === false) return 0
      return direction()
    }
    function commit() {
      if (day.contains(document.activeElement)) {
        day.querySelector<HTMLElement>('[role="tab"][aria-selected="false"]')?.focus({ preventScroll: true })
      }
      switchTab()
    }

    let lastWheel = -Infinity
    let travel = 0
    let sign = 0
    let consumed = false
    let toast: HTMLElement | null = null
    function wheel(event: WheelEvent) {
      if (event.timeStamp - lastWheel > 180) {
        sign = available(event.target)
        // A trackpad burst belongs to the row it started on, even after
        // that row disappears and the pointer is above another one.
        toast = event.target instanceof Element ? event.target.closest('[data-toast]') : null
        if (toast && sign) sign = Math.sign(event.deltaX)
        travel = 0
        consumed = false
      }
      lastWheel = event.timeStamp
      const { deltaX, deltaY } = event
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.buttons || event.deltaMode ||
        Math.abs(deltaX) <= Math.abs(deltaY) * 1.5) {
        sign = 0
        return
      }
      // Keep the tail of a consumed horizontal gesture out of browser history.
      if (consumed) {
        if (event.cancelable) event.preventDefault()
        return
      }
      if (!sign || !available(event.target) || (!toast && sign !== direction()) || deltaX * sign < 0) {
        sign = 0
        return
      }
      if (event.cancelable) event.preventDefault()
      travel += deltaX * sign
      if (travel >= threshold()) {
        consumed = true
        if (toast) toast.querySelector<HTMLButtonElement>('[data-dismiss]')?.click()
        else commit()
      }
    }

    let start: { x: number; y: number; sign: number; distance: number } | undefined
    let rebound: Animation | undefined
    function reset() {
      start = undefined
      content.style.translate = ''
      rebound?.cancel()
    }
    function cancel() {
      const { translate } = content.style
      reset()
      if (translate && !reducedMotion()) rebound = content.animate([{ translate }, { translate: 'none' }],
        { duration: motionMs('--motion-fast'), easing: curve('--ease-out') })
    }
    function begin(event: TouchEvent) {
      reset()
      if (event.target instanceof Element && event.target.closest('[data-toast-stack]')) return
      const sign = available(event.target)
      if (!sign || event.touches.length !== 1) return
      const { clientX: x, clientY: y } = event.touches[0]
      // Leave the edges to the browser's history gesture.
      if (Math.min(x, innerWidth - x) < rem(1)) return
      start = { x, y, sign, distance: threshold() }
    }
    function move(event: TouchEvent) {
      if (!start) return
      if (event.touches.length !== 1 || start.sign !== available(event.target)) return cancel()
      const { clientX, clientY } = event.touches[0]
      const x = start.x - clientX
      const y = start.y - clientY
      if (Math.max(Math.abs(x), Math.abs(y)) < 8) return
      if (x * start.sign <= Math.abs(y) * 1.5) return cancel()
      if (event.cancelable) event.preventDefault()
      if (!reducedMotion()) content.style.translate = `${-start.sign * Math.min(1, Math.abs(x) / start.distance)}rem`
    }
    function end(event: TouchEvent) {
      const swipe = start
      if (!swipe || event.touches.length || swipe.sign !== available(event.target)) return cancel()
      const { clientX, clientY } = event.changedTouches[0]
      const travel = (swipe.x - clientX) * swipe.sign
      if (travel < swipe.distance || travel <= Math.abs(swipe.y - clientY) * 1.5) return cancel()
      reset()
      commit()
    }

    const listeners = new AbortController()
    const { signal } = listeners
    day.addEventListener('wheel', wheel, { passive: false, signal })
    day.addEventListener('touchstart', begin, { passive: true, signal })
    day.addEventListener('touchmove', move, { passive: false, signal })
    day.addEventListener('touchend', end, { signal })
    day.addEventListener('touchcancel', cancel, { signal })
    return () => listeners.abort()
  }, [])

  return { host, panel, onDrag }
}
