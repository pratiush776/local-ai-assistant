import { useEffect, useRef, useState, type RefObject } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  APP_CLOSE_ID,
  APP_SWITCHER_ID,
  appName,
  clickView,
  failureLine,
  rowsLocked,
  type ViewClick,
} from '../core/apps'
import { MAIL_BACK_ID, mailRowId } from '../core/mail'
import { focusAfterTick } from '../core/reminders'
import type { Thread, View } from '../core/types'
import { threadQuery, useAppView, useServices, useShell } from '../services'
import type { IslandPhase } from '../theme/island'
import { handFocusTo } from '../theme/panel'
import { AppShell } from './AppShell'
import { APPS_MENU } from './AppsMenu'
import { MESSAGE_FIELD_ID } from './Composer'

/** Where the focus goes once a click is answered: an element's id, chosen by the view after it. */
type FocusAfter = string | null | ((after: View | null) => string)

/**
 * The open chat's app with its clicks, whichever app it is: a click's answer takes the
 * view's place in the chat as read; a click on an older view reads the chat again; a
 * refusal because the chat is busy changes nothing; any other failure says so in one line.
 * The app closes from its close button, from Escape while the focus is inside the island,
 * and from a press anywhere outside the island (`island`), the message box and the Apps
 * menus while the island is open or the pill; the backend closes it, and the island goes
 * when the answer says there is no view. A close goes out on the chat's newest view (the
 * island may still draw the app leaving), and while a switch of app is not answered yet,
 * after it (Shell). The button and Escape hand the focus to the message field; a press
 * outside leaves it where the press put it. A press on the message box is not outside: an
 * app is open to be looked at while you type about it. A press on an Apps menu is not
 * outside either: another app chosen there (from the chats panel, or from the menu under
 * the app's name, the same way) takes this one's place in the island, through the pill;
 * chosen from the menu under the name, the focus is back on that name once the island is
 * open again. While the island's own menu is open, Escape and a press anywhere close that
 * menu first. Another app could not be opened: the island says so in its line.
 */
export function ChatApp({
  threadId,
  view,
  running,
  island,
  phase,
}: {
  threadId: string
  /** The view the island draws. */
  view: View
  running: boolean
  island: RefObject<HTMLElement | null>
  phase: IslandPhase
}) {
  const { api } = useServices()
  const queryClient = useQueryClient()
  const { openApp, switching, closeAfterSwitch, appFailed } = useShell()
  const newest = useAppView(threadId).view
  // The failed click's line and the version it failed on: the line goes once the island
  // shows anything newer.
  const [failed, setFailed] = useState<{ version: number; line: string } | null>(null)
  // A close on its way: a second press is not sent again.
  const closing = useRef(false)
  // Another app was chosen from the menu under the app's name: its name takes the focus
  // once the island is open again.
  const refocus = useRef(false)
  const key = threadQuery(api, threadId).queryKey

  useEffect(() => {
    if (phase === 'open' && refocus.current) handFocusTo(APP_SWITCHER_ID)
    if (phase !== 'pill') refocus.current = false
  }, [phase])

  async function click(action: ViewClick, focus: FocusAfter, on: View = view) {
    setFailed(null)
    const outcome = await clickView(api, threadId, on, action, running)
    if (outcome.kind === 'view') {
      queryClient.setQueryData<Thread>(key, (thread) =>
        thread ? { ...thread, view: outcome.view } : thread,
      )
      const target = typeof focus === 'function' ? focus(outcome.view) : focus
      if (target !== null) handFocusTo(target)
    } else if (outcome.kind === 'reread') {
      void queryClient.invalidateQueries({ queryKey: key })
    } else if (outcome.kind === 'error') {
      setFailed({ version: on.version, line: failureLine(action.action, appName(on.app)) })
    }
  }

  async function close(focus: string | null) {
    if (closing.current) return
    closing.current = true
    try {
      if (switching === threadId) await closeAfterSwitch(threadId)
      else await click({ action: 'close' }, focus, newest ?? view)
    } finally {
      closing.current = false
    }
  }

  // The listeners below close the view drawn last.
  const latestClose = useRef(close)
  useEffect(() => {
    latestClose.current = close
  })

  // A mouse closes on its press; a finger on its tap (a click), so that scrolling the
  // conversation under the island does not close it.
  const dismissable = phase === 'open' || phase === 'pill'
  useEffect(() => {
    if (!dismissable) return
    const outside = (target: EventTarget | null) => {
      // The message box: its field, its button, anything in its form.
      const box = document.getElementById(MESSAGE_FIELD_ID)?.closest('form')
      return (
        target instanceof Node &&
        !island.current?.contains(target) &&
        !box?.contains(target) &&
        !(target instanceof Element && target.closest(`[${APPS_MENU}]`))
      )
    }
    let tapping = false
    const onPress = (event: PointerEvent) => {
      tapping = false
      if (!outside(event.target)) return
      if (event.pointerType === 'mouse') void latestClose.current(null)
      else tapping = true
    }
    const onClick = (event: MouseEvent) => {
      if (tapping && outside(event.target)) void latestClose.current(null)
      tapping = false
    }
    const onKey = (event: KeyboardEvent) => {
      // Inside the island only: Escape in the Apps menu closes the menu alone.
      if (event.key === 'Escape' && event.target instanceof Node && island.current?.contains(event.target)) {
        void latestClose.current(MESSAGE_FIELD_ID)
      }
    }
    document.addEventListener('pointerdown', onPress, true)
    document.addEventListener('click', onClick, true)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onPress, true)
      document.removeEventListener('click', onClick, true)
      document.removeEventListener('keydown', onKey)
    }
  }, [dismissable, island])

  return (
    <AppShell
      view={view}
      locked={rowsLocked(view, running)}
      failure={failed?.version === view.version ? failed.line : appFailed}
      // An email opened hands the focus to the way back; a ticked reminder leaves its tab.
      onRow={(action, n) =>
        void click({ action, row: n }, action === 'open' ? MAIL_BACK_ID : (after) => focusAfterTick(after, n))
      }
      onBack={() =>
        void click(
          { action: 'back' },
          view.app === 'mail' && view.open ? mailRowId(view.open.n) : APP_CLOSE_ID,
        )
      }
      // The focus stays on the tab, or in the search box.
      onTab={(tab) => void click({ action: 'tab', tab }, null)}
      onSearch={(query) => void click({ action: 'search', query }, null)}
      onSwitch={(app) => {
        refocus.current = true
        void openApp(app)
      }}
      onClose={() => void close(MESSAGE_FIELD_ID)}
    />
  )
}
