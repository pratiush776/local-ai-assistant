import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { hashKey, useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Navigate, Outlet, useLocation, useMatch } from 'react-router'
import { listRefetchInterval, type SaveAfter } from '../core/chats'
import { handsFree } from '../core/handsfree'
import { NEW_CHAT, openLook } from '../core/looks'
import { chatTitle } from '../core/time'
import type { AppId, AppInfo, ThreadSummary } from '../core/types'
import {
  appsQuery,
  closesWithTalk,
  itemsQuery,
  threadsQuery,
  useAwayFollower,
  useLatestThread,
  usePendingMessage,
  useServices,
  useVoiceFollowsFeatures,
  type ShellContext,
} from '../services'
import { afterTransitions, slideFrom } from '../theme/motion'
import { currentPanel, subscribePanel } from '../theme/panel'
import { DrawerContext, useAppDrawer, useDrawer } from './useDrawer'
import { ChatsPanel } from './ChatsPanel'
import { SettingsDoor } from './Settings'
import { FirstRun } from './FirstRun'
import { useDesktopProfile } from './useDesktopProfile'
import { TopBar } from './TopBar'
import { PrivateGate } from './PrivateChat'

const SAVE_FAILED_MS = 6000

/**
 * The page: in a wide window the chats panel docked at the left (unless it is closed), the
 * screen beside it, and a source's panel at the right while one is open; in a narrow one
 * the screen alone. The top bar sits above the screen in both. Closing and docking the
 * chats panel slide it and the screen together (the `chats-dock` rules of index.css). The
 * island of the chat on the screen, where its apps open, is placed against the screen,
 * over the top bar too.
 */
export function Shell() {
  const setup = useDesktopProfile()?.setup
  if (setup) return <FirstRun key={setup} threadId={setup} />
  return <PrivateGate><RegularShell /></PrivateGate>
}

function RegularShell() {
  const drawer = useAppDrawer()
  const profile = useDesktopProfile()
  const location = useLocation()
  // Resume only at launch. Today and Finish later must still open the dashboard.
  const [initial] = useState(() => ({ key: location.key, thread: profile?.resume }))
  if (initial.thread && initial.key === location.key && ['/', '/today'].includes(location.pathname)) {
    return <Navigate replace to={`/c/${encodeURIComponent(initial.thread)}`} />
  }
  return <DrawerContext value={drawer}><ShellLayout /></DrawerContext>
}

function ShellLayout() {
  const { api, saves, looks } = useServices()
  const queryClient = useQueryClient()
  const listHash = hashKey(threadsQuery(api).queryKey)
  const threadId = useMatch('/c/:threadId')?.params.threadId
  const { thread, latest } = useLatestThread(threadId)
  const pending = usePendingMessage(threadId)
  const profile = useDesktopProfile()
  const [revealed, reveal] = useState(false)
  const hideDock = !!profile && !profile.onboarded && !profile.resume && !threadId && !revealed
  const docked = useSyncExternalStore(subscribePanel, currentPanel) === 'open' && !hideDock
  const { data: apps } = useQuery(appsQuery(api))
  useVoiceFollowsFeatures()
  useAwayFollower()
  useEffect(() => closesWithTalk(looks, handsFree), [looks])
  const { open: choosing } = useDrawer()
  useEffect(() => looks.choose(choosing), [looks, choosing])

  /**
   * An app chosen from the drawer: it opens in the island of the screen (the open chat's, or
   * the one on Today), at its first tab; where another app is open, it
   * takes that one's place; where it is open already, nothing changes. No chat is made
   * and nothing is sent.
   */
  function openApp(app: AppId) {
    const place = threadId ?? NEW_CHAT
    if (looks.get(place)?.app === app) return
    looks.set(place, openLook(app, apps?.find((info) => info.app === app)))
  }

  // Where a source's panel stands beside the screen.
  const [sourceSlot, setSourceSlot] = useState<HTMLDivElement | null>(null)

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
      ? { stats: thread.stats, meeting: latest.meeting, memory: latest.memory, created_at: thread.created_at }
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
          className="chats-dock isolate hidden w-panel shrink-0 wide:flex"
        >
          <ChatsPanel variant="panel" />
        </div>
      )}
      {/* `relative isolate`: the conversation's island and Splash are placed against the
          screen, and their layers stay inside it, under the sheets and menus of the page. */}
      <div ref={side} className="chats-side relative isolate flex min-h-0 min-w-0 flex-1 flex-col">
        <TopBar title={title} details={details} revealPanel={hideDock ? () => reveal(true) : undefined} />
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
          <Outlet context={{ openApp, sourceSlot } satisfies ShellContext} />
        </main>
      </div>
      {/* A source's panel, beside the screen in the wide layout (SourcePanel). */}
      <div ref={setSourceSlot} className="contents" />
      {apps?.map((info) => (
        <KeptList key={info.app} info={info} />
      ))}
      {/* Settings opened from elsewhere on the page (`openSettings`). */}
      <SettingsDoor />
    </div>
  )
}

/**
 * Keeps the list an app opens on (its first tab) in the page from the start, whether the
 * app is open or not: read as the page opens, again every 5 minutes, when the window takes
 * the focus, and when one of its items changes (`itemsQuery`), so opening the app shows it
 * at once. Draws nothing.
 */
function KeptList({ info }: { info: AppInfo }) {
  const { api } = useServices()
  useInfiniteQuery(itemsQuery(api, info.app, { tab: info.tabs[0]?.id ?? null }))
  return null
}
