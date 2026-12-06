import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { hashKey, useQuery, useQueryClient } from '@tanstack/react-query'
import { Outlet, useMatch } from 'react-router'
import { listRefetchInterval, type SaveAfter } from '../core/chats'
import {
  appName,
  clickView,
  closeLeftApp,
  failureLine,
  newestView,
  startApp,
  type ClickOutcome,
} from '../core/apps'
import { chatTitle } from '../core/time'
import type { AppId, Thread, ThreadSummary, View } from '../core/types'
import {
  createChat,
  threadQuery,
  threadsQuery,
  useAppView,
  useDraftChat,
  useLatestThread,
  usePendingMessage,
  useServices,
  type ShellContext,
} from '../services'
import { afterTransitions, slideFrom } from '../theme/motion'
import { currentPanel, subscribePanel } from '../theme/panel'
import { ChatsPanel } from './ChatsPanel'
import { TopBar } from './TopBar'

const SAVE_FAILED_MS = 6000
const APP_FAILED_MS = 6000

/**
 * The page: in a wide window the chats panel docked at the left (unless it is closed) and
 * the screen beside it; in a narrow one the screen alone. The top bar sits above the
 * screen in both. Closing and docking the panel slide it and the screen together (the
 * `chats-dock` rules of index.css). The island of the chat on the screen, where its apps
 * open, is placed against the screen, over the top bar too.
 */
export function Shell() {
  const { api, live, saves, draft } = useServices()
  const queryClient = useQueryClient()
  const listHash = hashKey(threadsQuery(api).queryKey)
  const threadId = useMatch('/c/:threadId')?.params.threadId
  const draftId = useDraftChat()
  // The chat on the screen: the open chat, or, on the new-chat screen, its draft chat.
  const onScreen = threadId ?? draftId
  const { thread, latest } = useLatestThread(threadId)
  const pending = usePendingMessage(threadId)
  const docked = useSyncExternalStore(subscribePanel, currentPanel) === 'open'
  const open = useAppView(onScreen)
  // An app could not be opened from the Apps menu (or, while one was being switched,
  // closed): one line says so, with the app's name, for a few seconds.
  const [appFailed, setAppFailed] = useState<string | null>(null)
  useEffect(() => {
    if (appFailed === null) return
    const timer = setTimeout(() => setAppFailed(null), APP_FAILED_MS)
    return () => clearTimeout(timer)
  }, [appFailed])

  /** The newest view the page has of the chat `id`. */
  function viewIn(id: string): View | null {
    return newestView(queryClient.getQueryData<Thread>(threadQuery(api, id).queryKey)?.view, live.get(id)?.turn.view)
  }

  /**
   * Takes a click's answer in the chat `id`, the app of the click being `app`: its view is
   * the chat's, an older view named reads the chat again (answered once it is read), a
   * refusal because the chat is busy changes nothing, and a failure says so.
   */
  async function answerIn(id: string, app: string, outcome: ClickOutcome) {
    const key = threadQuery(api, id).queryKey
    if (outcome.kind === 'view') {
      queryClient.setQueryData<Thread>(key, (read) => (read ? { ...read, view: outcome.view } : read))
    } else if (outcome.kind === 'reread') {
      await queryClient.invalidateQueries({ queryKey: key })
    } else if (outcome.kind === 'error') {
      setAppFailed(appName(app))
    }
  }

  /**
   * Starts the app `app` in the chat `id`, which has no view of it: the island then opens
   * with the view, or, open with another app's, shows this one in its place.
   */
  async function startIn(id: string, app: AppId) {
    await answerIn(id, app, await startApp(api, id, app))
  }

  // A switch: the app last asked for in a chat while one is open there (`null`: closed),
  // and the requests that bring the chat to it, one at a time (`switchTo`).
  const wanted = useRef<{ thread: string; app: AppId | null } | null>(null)
  const switchRun = useRef<Promise<void> | null>(null)
  const [switching, setSwitching] = useState<string | null>(null)

  /**
   * Brings the chat `thread` to the app `app` (`null`: none open), while its island holds
   * as the pill (`switching`). One request is sent at a time; once one is answered, the
   * next is chosen against the chat's newest view, for the app asked for last, so a choice
   * made meanwhile takes the place of the one before it, and a close waits for the start
   * it would otherwise cross. The switch ends with the answer to the last thing asked,
   * whatever it was.
   */
  function switchTo(thread: string, app: AppId | null): Promise<void> {
    wanted.current = { thread, app }
    setSwitching(thread)
    if (switchRun.current) return switchRun.current
    const run = (async () => {
      for (let goal = wanted.current; goal !== null; goal = wanted.current) {
        const view = viewIn(goal.thread)
        if (goal.app === null) {
          if (view !== null) {
            await answerIn(goal.thread, view.app, await clickView(api, goal.thread, view, { action: 'close' }, false))
          }
        } else if (view?.app !== goal.app) {
          await startIn(goal.thread, goal.app)
        }
        if (wanted.current === goal) return
      }
    })().finally(() => {
      wanted.current = null
      switchRun.current = null
      setSwitching(null)
    })
    switchRun.current = run
    return run
  }

  /**
   * An app, from an Apps menu: in the chat on the screen where that app is open already
   * (or is the one a switch there is bringing), nothing; where another app is open, the
   * chat is switched to it; in one with no view, the app is started there. On the
   * new-chat screen that chat is its draft chat, made the first time an app is opened
   * there: the app opens over the screen, and nothing is added to the chats list. There
   * the first app is started once the draft has been read on the screen, so the island
   * grows out of Splash and no read sent before the start can take the view back.
   */
  const making = useRef(false)
  async function openApp(app: AppId) {
    setAppFailed(null)
    if (onScreen !== undefined && open.view !== null) {
      const asked = wanted.current?.thread === onScreen ? wanted.current.app : open.view.app
      if (asked !== app) await switchTo(onScreen, app)
      return
    }
    if (threadId !== undefined) {
      await startIn(threadId, app)
      return
    }
    if (making.current) return // a second press while the draft is being made or read
    making.current = true
    try {
      await draft.ready
      let id = draft.current()
      if (id === undefined) {
        id = await createChat(api, queryClient)
        draft.remember(id)
      }
      await queryClient.fetchQuery({ ...threadQuery(api, id), staleTime: 0 })
      // Still on that screen: a screen left meanwhile is not opened behind your back.
      if (shown.current === id) await startIn(id, app)
    } catch {
      // The draft could not be made or read. Asking for the chats again is how the page
      // finds out, and says, that the backend is not there.
      void queryClient.invalidateQueries({ queryKey: threadsQuery(api).queryKey })
      setAppFailed(appName(app))
    } finally {
      making.current = false
    }
  }
  // Leaving the chat on the screen (for another chat, or for the new-chat screen, whose
  // draft chat is left the same way) closes its app, if one is open. Best effort: a chat
  // whose close is refused (a turn runs there) keeps its view, and its island is drawn
  // open when you come back. `shown` is the chat on the screen.
  const shown = useRef(onScreen)
  useEffect(() => {
    const previous = shown.current
    shown.current = onScreen
    if (previous === undefined || previous === onScreen) return
    const key = threadQuery(api, previous).queryKey
    const view = newestView(queryClient.getQueryData<Thread>(key)?.view, live.get(previous)?.turn.view)
    void closeLeftApp(api, previous, view).then((outcome) => {
      if (outcome?.kind !== 'view') return
      queryClient.setQueryData<Thread>(key, (read) => (read ? { ...read, view: outcome.view } : read))
    })
  }, [onScreen, api, live, queryClient])
  // The first message from the new-chat screen moved the page into its draft chat: from
  // here on it is a chat like any other, and the next visit to that screen starts clean.
  // Forgotten only once the page is in that chat, so the chat on the screen stays the
  // same throughout and its app is not closed on the way.
  useEffect(() => {
    if (threadId !== undefined && threadId === draftId) draft.forget()
  }, [threadId, draftId, draft])

  // A closed panel stays in the page, out of the flow, while it slides out.
  const [leaving, setLeaving] = useState(false)
  const dock = useRef<HTMLDivElement>(null)
  const side = useRef<HTMLDivElement>(null)
  // Where the screen beside the panel was, and whether the panel was in the page, at the
  // moment the panel was closed or docked: read before the page changes.
  const before = useRef<{ left: number; dock: boolean } | null>(null)

  useEffect(
    () =>
      subscribePanel(() => {
        if (side.current) {
          before.current = {
            left: side.current.getBoundingClientRect().left,
            dock: dock.current !== null,
          }
        }
        setLeaving(currentPanel() === 'closed')
      }),
    [],
  )

  // The screen is drawn in its new place; it slides there from where it was, and a panel
  // that docks comes in with it.
  useLayoutEffect(() => {
    const from = before.current
    before.current = null
    if (!from || !side.current) return
    const shift = from.left - side.current.getBoundingClientRect().left
    if (shift === 0) return // a narrow window: there is no docked panel to make room for
    slideFrom(side.current, shift)
    // A panel still sliding out turns back from where it is by its own transition.
    if (docked && !from.dock && dock.current) slideFrom(dock.current, shift, true)
  }, [docked])

  // The panel goes once it has slid out (at once where motion is reduced).
  useLayoutEffect(() => {
    if (!leaving || !dock.current) return
    let current = true
    void afterTransitions(dock.current).then(() => {
      if (current) setLeaving(false)
    })
    return () => {
      current = false
    }
  }, [leaving])
  // The chats list is the page's standing question to the backend. While it fails, the
  // page says so and asks again every few seconds, so the line goes by itself. While a
  // chat is being named or saved, it is read every two seconds until that is done.
  const chats = useQuery({
    ...threadsQuery(api),
    refetchInterval: (query) => listRefetchInterval(query.state.status === 'error', query.state.data),
  })
  const unreachable = chats.isError || chats.failureCount > 0

  const title = threadId === undefined ? null : latest ? chatTitle(latest.title, pending) : ''
  const details =
    thread && latest
      ? { stats: thread.stats, memory: latest.memory, created_at: thread.created_at }
      : null

  // A chat this page asked to save that comes back not saved: its saving failed and it was
  // kept as it was. One line says so, for a few seconds.
  const [saveFailed, setSaveFailed] = useState<SaveAfter | null>(null)
  useEffect(
    () =>
      queryClient.getQueryCache().subscribe((event) => {
        if (event.type !== 'updated' || event.action.type !== 'success') return
        if (event.query.queryHash !== listHash) return
        const list = event.query.state.data as ThreadSummary[] | undefined
        const failed = list ? saves.failures(list) : []
        if (failed.length > 0) setSaveFailed(failed.includes('delete') ? 'delete' : 'keep')
      }),
    [queryClient, saves, listHash],
  )
  useEffect(() => {
    if (!saveFailed) return
    const timer = setTimeout(() => setSaveFailed(null), SAVE_FAILED_MS)
    return () => clearTimeout(timer)
  }, [saveFailed])

  return (
    // Clipped: the screen sliding into its place, and the island on its way to and from
    // Splash, never make the page scroll.
    <div className="relative flex h-full overflow-clip wide:gap-3 wide:p-3">
      {(docked || leaving) && (
        <div
          ref={dock}
          inert={leaving}
          data-leaving={leaving ? '' : undefined}
          className="chats-dock hidden w-panel shrink-0 wide:flex"
        >
          <ChatsPanel variant="panel" onOpenApp={openApp} />
        </div>
      )}
      {/* `relative isolate`: the conversation's island and Splash are placed against the
          screen, and their layers stay inside it, under the sheets and menus of the page. */}
      <div ref={side} className="chats-side relative isolate flex min-h-0 min-w-0 flex-1 flex-col">
        <TopBar title={title} details={details} onOpenApp={openApp} />
        <main className="flex min-h-0 min-w-0 flex-1 flex-col">
          {unreachable && (
            <p role="status" className="px-4 pt-3 text-center text-meta text-ink-muted">
              Can't reach Splash on this Mac. Is it running?
            </p>
          )}
          {saveFailed && (
            <p role="status" className="px-4 pt-3 text-center text-meta text-ink-muted">
              {saveFailed === 'delete'
                ? "Couldn't save that chat to memory, so it was kept."
                : "Couldn't save that chat to memory."}
            </p>
          )}
          {/* While an app is open the island would cover this line: it shows it instead. */}
          {appFailed !== null && open.view === null && (
            <p role="status" className="px-4 pt-3 text-center text-meta text-ink-muted">
              {failureLine('start', appFailed)}
            </p>
          )}
          <Outlet
            context={
              {
                openApp,
                switching,
                closeAfterSwitch: (thread) => switchTo(thread, null),
                appFailed: appFailed !== null && open.view !== null ? failureLine('start', appFailed) : null,
              } satisfies ShellContext
            }
          />
        </main>
      </div>
    </div>
  )
}
