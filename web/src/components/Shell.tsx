import { useQuery } from '@tanstack/react-query'
import { Outlet, useMatch } from 'react-router'
import { chatTitle } from '../core/time'
import { threadQuery, threadsQuery, usePendingMessage, useServices } from '../services'
import { ChatsPanel } from './ChatsPanel'
import { TopBar } from './TopBar'

/** The page: the chats panel at the left (the top bar under 768px), the screen beside it. */
export function Shell() {
  const { api } = useServices()
  const threadId = useMatch('/c/:threadId')?.params.threadId
  const { data: thread } = useQuery({ ...threadQuery(api, threadId ?? ''), enabled: !!threadId })
  const pending = usePendingMessage(threadId)
  const title = threadId === undefined ? null : thread ? chatTitle(thread.title, pending) : ''
  // The chats list is the page's standing question to the backend. While it fails, the
  // page says so and asks again every few seconds, so the line goes by itself.
  const chats = useQuery({
    ...threadsQuery(api),
    refetchInterval: (query) => (query.state.status === 'error' ? 3000 : false),
  })
  const unreachable = chats.isError || chats.failureCount > 0

  return (
    <div className="flex h-full flex-col md:flex-row md:gap-3 md:p-3">
      <div className="hidden w-[280px] shrink-0 md:flex">
        <ChatsPanel variant="panel" />
      </div>
      <TopBar title={title} />
      <main className="flex min-h-0 min-w-0 flex-1 flex-col">
        {unreachable && (
          <p role="status" className="px-4 pt-3 text-center text-meta text-ink-muted">
            Can't reach Splash on this Mac. Is it running?
          </p>
        )}
        <Outlet />
      </main>
    </div>
  )
}
