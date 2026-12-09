import { createContext, useContext, useEffect, useRef, useSyncExternalStore } from 'react'
import { queryOptions, useQueries, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useOutletContext } from 'react-router'
import { ApiError, type Api } from './core/api'
import type { SaveWatch } from './core/chats'
import type { DraftChat } from './core/draft'
import type { LiveEntry, LiveTurns, SendOptions, SendResult } from './core/live'
import type { LocalPictures } from './core/tray'
import type { Voice, VoiceState } from './core/voice'
import type { WaitingMessage, WaitingMessages } from './core/waiting'
import { newestView } from './core/apps'
import { isActive, newestJob, POLL_MS } from './core/jobs'
import { speaksReply } from './core/replies'
import type { AppId, FeatureName, Features, Job, Thread, ThreadSummary, View } from './core/types'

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
  /** The messages sent while Splash is away making a video, posted once it is back. */
  waiting: WaitingMessages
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

/**
 * What the backend can do by voice, asked once, and again when voice changes: switched in
 * Settings, loaded, or refused as off (`useVoiceFollowsFeatures`, `Voice`).
 */
export const voiceQuery = (api: Api) =>
  queryOptions({ queryKey: ['voice'], queryFn: api.voice, staleTime: Infinity })

/** How often the features are read again while voice loads, in ms. */
export const FEATURES_POLL_MS = 1000

/** How soon the features are read again: about once a second while voice loads, else not. */
export const featuresPoll = (features: Features | undefined): number | false =>
  features?.voice.state === 'loading' ? FEATURES_POLL_MS : false

/** Voice and pictures, as Settings switches them; read again about once a second while voice loads. */
export const featuresQuery = (api: Api) =>
  queryOptions({
    queryKey: ['features'],
    queryFn: api.features,
    refetchInterval: (query) => featuresPoll(query.state.data),
  })

/**
 * Switches the feature `name` on or off: shown at once, then shown as the backend answers.
 * Refused (`busy`) or failed, it is shown back as it was. Resolves `null` when it was
 * taken, else the refusal or the failure.
 */
export async function switchFeature(
  queryClient: QueryClient,
  api: Api,
  name: FeatureName,
  on: boolean,
): Promise<'busy' | 'failed' | null> {
  const key = featuresQuery(api).queryKey
  const shown = (value: boolean) =>
    queryClient.setQueryData<Features>(key, (features) => features && { ...features, [name]: { ...features[name], on: value } })
  // A read under way would draw the switch where it was.
  await queryClient.cancelQueries({ queryKey: key })
  shown(on)
  let answer: Features | 'busy'
  try {
    answer = await api.setFeature(name, on)
  } catch {
    shown(!on)
    return 'failed'
  }
  if (answer === 'busy') {
    shown(!on)
    return 'busy'
  }
  queryClient.setQueryData<Features>(key, answer)
  return null
}

/**
 * While the page is open, what it can do by voice follows the features: whenever the
 * features read give voice another state than the voice read had, the voice is read
 * again, so the microphone, hands-free and spoken replies follow the switch. The features
 * are read as the page opens, and about once a second while voice loads, also with
 * Settings closed.
 */
export function useVoiceFollowsFeatures(): void {
  const { api } = useServices()
  const queryClient = useQueryClient()
  const { data: features } = useQuery(featuresQuery(api))
  const { data: ability } = useQuery(voiceQuery(api))
  const featured = features?.voice.state
  const read = ability?.state
  useEffect(() => {
    if (featured && read && featured !== read) {
      void queryClient.invalidateQueries({ queryKey: voiceQuery(api).queryKey })
    }
  }, [featured, read, queryClient, api])
}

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
 * The status as read for whether Splash is away making a video: a key of its own, so a
 * turn's "Waking up" never reads it.
 */
export const awayQuery = (api: Api) => queryOptions({ queryKey: ['away'], queryFn: api.status })

/** The composer's placeholder while Splash is away making a video. */
export const AWAY_PLACEHOLDER = 'Message Splash: it waits for the video'

/**
 * Whether a message sent now waits instead of being posted: Splash is away making a video
 * (as the status last read says, or a refusal since), or messages already wait (they go first).
 */
export function useMessagesWait(): { away: boolean; waits: boolean } {
  const { api, waiting } = useServices()
  const { data: status } = useQuery(awayQuery(api))
  const refused = useSyncExternalStore(waiting.subscribe, waiting.refused)
  const queued = useSyncExternalStore(waiting.subscribe, waiting.all).length > 0
  const away = (status?.away ?? null) !== null || refused
  return { away, waits: away || queued }
}

/**
 * A message the backend refused as away: it waits in line, and the status is read again,
 * so the page follows the video to its end.
 */
export function refusedAsAway(queryClient: QueryClient, api: Api, waiting: WaitingMessages): void {
  waiting.refuse()
  void queryClient.invalidateQueries({ queryKey: awayQuery(api).queryKey })
}

/** A video job is drawn on the screen and has not ended. */
function videoShown(queryClient: QueryClient): boolean {
  return queryClient
    .getQueryCache()
    .findAll({ queryKey: ['job'] })
    .some((query) => {
      const job = query.state.data as Job | undefined
      return query.getObserversCount() > 0 && job?.kind === 'video' && isActive(job)
    })
}

/** Resolves once the chat's live turn has ended, or is gone. */
function turnOver(live: LiveTurns, threadId: string): Promise<void> {
  return new Promise((resolve) => {
    let stop = () => {}
    const check = () => {
      const entry = live.get(threadId)
      if (entry && !entry.turn.ended) return
      stop()
      resolve()
    }
    stop = live.subscribe(check)
    check()
  })
}

/**
 * While the page is open, it follows whether Splash is away making a video: the status is
 * read as the page opens, and about once a second while a video job is drawn and not ended,
 * while Splash is away, and while messages wait. When it is back, voice comes back on the
 * page (the features and the voice are read again, since they are read again by themselves
 * only while voice loads), then the waiting messages are posted in order, each once the
 * turn before it has ended. A page that is hidden does not read, so it posts them when it
 * is seen again.
 */
export function useAwayFollower(): void {
  const { api, live, waiting } = useServices()
  const queryClient = useQueryClient()
  const replyVoice = useReplyVoice()
  const queued = useSyncExternalStore(waiting.subscribe, waiting.all).length > 0
  const refused = useSyncExternalStore(waiting.subscribe, waiting.refused)
  const shown = useSyncExternalStore(queryClient.getQueryCache().subscribe, () => videoShown(queryClient))
  const { data: status, dataUpdatedAt } = useQuery({
    ...awayQuery(api),
    refetchInterval: (query) =>
      (query.state.data?.away ?? null) !== null || refused || queued || shown ? POLL_MS : false,
  })
  const wasAway = useRef(false)
  // What posts a waiting message, as of the latest drawing.
  const post = useRef<(message: WaitingMessage) => Promise<SendResult>>(async () => 'busy')
  useEffect(() => {
    post.current = async (message) => {
      let base: number
      try {
        base = (await queryClient.fetchQuery({ ...threadQuery(api, message.threadId), staleTime: 0 })).turns.length
      } catch (error) {
        if (isMissing(error)) return 'missing'
        throw error
      }
      const result = await live.send(message.threadId, message.text, base, {
        ...replyVoice(message.threadId, message.speak),
        attachments: message.attachments,
      })
      if (result === 'started') await turnOver(live, message.threadId)
      return result
    }
  })
  useEffect(() => {
    if (status === undefined) return
    if (status.away !== null) {
      wasAway.current = true
      waiting.settle()
      return
    }
    const back = waiting.settle() || wasAway.current
    wasAway.current = false
    void (async () => {
      if (back) {
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: featuresQuery(api).queryKey }),
          queryClient.invalidateQueries({ queryKey: voiceQuery(api).queryKey }),
        ])
      }
      await waiting.flush((message) => post.current(message))
    })()
    // Each read of the status, not only a change of it: a flush refused is tried again at the next.
  }, [status, dataUpdatedAt, waiting, queryClient, api])
}

/** Where the page keeps a job as it last read it: from its reads and its cancel. */
export const jobKey = (id: string) => ['job', id] as const

/** The backend does not know the job (404): reading it again will not bring it back. */
export const isMissing = (error: unknown): boolean => error instanceof ApiError && error.status === 404

/**
 * Takes in a job just read (a poll, or the answer to a cancel) for the chat `threadId`:
 * when it moves the job from waiting or working to an end, the chat is read again, once,
 * so its picture comes in the turn's attachments. The caller keeps it.
 */
export function tookJob(queryClient: QueryClient, api: Api, threadId: string, job: Job): Job {
  const kept = queryClient.getQueryData<Job>(jobKey(job.id))
  if (kept && isActive(kept) && !isActive(job)) {
    void queryClient.invalidateQueries({ queryKey: threadQuery(api, threadId).queryKey })
  }
  return job
}

/** A job as drawn: its newest copy, and whether the backend no longer knows it. */
export interface ShownJob {
  job: Job
  missing: boolean
}

/**
 * The jobs of one answer, as drawn: each the newest of its copy here (from the chat or the
 * turn's event) and the one the page keeps. A job waiting or working is read again about
 * once a second while it is on screen (the answer is drawn) and the page is visible;
 * reads stop at an end, and after a 404. A read that fails keeps the last copy and is
 * tried at the next beat.
 */
export function useJobs(threadId: string, jobs: Job[]): ShownJob[] {
  const { api } = useServices()
  const queryClient = useQueryClient()
  const reads = useQueries({
    queries: jobs.map((job) => ({
      queryKey: jobKey(job.id),
      queryFn: async () => tookJob(queryClient, api, threadId, await api.job(job.id)),
      initialData: job,
      enabled: isActive(job),
      retry: false,
      refetchInterval: (query: { state: { data: Job | undefined; error: unknown } }) =>
        query.state.data && isActive(query.state.data) && !isMissing(query.state.error) ? POLL_MS : false,
    })),
  })
  return jobs.map((job, index) => {
    const { data: kept, error } = reads[index]
    const shown = kept ? newestJob(job, kept) : job
    return { job: shown, missing: isActive(shown) && isMissing(error) }
  })
}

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
