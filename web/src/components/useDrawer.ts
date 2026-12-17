import { createContext, useContext, useState } from 'react'
import { useLocation } from 'react-router'

export const DRAWER = { app: 'drawer' } as const
export const DrawerContext = createContext<{
  open: boolean
  toggle: (button: HTMLElement) => void
  close: (restore: boolean) => void
}>({ open: false, toggle() {}, close() {} })

export const useDrawer = () => useContext(DrawerContext)

/** Opening the launcher never changes the app or the screen sent with a message.
 * Keep its state local to this visit, including when a message opens a new chat. */
export function useAppDrawer() {
  const { key } = useLocation()
  const [trigger, setTrigger] = useState<{ button: HTMLElement; key: string } | null>(null)
  if (trigger && trigger.key !== key) setTrigger(null)
  function close(restore: boolean) {
    setTrigger(null)
    if (restore && trigger) {
      requestAnimationFrame(() => {
        const button = trigger.button
        const target = button.isConnected && !button.closest('[inert]') ? button : document.querySelector<HTMLElement>('.splash')
        target?.focus({ preventScroll: true })
      })
    }
  }
  function toggle(button: HTMLElement) {
    if (trigger) close(false)
    else setTrigger({ button, key })
  }
  return { open: !!trigger, toggle, close }
}
