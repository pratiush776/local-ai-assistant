import { useEffect, useState, useSyncExternalStore } from 'react'
import { hashKey, useQuery, useQueryClient } from '@tanstack/react-query'
import { Outlet, useMatch } from 'react-router'
import { listRefetchInterval, type SaveAfter } from '../core/chats'
import { chatTitle } from '../core/time'
import type { ThreadSummary } from '../core/types'
import { threadsQuery, useLatestThread, usePendingMessage, useServices } from '../services'
import { currentPanel, subscribePanel } from '../theme/panel'
import { ChatsPanel } from './ChatsPanel'
import { TopBar } from './TopBar'

const SAVE_FAILED_MS = 6000

/**
 * The page: in a wide window the chats panel docked at the left (unless it is closed) and
 * the screen beside it; in a narrow one the screen alone. The top bar sits above the
 * screen in both.
 */
export function Shell() {
  const { api, saves } = useServices()
  const queryClient = useQueryClient()
  const listHash = hashKey(threadsQuery(api).queryKey)
  const threadId = useMatch('/c/:threadId')?.params.threadId
  const { thread, latest } = useLatestThread(threadId)
  const pending = usePendingMessage(threadId)
  const docked = useSyncExternalStore(subscribePanel, currentPanel) === 'open'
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
    <div className="flex h-full wide:gap-3 wide:p-3">
      {docked && (
        <div className="hidden w-panel shrink-0 wide:flex">
          <ChatsPanel variant="panel" />
        </div>
      )}
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <TopBar title={title} details={details} />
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
    </div>
  )
}
