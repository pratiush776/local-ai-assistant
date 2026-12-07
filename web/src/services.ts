import { createContext, useContext, useSyncExternalStore } from 'react'
import { queryOptions, useQuery, type QueryClient } from '@tanstack/react-query'
import { useOutletContext } from 'react-router'
import { ApiError, type Api } from './core/api'
import type { SaveWatch } from './core/chats'
import type { DraftChat } from './core/draft'
import type { LiveEntry, LiveTurns, SendOptions } from './core/live'
import type { LocalPictures } from './core/tray'
import type { Voice, VoiceState } from './core/voice'
import { newestView } from './core/apps'
import { speaksReply } from './core/replies'
import type { AppId, Thread, ThreadSummary, View } from './core/types'

export interface Services {
  api: Api
  live: LiveTurns
  /** The chats this page asked to save to memory, to spot a saving that failed. */
  saves: SaveWatch
  /** The new-chat screen's draft chat, where the apps opened on that screen live. */
  draft: DraftChat
  /** The microphone held to talk, and the spoken answers played. */
  voice: Voice
  /** The pictures of messages sent from this page, drawn from this device until the backend's are. */
  pictures: LocalPictures
}

export const ServicesContext = createContext<Services | null>(null)

export function useServices(): Services {
  const services = useContext(ServicesContext)
  if (!services) throw new Error('useServices is used outside ServicesContext')
  return services
}

/** What the page (Shell) gives the screen it holds. */
export interface ShellContext {
  /** An app chosen from an Apps menu: the chats panel's, or the island's own. */
  openApp: (app: AppId) => Promise<void>
  /**
   * The chat whose app is being switched (another app asked for while one is open, and
   * not answered yet): its island holds as the pill. `null` while none is.
   */
  switching: string | null
  /** Closes the app of the chat `thread` once the switch running there is answered. */
  closeAfterSwitch: (thread: string) => Promise<void>
  /**
   * The line that says an app could not be opened or closed, while an app is open on the
   * screen: the island shows it, since it would cover it at the top of the screen.
   */
  appFailed: string | null
}

/** What the page (Shell) gives the screen it holds: its apps' handlers and their state. */
export function useShell(): ShellContext {
  return useOutletContext<ShellContext>()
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

/** The new-chat screen's draft chat, if there is one, redrawn as it changes. */
export function useDraftChat(): string | undefined {
  const { draft } = useServices()
  return useSyncExternalStore(draft.subscribe, draft.current)
}

/** The message a chat's live turn is answering, if it has one. */
export function usePendingMessage(threadId: string | undefined): string | undefined {
  const { live } = useServices()
  return useSyncExternalStore(live.subscribe, () =>
    threadId ? live.get(threadId)?.turn.user : undefined,
  )
}

/** The page's voice, redrawn as a spoken answer starts and stops and as a record comes. */
export function useVoice(): VoiceState {
  const { voice } = useServices()
  return useSyncExternalStore(voice.subscribe, voice.current)
}

/** What the backend can do by voice, asked once. */
export const voiceQuery = (api: Api) =>
  queryOptions({ queryKey: ['voice'], queryFn: api.voice, staleTime: Infinity })

/** What Settings keeps that the page applies itself, read once and then kept up to date here. */
export const settingsQuery = (api: Api) =>
  queryOptions({ queryKey: ['settings'], queryFn: api.settings, staleTime: Infinity })

/**
 * How a message from this screen is sent, by Settings' spoken replies: the function gives,
 * for the chat `threadId` and a message that was `spoken` or typed, the options to send it
 * with. An answer read aloud is followed as a spoken message's is (`Voice.follow`); a typed
 * message's needs the voice woken first (`Voice.speakTyped`). Where the backend can not
 * speak, or before the settings are read, a spoken message's answer is read aloud and a
 * typed one's is not.
 */
export function useReplyVoice(): (threadId: string, spoken: boolean) => SendOptions {
  const { api, voice } = useServices()
  const { data: ability } = useQuery(voiceQuery(api))
  const { data: settings } = useQuery(settingsQuery(api))
  return (threadId, spoken) => {
    const choice = ability?.speak ? (settings?.spoken_replies ?? 'spoken') : 'spoken'
    if (!speaksReply(choice, spoken)) return {}
    if (!spoken) voice.speakTyped(ability?.sample_rate ?? null)
    return { speak: true, onEvent: voice.follow(threadId) }
  }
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
 * The open chat's app view, the newest the page has (`newestView`), and whether a turn
 * runs in the chat: the live one drawn here, else the chat as read.
 */
export function useAppView(threadId: string | undefined): { view: View | null; running: boolean } {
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
