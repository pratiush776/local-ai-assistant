import { useState, useSyncExternalStore } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Outlet, useMatch } from 'react-router'
import { chatTitle } from '../core/time'
import type { ScreenContext } from '../screen'
import { threadQuery, threadsQuery, usePendingMessage, useServices } from '../services'
import { currentPanel, subscribePanel } from '../theme/panel'
import { ChatsPanel } from './ChatsPanel'
import { TopBar } from './TopBar'

/**
 * The page: in a wide window the chats panel docked at the left (unless it is closed) and
 * the screen beside it; in a narrow one the screen alone. The top bar sits above the
 * screen in both.
 */
export function Shell() {
  const { api } = useServices()
  const threadId = useMatch('/c/:threadId')?.params.threadId
  const { data: thread } = useQuery({ ...threadQuery(api, threadId ?? ''), enabled: !!threadId })
  const pending = usePendingMessage(threadId)
  const title = threadId === undefined ? null : thread ? chatTitle(thread.title, pending) : ''
  const docked = useSyncExternalStore(subscribePanel, currentPanel) === 'open'
  const [scrolled, setScrolled] = useState(false)
  // The chats list is the page's standing question to the backend. While it fails, the
  // page says so and asks again every few seconds, so the line goes by itself.
  const chats = useQuery({
    ...threadsQuery(api),
    refetchInterval: (query) => (query.state.status === 'error' ? 3000 : false),
  })
  const unreachable = chats.isError || chats.failureCount > 0

  return (
    <div className="flex h-full wide:gap-3 wide:p-3">
      {docked && (
        <div className="hidden w-panel shrink-0 wide:flex">
          <ChatsPanel variant="panel" />
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar title={title} scrolled={scrolled} />
        <main className="flex min-h-0 min-w-0 flex-1 flex-col">
          {unreachable && (
            <p role="status" className="px-4 pt-3 text-center text-meta text-ink-muted">
              Can't reach Splash on this Mac. Is it running?
            </p>
          )}
          <Outlet context={{ setScrolled } satisfies ScreenContext} />
        </main>
      </div>
    </div>
  )
}
