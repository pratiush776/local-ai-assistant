import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { hashKey, useQuery, useQueryClient } from '@tanstack/react-query'
import { Outlet, useMatch } from 'react-router'
import { listRefetchInterval, type SaveAfter } from '../core/chats'
import { MAIL_CLOSE_ID, mailHidden, setMailHidden, subscribeMail } from '../core/mail'
import { chatTitle } from '../core/time'
import type { ThreadSummary } from '../core/types'
import {
  threadsQuery,
  useLatestThread,
  useMailView,
  usePendingMessage,
  useServices,
} from '../services'
import { afterTransitions, slideFrom } from '../theme/motion'
import { currentPanel, handFocusTo, isWide, subscribePanel, subscribeWide } from '../theme/panel'
import { ChatsPanel } from './ChatsPanel'
import { ChatMail } from './MailPanel'
import { TopBar } from './TopBar'

const SAVE_FAILED_MS = 6000

/**
 * The page: in a wide window the chats panel docked at the left (unless it is closed) and
 * the screen beside it; in a narrow one the screen alone. The top bar sits above the
 * screen in both. Closing and docking the panel slide it and the screen together (the
 * `chats-dock` rules of index.css). A chat with a Mail view has its Mail panel at the
 * right of the screen, sharing the width with it; under the wide breakpoint the panel is
 * a sheet over the screen.
 */
export function Shell() {
  const { api, saves } = useServices()
  const queryClient = useQueryClient()
  const listHash = hashKey(threadsQuery(api).queryKey)
  const threadId = useMatch('/c/:threadId')?.params.threadId
  const { thread, latest } = useLatestThread(threadId)
  const pending = usePendingMessage(threadId)
  const docked = useSyncExternalStore(subscribePanel, currentPanel) === 'open'
  const wide = useSyncExternalStore(subscribeWide, isWide)
  const mail = useMailView(threadId)
  const mailClosed = useSyncExternalStore(subscribeMail, () =>
    threadId ? mailHidden(threadId) : false,
  )
  const mailShown = mail.view !== null && !mailClosed
  // A new list, or an email Splash opens, brings a closed panel back: "show me my emails"
  // must show them. (A click of the person's own never happens with the panel closed.)
  const mailKey = mail.view === null ? '' : `${mail.view.version}:${mail.view.open?.n ?? 0}`
  useEffect(() => {
    if (threadId !== undefined && mailKey !== '') setMailHidden(threadId, false)
  }, [threadId, mailKey])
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
    // Clipped sideways: the screen sliding into its place never makes the page scroll.
    <div className="relative flex h-full overflow-x-clip wide:gap-3 wide:p-3">
      {(docked || leaving) && (
        <div
          ref={dock}
          inert={leaving}
          data-leaving={leaving ? '' : undefined}
          className="chats-dock hidden w-panel shrink-0 wide:flex"
        >
          <ChatsPanel variant="panel" />
        </div>
      )}
      {/* Beside the Mail panel the screen narrows no further than its floor; the sheet
          over it in a narrow window keeps the focus out of it. */}
      <div
        ref={side}
        inert={mailShown && !wide}
        className="chats-side flex min-h-0 min-w-0 flex-1 flex-col wide:min-w-[16rem]"
      >
        <TopBar
          title={title}
          details={details}
          onShowMail={
            threadId !== undefined && mail.view !== null && mailClosed
              ? () => {
                  setMailHidden(threadId, false)
                  handFocusTo(MAIL_CLOSE_ID)
                }
              : undefined
          }
        />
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
          <Outlet />
        </main>
      </div>
      {threadId !== undefined && mail.view !== null && !mailClosed && (
        <ChatMail key={threadId} threadId={threadId} view={mail.view} running={mail.running} />
      )}
    </div>
  )
}
