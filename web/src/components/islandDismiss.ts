import { useEffect, useRef, type RefObject } from 'react'
import type { IslandPhase } from '../theme/island'
import { MESSAGE_FIELD_ID } from './Composer'

/**
 * The attribute on each turn of a chat (your message and its answer, with its cards) and
 * on a source's panel: a press on one is not a press outside the island, so answering a
 * card, selecting what was said, or reading a source keeps the app in view. The room
 * between and around the turns is the page.
 */
export const TRANSCRIPT = 'data-transcript'

// A drawer trigger belongs to the Island even when it lives in the sidebar.
export const APPS_MENU = 'data-apps-menu'

/**
 * Closes the current island (`close`, with where the focus goes, `null` to leave it where it
 * is) while it is open or the pill: on Escape while the focus is inside the island (the
 * focus then goes to the message field), and on a press anywhere outside the island, the
 * message box, the chat's turns, a source's panel (`TRANSCRIPT`) and the Apps menus (the
 * focus left where the press put it). A mouse closes on its press; a finger on its tap (a
 * click), so that scrolling the conversation under the island does not close it. `close`
 * is read as it is when the island closes.
 */
export function useIslandDismiss(
  island: RefObject<HTMLElement | null>,
  phase: IslandPhase,
  close: (focus: string | null) => void,
): void {
  const latestClose = useRef(close)
  useEffect(() => {
    latestClose.current = close
  })

  const dismissable = phase === 'open' || phase === 'pill'
  useEffect(() => {
    if (!dismissable) return
    const outside = (target: EventTarget | null) => {
      // Moving directly to another day detail replaces the selection on
      // click. Starting a close on pointerdown makes the old panel flash.
      if (island.current?.closest('[data-day]') && target instanceof Element && target.closest('[data-day-detail]')) return false
      // The message box: its field, its button, anything in its form.
      const box = document.getElementById(MESSAGE_FIELD_ID)?.closest('form')
      return (
        target instanceof Node &&
        !island.current?.contains(target) &&
        !box?.contains(target) &&
        !(target instanceof Element && target.closest(`[${APPS_MENU}], [${TRANSCRIPT}], [data-island-dialog]`))
      )
    }
    let tapping = false
    const onPress = (event: PointerEvent) => {
      tapping = false
      if (!outside(event.target)) return
      if (event.pointerType === 'mouse') latestClose.current(null)
      else tapping = true
    }
    const onClick = (event: MouseEvent) => {
      if (tapping && outside(event.target)) latestClose.current(null)
      tapping = false
    }
    const onCancel = () => { tapping = false }
    const onKey = (event: KeyboardEvent) => {
      // Inside the island only: Escape in the Apps menu closes the menu alone.
      if (event.key === 'Escape' && !event.defaultPrevented && !event.isComposing &&
          event.target instanceof Node && island.current?.contains(event.target)) {
        latestClose.current(MESSAGE_FIELD_ID)
      }
    }
    document.addEventListener('pointerdown', onPress, true)
    document.addEventListener('pointercancel', onCancel, true)
    document.addEventListener('click', onClick, true)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onPress, true)
      document.removeEventListener('pointercancel', onCancel, true)
      document.removeEventListener('click', onClick, true)
      document.removeEventListener('keydown', onKey)
    }
  }, [dismissable, island])
}
