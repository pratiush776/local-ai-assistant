import { createContext, useContext, useSyncExternalStore } from 'react'
import { hashKey, queryOptions, useQuery, type QueryClient } from '@tanstack/react-query'
import { ApiError, type Api } from './core/api'
import type { SaveWatch } from './core/chats'
import type { LiveEntry, LiveTurns } from './core/live'
import { newestView } from './core/mail'
import type { Thread, ThreadSummary, View } from './core/types'

export interface Services {
  api: Api
  live: LiveTurns
  /** The chats this page asked to save to memory, to spot a saving that failed. */
  saves: SaveWatch
}

export const ServicesContext = createContext<Services | null>(null)

export function useServices(): Services {
  const services = useContext(ServicesContext)
  if (!services) throw new Error('useServices is used outside ServicesContext')
  return services
}

/** The live turn of a chat, redrawn on every event. */
export function useLiveTurn(threadId: string | undefined): LiveEntry | undefined {
  const { live } = useServices()
  return useSyncExternalStore(live.subscribe, () => (threadId ? live.get(threadId) : undefined))
}

/** True while a turn this page is drawing runs in the chat. */
export function useAnswering(threadId: string): boolean {
  const { live } = useServices()
  return useSyncExternalStore(live.subscribe, () => {
    const entry = live.get(threadId)
    return entry !== undefined && !entry.turn.ended
  })
}

/** The message a chat's live turn is answering, if it has one. */
export function usePendingMessage(threadId: string | undefined): string | undefined {
  const { live } = useServices()
  return useSyncExternalStore(live.subscribe, () =>
    threadId ? live.get(threadId)?.turn.user : undefined,
  )
}

export const threadsQuery = (api: Api) =>
  queryOptions({ queryKey: ['threads'], queryFn: api.threads })

export const threadQuery = (api: Api, id: string) =>
  queryOptions({ queryKey: ['thread', id], queryFn: () => api.thread(id) })

export const statusQuery = (api: Api) => queryOptions({ queryKey: ['status'], queryFn: api.status })

/**
 * Makes a new chat and puts it in the page as the backend has it, empty, so that it is
 * drawn at once until it is read. Returns its id.
 */
export async function createChat(api: Api, queryClient: QueryClient): Promise<string> {
  const id = await api.createThread()
  const empty: Thread = {
    thread_id: id,
    title: '',
    turns: [],
    running: false,
    naming: false,
    memory: 'none',
    deleting: false,
    created_at: new Date().toISOString(),
    stats: { context_tokens: null, window_tokens: 0, turns: 0, summaries: 0 },
    view: null,
  }
  queryClient.setQueryData(threadQuery(api, id).queryKey, empty)
  return id
}

/**
 * Resolves once the chat `threadId` has next been read from the backend, or that read has
 * failed; what the page writes in itself (`setQueryData`) is not a read.
 */
export function nextRead(api: Api, queryClient: QueryClient, threadId: string): Promise<void> {
  const hash = hashKey(threadQuery(api, threadId).queryKey)
  return new Promise((resolve) => {
    const stop = queryClient.getQueryCache().subscribe((event) => {
      if (event.type !== 'updated' || event.query.queryHash !== hash) return
      const { action } = event
      if ((action.type === 'success' && !action.manual) || action.type === 'error') {
        stop()
        resolve()
      }
    })
  })
}

/**
 * A chat as the page read it: `thread` its own read, and `latest` whichever was read last,
 * the chat or its row in the list. The list is read again while a chat is named or saved,
 * the chat itself only after a turn, so its name and memory come from `latest`.
 */
export function useLatestThread(threadId: string | undefined): {
  thread: Thread | undefined
  latest: Thread | ThreadSummary | undefined
} {
  const { api } = useServices()
  const { data: thread, dataUpdatedAt: threadReadAt } = useQuery({
    ...threadQuery(api, threadId ?? ''),
    enabled: !!threadId,
  })
  const { data: list, dataUpdatedAt: listReadAt } = useQuery(threadsQuery(api))
  const listed = list?.find((t) => t.thread_id === threadId)
  return { thread, latest: listed && thread && listReadAt > threadReadAt ? listed : thread }
}

/**
 * The open chat's Mail view, the newest the page has (`newestView`), and whether a turn
 * runs in the chat: the live one drawn here, else the chat as read.
 */
export function useMailView(threadId: string | undefined): { view: View | null; running: boolean } {
  const { api } = useServices()
  const { data: thread } = useQuery({ ...threadQuery(api, threadId ?? ''), enabled: !!threadId })
  const entry = useLiveTurn(threadId)
  return {
    view: newestView(thread?.view, entry?.turn.view),
    running: entry ? !entry.turn.ended : (thread?.running ?? false),
  }
}

/** A missing chat is an answer, not a hiccup: asking again will not bring it back. */
export function retryUnlessMissing(failureCount: number, error: Error): boolean {
  return !(error instanceof ApiError && error.status === 404) && failureCount < 3
}
