import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  APP_CLOSE_ID,
  APP_SWITCHER_ID,
  appName,
  BUSY_LINE,
  clickView,
  failureLine,
  rowsLocked,
  type ClickOutcome,
  type ViewClick,
} from '../core/apps'
import { listKey, loadedLine, WINDOW_PAUSE_MS, WindowReports, type ListAsk } from '../core/lists'
import { fromKeptPage, KEPT_REREAD_MS, MAIL_BACK_ID, mailRowId } from '../core/mail'
import { changesDone, focusAfterTick, sameRow } from '../core/reminders'
import type { ReminderRow, Thread, View } from '../core/types'
import { threadQuery, useAppView, useLiveTurn, useServices, useShell } from '../services'
import { afterMorph, type IslandPhase } from '../theme/island'
import { handFocusTo } from '../theme/panel'
import type { ListFeed } from './AppList'
import { AppShell } from './AppShell'
import { APPS_MENU } from './AppsMenu'
import { MESSAGE_FIELD_ID } from './Composer'

/** Where the focus goes once a click is answered: an element's id, chosen by the view after it. */
type FocusAfter = string | null | ((after: View | null) => string)

/** A click that asks for a new list: a tab, or a search. */
type ListClick = Extract<ViewClick, { action: 'tab' } | { action: 'search' }>

const sameClick = (a: ListClick, b: ListClick) =>
  a.action === 'tab' ? b.action === 'tab' && a.tab === b.tab : b.action === 'search' && a.query === b.query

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
 * refusal because the chat is busy changes nothing (but a tick's, which says so); any other
 * failure says so in one line.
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
 * menu first. Another app could not be opened: the island says so in its line. Ticks go
 * out one after another, each on the newest list and to its row's number there, so rows
 * ticked in quick succession are each ticked.
 *
 * A tab pressed or a search made asks for a new list (`askList`), and the list waits for
 * it (AppList). The newest press wins: one made while another is on its way goes out once
 * that one is answered, on its answer, which is not drawn. A list that could not be made
 * leaves the list as it was, with the line.
 *
 * The list loads its next batch as it scrolls (`more`): one at a time; a batch that did
 * not load says so in the line and offers to try again; one refused because the chat is
 * busy is asked for again once the turn ends; a polite line says how many came. The rows
 * on the screen are reported to the backend (`WindowReports`) once the list is still and
 * the island at rest, and at once before a message is sent (`flushRef`). Both happen only
 * while the island is open on the chat's newest view and no new list is on its way, and
 * neither while a newer list is offered (the backend no longer holds the list shown: it
 * would refuse both as stale).
 *
 * A Mail list shown from a page of Gmail's the backend kept (`fromKeptPage`) may be listed
 * again behind it: the chat is read again once, `KEPT_REREAD_MS` after the list is shown,
 * and whenever a report or a batch of it is refused as stale (`readAgain`). A newer view
 * found there takes its place, its rows easing in; but where the person has scrolled the
 * list, the list stays, and the newer one is offered (`ListFeed.onNewer`) and shown from
 * its top when they ask for it.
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
  // The assistant's change to whether a reminder is done, approved: its row is ticked as it leaves.
  const changing = changesDone(useLiveTurn(threadId)?.turn.parts ?? [])
  // The failed click's line and the version it failed on: the line goes once the island
  // shows anything newer.
  const [failed, setFailed] = useState<{ version: number; line: string } | null>(null)
  // A close on its way: a second press is not sent again.
  const closing = useRef(false)
  // Another app was chosen from the menu under the app's name: its name takes the focus
  // once the island is open again.
  const refocus = useRef(false)
  const key = threadQuery(api, threadId).queryKey
  // The newest view a click can be made on: the one drawn, or a click's answer not drawn yet.
  const known = useRef(view)
  useEffect(() => {
    if (view.version >= known.current.version) known.current = view
  }, [view])
  // The ticks on their way, one after another.
  const ticking = useRef<Promise<unknown>>(Promise.resolve())

  // A new list asked for and not drawn yet; `until` is the version it was answered with,
  // as the answer reaches the drawing a moment after it comes.
  const [asking, setAsking] = useState<(ListAsk & { until: number | null }) | null>(null)
  const askingNow = asking !== null && (asking.until === null || view.version < asking.until) ? asking : null
  // The newest press not sent yet, and the one on its way.
  const wanted = useRef<ListClick | null>(null)
  const sending = useRef<ListClick | null>(null)
  const runs = useRef(0)
  // A newer view of the list, offered while the person reads further down (`on`: the
  // version it would replace).
  const [newer, setNewer] = useState<{ on: number; view: View } | null>(null)
  const newerNow = newer?.on === view.version ? newer.view : null
  // The list as listed again and taken in place of the one shown, until another list is drawn.
  const [refreshed, setRefreshed] = useState<{ version: number; list: string } | null>(null)
  const drawnRefresh = refreshed !== null && view.version >= refreshed.version
  if (drawnRefresh && refreshed.list !== listKey(view)) setRefreshed(null)
  // The list from a kept page the chat was read again for.
  const reread = useRef<string | null>(null)

  // The island is open on the chat's newest view and no new list is on its way: only then
  // does its list load or report, and neither while a newer list is offered.
  const current = phase === 'open' && newest !== null && newest.version === view.version && askingNow === null
  const reporting = current && newerNow === null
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
  // What the reports and the reread of a list read, as of the latest drawing.
  const latest = useRef({ reporting, threadId, readAgain, stale })
  useEffect(() => {
    latest.current = { reporting, threadId, readAgain, stale }
  })
  // One for the life of the app, made on first use (never while drawing).
  const reportsRef = useRef<WindowReports | null>(null)
  const reports = useCallback(() => {
    reportsRef.current ??= new WindowReports({
      pause: WINDOW_PAUSE_MS,
      ready: () => latest.current.reporting,
      settled: async () => {
        await Promise.all([island.current ? afterMorph(island.current) : null, landing.current])
      },
      send: async (version, rows) => {
        const id = latest.current.threadId
        const result = await api.view(id, { action: 'window', ...rows }, version)
        // Reported on an older view: the chat is read again (`stale`), and its newest list reported.
        if (result.kind === 'stale') void latest.current.stale()
        return result.kind === 'view'
      },
    })
    return reportsRef.current
  }, [api, island])

  useEffect(() => {
    if (reporting) reports().poke()
  }, [reporting, reports])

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

  /** Sends a click made on `on`; what came of it (`view`: the backend answered with its view). */
  async function click(action: ViewClick, focus: FocusAfter, on: View = view): Promise<ClickOutcome['kind']> {
    setFailed(null)
    const outcome = await clickView(api, threadId, on, action, running)
    if (outcome.kind === 'view') {
      if (outcome.view) known.current = outcome.view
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
    return outcome.kind
  }

  /**
   * Ticks the reminder of `row` done or not done, after any tick still on its way: on the
   * newest list, at its number there; true once it is made. A ticked reminder leaves its
   * tab: the focus goes to the row that took its number. Refused because Splash is working,
   * the line says so; on an older list, the chat is read again and nothing is said.
   */
  function tick(action: 'done' | 'undone', row: ReminderRow): Promise<boolean> {
    const sent = ticking.current.then(async () => {
      const on = known.current
      const now = on.app === 'reminders' ? sameRow(on.rows, row) : undefined
      if (!now) return false
      const made = await click({ action, row: now.n }, (after) => focusAfterTick(after, now.n), on)
      if (made === 'none') setFailed({ version: on.version, line: BUSY_LINE })
      return made === 'view'
    })
    ticking.current = sent.catch(() => false)
    return sent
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
      await stale()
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

  /**
   * Asks for the new list of a tab pressed or a search made. The newest press wins: one
   * made while another is on its way waits for that one's answer and goes out on it.
   */
  async function askList(press: ListClick) {
    const last = wanted.current ?? sending.current
    if (last !== null && sameClick(last, press)) return
    setFailed(null)
    wanted.current = press
    const tab = press.action === 'tab' ? press.tab : null
    if (sending.current !== null) {
      setAsking((now) => now && { ...now, tab })
      return
    }
    runs.current += 1
    setAsking({ run: runs.current, tab, until: null })
    let on = view
    // The newest answer, drawn once no newer press waits on it.
    let answer: View | null | undefined
    let outcome: ClickOutcome = { kind: 'none' }
    let next: ListClick | null = press
    while (next !== null) {
      wanted.current = null
      sending.current = next
      outcome = await clickView(api, threadId, on, next, running)
      sending.current = null
      // A list that could not be made changed nothing: a press that waits goes out on the same view.
      if (outcome.kind === 'error') {
        next = wanted.current
        continue
      }
      if (outcome.kind !== 'view') break
      answer = outcome.view
      if (answer === null) break
      on = answer
      next = wanted.current
    }
    // A press that waited on a refusal (a stale view, a busy chat) is dropped with it.
    wanted.current = null
    if (answer !== undefined) {
      const drawn = answer
      queryClient.setQueryData<Thread>(key, (thread) => (thread ? { ...thread, view: drawn } : thread))
    }
    if (outcome.kind === 'reread') await queryClient.invalidateQueries({ queryKey: key })
    if (outcome.kind === 'error') setFailed({ version: on.version, line: failureLine(press.action, appName(on.app)) })
    const until = answer ? answer.version : null
    setAsking((now) => (now === null || until === null ? null : { ...now, until }))
  }

  /** Takes `fresh`, the list listed again, in place of the one shown: from its top, its rows easing in. */
  function takeFresh(fresh: View) {
    queryClient.setQueryData<Thread>(key, (thread) =>
      thread && (thread.view === null || thread.view.version < fresh.version) ? { ...thread, view: fresh } : thread,
    )
    setRefreshed({ version: fresh.version, list: listKey(fresh) })
    setNewer(null)
  }

  /**
   * Reads the chat again for a newer view than the list at `version` (`list`), shown from
   * a kept page: a newer one is taken in its place, or, where the person has scrolled the
   * list and it is the same list, offered (they keep the one they read). Nothing is done
   * once `gone` says the list is no longer the one shown.
   */
  async function readAgain(version: number, list: string, gone: () => boolean = () => false) {
    let fresh: View | null
    try {
      fresh = (await api.thread(threadId)).view
    } catch {
      return // Not read: the list stays as it is.
    }
    if (gone() || fresh === null || fresh.version <= version) return
    const scrolled = (island.current?.querySelector('.island-scroll')?.scrollTop ?? 0) > 0
    const same = fresh.app === 'mail' && fresh.open === null && listKey(fresh) === list
    if (same && scrolled) setNewer({ on: version, view: fresh })
    else takeFresh(fresh)
  }

  // A Mail list from a kept page, named by the list and the page (a batch loaded or an
  // email opened and closed is the same one): the chat is read again once, a moment after
  // it is shown, and on any refusal of the list as stale (a report of its rows, its next
  // batch), so that the newer list reaches it the same way.
  const kept =
    view.app === 'mail' && view.open === null && fromKeptPage(view) ? `${listKey(view)}|${view.fetched_at}` : null
  const shownList = listKey(view)
  const shownVersion = view.version
  /** The chat's view is newer than the list shown (a report or a batch was refused as stale): read the chat again. */
  async function stale() {
    if (kept === null) {
      await queryClient.invalidateQueries({ queryKey: key })
      return
    }
    reread.current = kept
    await readAgain(shownVersion, shownList)
  }

  const rereadDue = current && kept !== null ? kept : null
  useEffect(() => {
    if (rereadDue === null || reread.current === rereadDue) return
    let gone = false
    const timer = setTimeout(() => {
      // Read already, on a refusal as stale.
      if (reread.current === rereadDue) return
      reread.current = rereadDue
      void latest.current.readAgain(shownVersion, shownList, () => gone)
    }, KEPT_REREAD_MS)
    return () => {
      gone = true
      clearTimeout(timer)
    }
  }, [rereadDue, shownList, shownVersion])

  const feed: ListFeed = {
    batch: batchNow === null ? null : batchNow === 'failed' ? 'failed' : 'loading',
    // No batch of a list a newer one is offered for: it would be refused as stale.
    ready: current && newerNow === null,
    loaded: loaded?.version === view.version ? { id: loaded.id, line: loaded.line } : null,
    onMore: () => void loadMore(),
    onWindow: (version, rows) => reports().seen(version, rows),
    asking: askingNow && { run: askingNow.run, tab: askingNow.tab },
    onNewer: newerNow && (() => takeFresh(newerNow)),
    refreshed: drawnRefresh && refreshed.list === listKey(view) ? refreshed.version : null,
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
      // An email opened hands the focus to the way back.
      onRow={(action, n) => void click({ action, row: n }, MAIL_BACK_ID)}
      onTick={tick}
      changing={changing}
      onBack={() =>
        void click(
          { action: 'back' },
          view.app === 'mail' && view.open ? mailRowId(view.open.n) : APP_CLOSE_ID,
        )
      }
      // The focus stays on the tab, or in the search box.
      onTab={(tab) => void askList({ action: 'tab', tab })}
      onSearch={(query) => void askList({ action: 'search', query })}
      onSwitch={(app) => {
        refocus.current = true
        void openApp(app)
      }}
      onClose={() => void close(MESSAGE_FIELD_ID)}
    />
  )
}
