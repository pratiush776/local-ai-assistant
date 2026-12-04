import { createContext, useContext, useSyncExternalStore } from 'react'
import { queryOptions } from '@tanstack/react-query'
import { ApiError, type Api } from './core/api'
import type { SaveWatch } from './core/chats'
import type { LiveEntry, LiveTurns } from './core/live'

export interface Services {
  api: Api
  live: LiveTurns
  /** The chats this page asked to save to memory and then delete. */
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

/** A missing chat is an answer, not a hiccup: asking again will not bring it back. */
export function retryUnlessMissing(failureCount: number, error: Error): boolean {
  return !(error instanceof ApiError && error.status === 404) && failureCount < 3
}
