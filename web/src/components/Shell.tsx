import { useEffect, useState, useSyncExternalStore } from 'react'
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
  type Opening,
  type ShellContext,
} from '../services'
import { currentPanel, subscribePanel } from '../theme/panel'
import { DrawerContext, useAppDrawer, useDrawer } from './useDrawer'
import { AboutYou, PaperSaid } from './AboutYou'
import { ChatsPanel } from './ChatsPanel'
import { Hello } from './Hello'
import { SettingsDoor } from './Settings'
import { TopBar } from './TopBar'
import { PrivateGate } from './PrivateChat'
import { useDesktopProfile } from './useDesktopProfile'
import { useDock } from './useDock'
import { useMeetingPaper } from './useMeeting'
import { useNotesFollower } from './useNotes'

const SAVE_FAILED_MS = 6000
/** The key of the place the page was opened on, before anything was followed from it. */
const FIRST_PLACE = 'default'

/**
 * The page: in a wide window the chats panel docked at the left (unless it is closed), the
 * screen beside it, and a source's panel at the right while one is open; in a narrow one
 * the screen alone. The top bar sits above the screen in both. Closing and docking the
 * chats panel slide it and the screen together (the `chats-dock` rules of index.css). The
 * island of the chat on the screen, where its apps open, is placed against the screen,
 * over the top bar too. In the first meeting's chat the paper stands where the chats panel
 * does, once it has a line, and until then nothing does.
 */
export function Shell() {
  return <PrivateGate><RegularShell /></PrivateGate>
}

function RegularShell() {
  const drawer = useAppDrawer()
  return <DrawerContext value={drawer}><ShellLayout /></DrawerContext>
}

function ShellLayout() {
  const { api, saves, looks } = useServices()
  const queryClient = useQueryClient()
  const listHash = hashKey(threadsQuery(api).queryKey)
  const threadId = useMatch('/c/:threadId')?.params.threadId
  const { thread, latest } = useLatestThread(threadId)
  const pending = usePendingMessage(threadId)
  const docked = useSyncExternalStore(subscribePanel, currentPanel) === 'open'
  const { data: apps } = useQuery(appsQuery(api))
  useVoiceFollowsFeatures()
  useAwayFollower()
  useNotesFollower(threadId)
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

  // The first meeting: a profile that has not decided sees its hello in place of Today, and
  // the app, opened with a meeting open, opens on its chat.
  const profile = useDesktopProfile()
  const today = useMatch('/today') !== null
  const { key } = useLocation()
  const [resumed] = useState(() =>
    key === FIRST_PLACE && threadId === undefined && profile?.meeting.state === 'talking' ? profile.meeting.thread_id : null)
  const [arrived, setArrived] = useState(resumed === null)
  if (!arrived && threadId !== undefined) setArrived(true)
  const [opening, setOpening] = useState<Opening | null>(null)
  if (opening && opening.threadId === threadId && !opening.reached) setOpening({ ...opening, reached: true })
  if (opening?.reached && opening.threadId !== threadId) setOpening(null)
  // Begun from the hello, Today is never drawn on the way to the chat: its message box would
  // take the microphone with it as it goes.
  const hello = today && (profile?.meeting.state === 'new' || (opening?.hello === true && !opening.reached))
  const inMeeting = threadId !== undefined && profile?.meeting.state === 'talking' && profile.meeting.thread_id === threadId
  const paper = useMeetingPaper(threadId)
  const onPaper = paper !== null && (paper.lines.length > 0 || paper.choosing)

  // Where a source's panel stands beside the screen.
  const [sourceSlot, setSourceSlot] = useState<HTMLDivElement | null>(null)

  const { drawn: standing, leaving, dock, side } = useDock(
    hello ? null : !inMeeting ? (docked ? 'chats' : 'none') : paper === null ? null : onPaper ? 'paper' : 'none',
  )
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

  if (!arrived) return <Navigate to={`/c/${encodeURIComponent(resumed!)}`} replace />
  return (
    // Clipped: the screen sliding into its place, and the island on its way to and from
    // Splash, never make the page scroll.
    <div className="relative flex h-full overflow-clip wide:gap-3 wide:p-3">
      {standing !== 'none' && !hello && (
        <div
          ref={dock}
          inert={leaving}
          data-leaving={leaving ? '' : undefined}
          className="chats-dock isolate hidden w-panel shrink-0 wide:flex"
        >
          {standing === 'paper' ? paper && <AboutYou paper={paper} as="panel" /> : <ChatsPanel variant="panel" />}
        </div>
      )}
      {/* `relative isolate`: the conversation's island and Splash are placed against the
          screen, and their layers stay inside it, under the sheets and menus of the page. */}
      <div ref={side} className="chats-side relative isolate flex min-h-0 min-w-0 flex-1 flex-col">
        {!hello && <TopBar title={title} details={details} meeting={inMeeting} paper={onPaper ? paper : null} />}
        <main className="flex min-h-0 min-w-0 flex-1 flex-col">
          {unreachable && !hello && (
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
          {!hello && (
            <Outlet context={{
              openApp, sourceSlot, paper: onPaper ? paper : null, opening, setOpening,
            } satisfies ShellContext} />
          )}
        </main>
      </div>
      {/* A source's panel, beside the screen in the wide layout (SourcePanel). */}
      <div ref={setSourceSlot} className="contents" />
      {apps?.map((info) => (
        <KeptList key={info.app} info={info} />
      ))}
      {/* Settings opened from elsewhere on the page (`openSettings`). */}
      <SettingsDoor />
      {inMeeting && <PaperSaid lines={paper?.lines} />}
      <Hello open={hello} unreachable={unreachable} onBegun={(begun) => setOpening({ ...begun, hello: true })} />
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
