import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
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
import { loadedLine, WINDOW_PAUSE_MS, WindowReports } from '../core/lists'
import { MAIL_BACK_ID, mailRowId } from '../core/mail'
import { focusAfterTick } from '../core/reminders'
import type { Thread, View } from '../core/types'
import { threadQuery, useAppView, useServices, useShell } from '../services'
import { afterMorph, type IslandPhase } from '../theme/island'
import { handFocusTo } from '../theme/panel'
import type { ListFeed } from './AppList'
import { AppShell } from './AppShell'
import { APPS_MENU } from './AppsMenu'
import { MESSAGE_FIELD_ID } from './Composer'

/** Where the focus goes once a click is answered: an element's id, chosen by the view after it. */
type FocusAfter = string | null | ((after: View | null) => string)

/**
 * The list's next batch, by the version of the view it was asked on: on its way, waiting
 * for the turn in the chat to end (the backend was busy), or not loaded.
 */
interface Batch {
  version: number
  state: 'loading' | 'waiting' | 'failed'
}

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
 *
 * The list loads its next batch as it scrolls (`more`): one at a time; a batch that did
 * not load says so in the line and offers to try again; one refused because the chat is
 * busy is asked for again once the turn ends; a polite line says how many came. The rows
 * on the screen are reported to the backend (`WindowReports`) once the list is still and
 * the island at rest, and at once before a message is sent (`flushRef`). Both happen only
 * while the island is open on the chat's newest view.
 */
export function ChatApp({
  threadId,
  view,
  running,
  island,
  phase,
  flushRef,
}: {
  threadId: string
  /** The view the island draws. */
  view: View
  running: boolean
  island: RefObject<HTMLElement | null>
  phase: IslandPhase
  /** Set to what sends the report of the rows on the screen that waits, at once. */
  flushRef: RefObject<(() => Promise<void>) | null>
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

  // The island is open on the chat's newest view: only then does its list load or report.
  const current = phase === 'open' && newest !== null && newest.version === view.version
  const [batch, setBatch] = useState<Batch | null>(null)
  const batchNow = batch?.version === view.version ? batch.state : null
  // What the polite line last said, for the view that batch made.
  const [loaded, setLoaded] = useState<{ id: number; version: number; line: string } | null>(null)
  // A batch that waits on the turn is asked for again once the turn has ended.
  const [ran, setRan] = useState(running)
  if (ran !== running) {
    setRan(running)
    if (!running && batchNow === 'waiting') setBatch(null)
  }
  // The batch on its way, which a report waits for.
  const landing = useRef<Promise<unknown> | null>(null)
  // What the reports read, as of the latest drawing.
  const latest = useRef({ current, threadId })
  useEffect(() => {
    latest.current = { current, threadId }
  })
  // One for the life of the app, made on first use (never while drawing).
  const reportsRef = useRef<WindowReports | null>(null)
  const reports = useCallback(() => {
    reportsRef.current ??= new WindowReports({
      pause: WINDOW_PAUSE_MS,
      ready: () => latest.current.current,
      settled: async () => {
        await Promise.all([island.current ? afterMorph(island.current) : null, landing.current])
      },
      send: async (version, rows) => {
        const id = latest.current.threadId
        const result = await api.view(id, { action: 'window', ...rows }, version)
        // Reported on an older view: the chat is read again, and its newest list reported.
        if (result.kind === 'stale') void queryClient.invalidateQueries({ queryKey: threadQuery(api, id).queryKey })
        return result.kind === 'view'
      },
    })
    return reportsRef.current
  }, [api, queryClient, island])

  useEffect(() => {
    if (current) reports().poke()
  }, [current, reports])

  // Closed or gone, nothing more is reported; a message sent sends the report that waits first.
  useEffect(() => {
    const send = () => reports().flush()
    flushRef.current = send
    return () => {
      reports().stop()
      if (flushRef.current === send) flushRef.current = null
    }
  }, [flushRef, reports])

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

  /** Asks for the list's next batch. The focus stays where it is. */
  async function loadMore() {
    const on = view
    if (!current || !on.more) return
    if (batchNow === 'failed') setFailed(null)
    setBatch({ version: on.version, state: 'loading' })
    const asked = clickView(api, threadId, on, { action: 'more' }, running)
    landing.current = asked
    const outcome = await asked
    if (landing.current === asked) landing.current = null
    if (outcome.kind === 'view') {
      const next = outcome.view
      // A newer view the chat has since (a turn's, another click's) is not replaced.
      queryClient.setQueryData<Thread>(key, (thread) =>
        thread && (thread.view === null || thread.view.version <= on.version) ? { ...thread, view: next } : thread,
      )
      const count = next !== null && next.app === on.app ? next.rows.length - on.rows.length : 0
      if (next !== null && count > 0) {
        setLoaded((said) => ({ id: (said?.id ?? 0) + 1, version: next.version, line: loadedLine(on.app, count) }))
      }
      setBatch(null)
    } else if (outcome.kind === 'reread') {
      await queryClient.invalidateQueries({ queryKey: key })
      setBatch(null)
    } else if (outcome.kind === 'none') {
      setBatch({ version: on.version, state: 'waiting' })
      // Busy, yet no turn runs here as far as the page knows: reading the chat finds it.
      if (!rowsLocked(on, running)) void queryClient.invalidateQueries({ queryKey: key })
    } else {
      setBatch({ version: on.version, state: 'failed' })
      setFailed({ version: on.version, line: failureLine('more', appName(on.app)) })
    }
    reports().poke()
  }

  const feed: ListFeed = {
    batch: batchNow === null ? null : batchNow === 'failed' ? 'failed' : 'loading',
    ready: current,
    loaded: loaded?.version === view.version ? { id: loaded.id, line: loaded.line } : null,
    onMore: () => void loadMore(),
    onWindow: (version, rows) => reports().seen(version, rows),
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
      feed={feed}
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
