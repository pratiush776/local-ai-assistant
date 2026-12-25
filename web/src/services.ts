import { createContext, useCallback, useContext, useEffect, useRef, useSyncExternalStore } from 'react'
import {
  infiniteQueryOptions,
  queryOptions,
  useQueries,
  useQuery,
  useQueryClient,
  type InfiniteData,
  type QueryClient,
  type QueryKey,
} from '@tanstack/react-query'
import { useOutletContext } from 'react-router'
import { ApiError, type Api, type DesktopProfile, type ListQuery } from './core/api'
import { VoiceLane } from './core/beat'
import type { SaveWatch } from './core/chats'
import type { Day } from './core/day'
import type { LiveEntry, LiveTurns, SendOptions, SendResult } from './core/live'
import type { HandsFreeSession } from './core/handsfree'
import { READING_POLL_MS, stillReading } from './core/knowledge'
import { LIST_CEILING } from './core/lists'
import { MEETING, PROFILE, type MeetingLine } from './core/meeting'
import { allHeld, backFrom, lookOfShow, refKey, sameRef, type Look, type Looks } from './core/looks'
import { DRAFTS_TAB } from './core/mail'
import type { LocalPictures } from './core/tray'
import type { PrivateSession } from './core/private'
import type { Voice, VoiceState } from './core/voice'
import type { WaitingMessage, WaitingMessages } from './core/waiting'
import { isActive, newestJob, POLL_MS } from './core/jobs'
import { speaksReply } from './core/replies'
import { pictureIntent } from './core/pictures'
import { withoutMail, type LiveTurn } from './core/turn'
import { answeredPress, changeOf, failedPress, withUndo, type UndoPress } from './core/undo'
import type {
  AppId,
  AppInfo,
  Connection,
  FeatureName,
  Features,
  Items,
  Job,
  OpenItems,
  Ref,
  Show,
  ShowClosed,
  Status,
  Thread,
  ThreadSummary,
  Undo,
} from './core/types'

export interface Services {
  api: Api
  privateSession?: PrivateSession
  live: LiveTurns
  /** The chats this page asked to save to memory, to spot a saving that failed. */
  saves: SaveWatch
  /** How each place's island looks, and the place on the screen. */
  looks: Looks
  /** The microphone held to talk, and the spoken answers played. */
  voice: Voice
  /** The pictures of messages sent from this page, drawn from this device until the backend's are. */
  pictures: LocalPictures
  /** The messages sent while Splash is away rendering media, posted once it is back. */
  waiting: WaitingMessages
}

export const PrivateDoor = createContext<{
  start: () => void
  ended: boolean
  /** Today's composer checks for a draft locally. No message passes to the sidebar. */
  beforeStart: React.RefObject<(() => boolean) | null>
} | null>(null)
export const ServicesContext = createContext<Services | null>(null)

export function useServices(): Services {
  const services = useContext(ServicesContext)
  if (!services) throw new Error('useServices is used outside ServicesContext')
  return services
}

/** Keep authenticated media requests inside the private transport. */
export function useAttachmentUrl(threadId: string, id?: string): string {
  const { api, privateSession } = useServices()
  const url = id ? api.attachmentUrl(threadId, id) : ''
  const { data } = useQuery({
    queryKey: ['private-media', threadId, id],
    queryFn: () => privateSession!.media(url),
    enabled: !!(privateSession && url),
    staleTime: Infinity,
  })
  return privateSession ? data ?? '' : url
}

/** What the page (Shell) gives the screen it holds. */
export interface ShellContext {
  /** An app chosen from an Apps menu (the chats panel's, or the island's own): it opens on the screen. */
  openApp: (app: AppId) => void
  /** The page's place beside the screen, in the wide layout, for a source's panel; `null` until it is drawn. */
  sourceSlot: HTMLElement | null
  /** The first meeting's paper stands beside the chat on the screen: what is noted shows there. */
  onPaper: boolean
  /** That paper, once it is read. */
  paper: Paper | null
  /** The first meeting as it was just begun: by voice, or by typing. */
  opening: Opening | null
  /** Says how a meeting was just begun; `null` once its chat has taken it up. */
  setOpening: (opening: Opening | null) => void
}

/** How the first meeting was begun here, until its chat has taken it up. */
export interface Opening {
  threadId: string
  by: 'talk' | 'type'
  /** From the hello, which stands until the chat is on the screen. */
  hello?: boolean
  /** Its chat has been on the screen: leaving that lets it go. */
  reached?: boolean
}

/** The first meeting's paper, "About you", as the page draws it, and what the person does with it. */
export interface Paper {
  lines: MeetingLine[]
  /** They have said goodbye, and Splash has answered it. */
  over: boolean
  /** The paper is open as a sheet, in a narrow window. */
  sheet: boolean
  openSheet: (open: boolean) => void
  /** Takes the note of this id out of the notes. */
  takeOut: (id: string) => void
  /** Gives the note of this id other words. */
  reword: (id: string, text: string) => void
  /** Leaves the talk for Today. */
  seeDay: () => void
}

/** What the page (Shell) gives the screen it holds: the way to open an app, and the place of a source's panel. */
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

/** The island of `place` (a chat's id, or `NEW_CHAT`), redrawn as it changes; `null` while no app is open there. */
export function useLook(place: string): Look | null {
  const { looks } = useServices()
  return useSyncExternalStore(looks?.subscribe, () => looks.get(place), () => null)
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

/** How often the connections are read again while one signs in, in ms. */
const CONNECTIONS_POLL_MS = 1000

/** While a connection signs in, the connections are read again about once a second. */
const connectionsPoll = (connections: Connection[] | undefined): number | false =>
  connections?.some((connection) => connection.state === 'signing_in') ? CONNECTIONS_POLL_MS : false

/** The connections, as Settings lists them and Mail tells Gmail's from (`connectionsPoll`). */
export const connectionsQuery = (api: Api) =>
  queryOptions({
    queryKey: ['connections'],
    queryFn: api.connections,
    refetchInterval: (query) => connectionsPoll(query.state.data),
  })

/** Gmail is connected again: Mail's lists and emails the page asked for are read again. */
export function gmailConnected(queryClient: QueryClient): Promise<void> {
  return queryClient.invalidateQueries({ predicate: (query) => appOf(query.queryKey) === 'mail' })
}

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
 * Input belongs to the original message. Choose playback at delivery, including
 * after an async chat creation, queue flush or decision. Resumed turns need a
 * fresh playback session because there's no current microphone gesture.
 */
export function useReplyVoice(): (threadId: string, voiceInput: boolean, mode?: 'resume') => SendOptions {
  const { api, voice } = useServices()
  const queryClient = useQueryClient()
  useQuery(voiceQuery(api))
  useQuery(settingsQuery(api))
  return (threadId, voiceInput, mode) => {
    const ability = queryClient.getQueryData(voiceQuery(api).queryKey)
    const settings = queryClient.getQueryData(settingsQuery(api).queryKey)
    voice.sent()
    if (!ability?.speak || !settings || !speaksReply(settings.spoken_replies, voiceInput)) {
      voice.stopSpeaking()
      return { voiceInput }
    }
    if (!voiceInput || mode === 'resume') voice.preparePlayback(ability.sample_rate)
    const lane = new VoiceLane()
    return { speak: true, voiceInput, onEvent: voice.follow(threadId, lane), lane }
  }
}

export const threadsQuery = (api: Api) =>
  queryOptions({ queryKey: ['threads'], queryFn: api.threads })

export const threadQuery = (api: Api, id: string) =>
  queryOptions({
    queryKey: ['thread', id],
    queryFn: () => api.thread(id),
    // Recover brief interruptions without hiding manual retry for seven seconds.
    retryDelay: (attempt) => Math.min(250 * 2 ** attempt, 1000),
  })

export const statusQuery = (api: Api) => queryOptions({ queryKey: ['status'], queryFn: api.status })

/**
 * The status as read for whether Splash is away rendering media: a key of its own, so a
 * turn's "Waking up" never reads it.
 */
export const awayQuery = (api: Api) => queryOptions({ queryKey: ['away'], queryFn: api.status })

/** Even a small step can change an appointment or reveal a new note.
 * Clear the old app data and keep both cached status reads on Today's time. */
export function syncDemoClock(client: QueryClient, at: string) {
  for (const key of ['status', 'away']) {
    client.setQueryData<Status>([key], status => status?.demo_at ? { ...status, demo_at: at } : status)
  }
  return client.resetQueries({ predicate: ({ queryKey }) => appOf(queryKey) !== null })
}

/** Keep an edit from being mistaken for a video while it holds the chat model. */
const AWAY_PLACEHOLDER = {
  picture: 'Your message will wait for the picture',
  video: 'Message Splash: it waits for the video',
}

/**
 * Whether a message sent now waits instead of being posted: Splash is away rendering media
 * (as the status last read says, or a refusal since), or messages already wait (they go first).
 */
export function useMessagesWait(): { kind?: Job['kind']; placeholder?: string; waits: boolean } {
  const { api, waiting } = useServices()
  const { data: status } = useQuery(awayQuery(api))
  const refused = useSyncExternalStore(waiting.subscribe, waiting.refused)
  const queued = useSyncExternalStore(waiting.subscribe, waiting.all).length > 0
  const kind = status?.away?.kind
  return {
    kind,
    placeholder: kind ? AWAY_PLACEHOLDER[kind] : refused ? 'Your message will wait for Splash' : undefined,
    waits: !!kind || refused || queued,
  }
}

/**
 * A message the backend refused as away: it waits in line, and the status is read again,
 * so the page follows the render to its end.
 */
export function refusedAsAway(queryClient: QueryClient, api: Api, waiting: WaitingMessages): void {
  waiting.refuse()
  void queryClient.invalidateQueries({ queryKey: awayQuery(api).queryKey })
}

/** An active picture or video can temporarily pause chat and voice. */
function mediaShown(queryClient: QueryClient): boolean {
  return queryClient
    .getQueryCache()
    .findAll({ queryKey: ['job'] })
    .some((query) => {
      const job = query.state.data as Job | undefined
      return query.getObserversCount() > 0 && job !== undefined && isActive(job)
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
 * While the page is open, it follows whether Splash is away rendering media: the status is
 * read as the page opens, and about once a second while a media job is drawn and not ended,
 * while Splash is away, and while messages wait. When it is back, voice comes back on the
 * page (the features and the voice are read again, since they are read again by themselves
 * only while voice loads), then the waiting messages are posted in order, each once the
 * turn before it has ended. A page that is hidden does not read, so it posts them when it
 * is seen again.
 */
export function useAwayFollower(): void {
  const { api, live, waiting, voice } = useServices()
  const queryClient = useQueryClient()
  const replyVoice = useReplyVoice()
  const queued = useSyncExternalStore(waiting.subscribe, waiting.all).length > 0
  const refused = useSyncExternalStore(waiting.subscribe, waiting.refused)
  // A newly rendered result may create an attachment query during render.
  // Only a job event can change mediaShown. Notify the shell after React
  // finishes mounting the job and the attachment it produced.
  const subscribeJobs = useCallback((notify: () => void) => {
    let active = true
    const unsubscribe = queryClient.getQueryCache().subscribe(event => {
      if (event.query.queryKey[0] === 'job') queueMicrotask(() => { if (active) notify() })
    })
    return () => { active = false; unsubscribe() }
  }, [queryClient])
  const shown = useSyncExternalStore(subscribeJobs, () => mediaShown(queryClient))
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
      const foreground = voice.viewing(message.threadId) && !document.hidden
      const result = await live.send(message.threadId, message.text, base, {
        ...(foreground ? replyVoice(message.threadId, message.voiceInput, 'resume') : { voiceInput: message.voiceInput }),
        attachments: message.attachments,
        pasted: message.pasted,
        ...pictureIntent(message),
        screen: message.screen,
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
const isMissing = (error: unknown): boolean => error instanceof ApiError && error.status === 404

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
  putEmptyChat(api, queryClient, id)
  return id
}

/** A chat just made, in the page as the backend has it, until it is read. */
export function putEmptyChat(api: Api, queryClient: QueryClient, id: string, made?: Partial<Thread>): void {
  const empty: Thread = {
    thread_id: id,
    title: '',
    turns: [],
    running: false,
    naming: false,
    noting: false,
    memory: 'none',
    deleting: false,
    created_at: new Date().toISOString(),
    stats: { context_tokens: null, window_tokens: 0, turns: 0, summaries: 0 },
    ...made,
  }
  queryClient.setQueryData(threadQuery(api, id).queryKey, empty)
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
  const { api, privateSession } = useServices()
  const { data: thread, dataUpdatedAt: threadReadAt } = useQuery({
    ...threadQuery(api, threadId ?? ''),
    enabled: !!threadId,
  })
  const { data: list, dataUpdatedAt: listReadAt } = useQuery({ ...threadsQuery(api), enabled: !privateSession })
  const listed = list?.find((t) => t.thread_id === threadId)
  return { thread, latest: listed && thread && listReadAt > threadReadAt ? listed : thread }
}

/** A missing chat is an answer, not a hiccup: asking again will not bring it back. */
export function retryUnlessMissing(failureCount: number, error: Error): boolean {
  return !(error instanceof ApiError && error.status === 404) && failureCount < 3
}

/** A refusal (any 4xx: `not_connected`, a bad tab) is an answer too; a failure is tried again. */
function retryUnlessRefused(failureCount: number, error: Error): boolean {
  return !(error instanceof ApiError && error.status < 500) && failureCount < 3
}

/** How often each list the page keeps is read again, in ms: every 5 minutes. */
export const LIST_REFRESH_MS = 5 * 60_000

/** The apps the island holds, read once. */
export const appsQuery = (api: Api) => queryOptions({ queryKey: ['apps'], queryFn: api.apps, staleTime: Infinity })

/**
 * One list of an app (a tab, or search words), kept by the page as the batches it has
 * read: shown at once when it is opened, and read again then, and when the assistant
 * changes one of its items (`changed`). A tab is read again every 5 minutes and when the
 * window takes the focus too; a search is not, since each read of one goes to Gmail. A
 * list of Knowledge's is read again every 2 seconds while a file in it is being read
 * (`stillReading`). Its next batch is asked for up to `LIST_CEILING` rows.
 */
export const itemsQuery = (api: Api, app: AppId, ask: ListQuery) => {
  const search = 'q' in ask
  return infiniteQueryOptions({
    queryKey: ['items', app, ask],
    queryFn: ({ pageParam }) => api.items(app, ask, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (last: Items, pages: Items[]) =>
      pages.reduce((rows, page) => rows + page.rows.length, 0) >= LIST_CEILING ? null : last.next,
    refetchInterval:
      app === 'knowledge'
        ? (query) => (stillReading(rowsOf(query.state.data)) ? READING_POLL_MS : search ? false : LIST_REFRESH_MS)
        : search
          ? false
          : LIST_REFRESH_MS,
    refetchOnWindowFocus: !search,
    retry: retryUnlessRefused,
  })
}

/** An item of an app, open (Mail's email, a Knowledge item), kept as lists are. */
export const itemQuery = <A extends keyof OpenItems>(api: Api, app: A, id: string) =>
  queryOptions({
    queryKey: ['item', app, id],
    queryFn: () => api.item(app, id),
    refetchOnWindowFocus: true,
    retry: retryUnlessRefused,
  })

/** The questions waiting across the chats: read as the page opens, on focus, and after each turn. */
export const waitingQuery = (api: Api) => queryOptions({ queryKey: ['waiting'], queryFn: api.waiting })

/**
 * The rows a list holds, its batches one after another, up to the ceiling. An item in two
 * batches (the list moved between two reads) is held once, where it came first.
 */
export function rowsOf<R extends Items['rows'][number]>(data: InfiniteData<Items> | undefined): R[] {
  const held = new Set<string>()
  const rows = (data?.pages.flatMap((page) => page.rows) ?? []).filter((row) => {
    const key = refKey(row.ref)
    if (held.has(key)) return false
    held.add(key)
    return true
  })
  return rows.slice(0, LIST_CEILING) as R[]
}

/** A query key of an app's lists (`items`) or of its open items (`item`), or neither. */
const appOf = (key: QueryKey): string | null =>
  (key[0] === 'items' || key[0] === 'item') && typeof key[1] === 'string' ? key[1] : null

/**
 * The assistant (or a hand) changed `refs`: every list of an app that holds one of those
 * kinds (`apps`, as `/v0/apps` lists them, by their `kinds`; all of them while that is not
 * read) and those items are read again. The Clock lists reminders, so a reminder changed
 * reads it again too; Knowledge holds memories, people and files.
 */
export function invalidateRefs(queryClient: QueryClient, apps: AppInfo[] | undefined, refs: Ref[]): Promise<unknown> {
  const kinds = new Set(refs.map((ref) => ref.kind))
  const touched =
    apps === undefined
      ? null
      : new Set(apps.filter((info) => info.kinds.some((kind) => kinds.has(kind))).map((info) => info.app))
  const ids = new Set(refs.map((ref) => ref.id))
  return queryClient.invalidateQueries({
    predicate: ({ queryKey }) => {
      if (queryKey[0] === 'day') return kinds.has('event') || kinds.has('reminder')
      const app = appOf(queryKey)
      if (app === null || (touched !== null && !touched.has(app as AppId))) return false
      return queryKey[0] === 'items' || ids.has(queryKey[2] as string)
    },
  })
}

/**
 * Items of the app `app` were removed by hand (`refs`: a memory erased, a draft deleted):
 * they leave the lists the page keeps of it, so going back never shows them, and their
 * items kept open are dropped, not read again.
 */
export function itemsGone(queryClient: QueryClient, app: AppId, refs: Ref[]): void {
  queryClient.setQueriesData<InfiniteData<Items>>({ queryKey: ['items', app] }, (data) =>
    data === undefined
      ? data
      : {
          ...data,
          pages: data.pages.map((page) => ({
            ...page,
            rows: page.rows.filter((row) => !refs.some((ref) => sameRef(ref, row.ref))),
          })),
        },
  )
  for (const ref of refs) queryClient.removeQueries({ queryKey: ['item', app, ref.id], exact: true })
}

/**
 * Knowledge's items were changed by hand (`refs`, a memory corrected or erased): its lists
 * and every Knowledge item the page keeps are read again, since its items link one another
 * (a person's page names the memories that mention them). An item erased (`erased`) first
 * leaves the lists the page keeps, so going back never shows it, and is not read again.
 */
export function knowledgeChanged(
  queryClient: QueryClient,
  apps: AppInfo[] | undefined,
  refs: Ref[],
  erased: boolean,
): Promise<unknown> {
  if (erased) itemsGone(queryClient, 'knowledge', refs)
  // A correction, erasure or change of Space can withdraw a finding. Drop
  // the shared snapshot before reading it again, even if the read fails.
  // Leave the ordinary planner and its open form alone.
  const today = queryClient.getQueryData<Day>(['day', 0])
  return Promise.all([
    invalidateRefs(queryClient, apps, refs),
    queryClient.invalidateQueries({ queryKey: ['owner'] }),
    queryClient.invalidateQueries({ queryKey: ['item', 'knowledge'] }),
    (!today || today.morning) && queryClient.resetQueries({ queryKey: ['day', 0], exact: true }),
  ])
}

/**
 * The assistant changed `refs` (`changed`): the lists and items that hold them are read
 * again (`invalidateRefs`), and a list it showed, which is not read again, lets them go.
 */
export function assistantChanged(
  queryClient: QueryClient,
  apps: AppInfo[] | undefined,
  looks: Looks,
  refs: Ref[],
): Promise<unknown> {
  looks.dropRows(refs)
  if (refs.some(ref => ref.kind === 'memory')) return knowledgeChanged(queryClient, apps, refs, false)
  return invalidateRefs(queryClient, apps, refs)
}

/**
 * A change of the chat `threadId` was taken back, or could not be: its receipt, in the chat
 * as read, offers `undo` from now on, on the screen or not.
 */
export function changeUndone(queryClient: QueryClient, api: Api, threadId: string, requestId: string, undo: Undo): void {
  queryClient.setQueryData<Thread>(threadQuery(api, threadId).queryKey, (thread) => {
    if (!thread) return thread
    const turns = thread.turns.map((turn) => {
      const parts = withUndo(turn.parts, requestId, undo)
      return parts === turn.parts ? turn : { ...turn, parts }
    })
    return turns.some((turn, index) => turn !== thread.turns[index]) ? { ...thread, turns } : thread
  })
}

/**
 * The person pressed Undo on the receipt of the change `requestId`: it is taken back, and the
 * lists that hold its items are read again; so is the chat, where the receipt of an earlier
 * change of the same item may offer Undo again. Resolves with how the receipt stands.
 */
export async function undoChange(
  queryClient: QueryClient,
  api: Api,
  live: LiveTurns,
  looks: Looks,
  threadId: string,
  requestId: string,
): Promise<UndoPress> {
  let answer: Awaited<ReturnType<Api['undoChange']>>
  try {
    answer = await api.undoChange(threadId, requestId)
  } catch (error) {
    return failedPress(error)
  }
  changeUndone(queryClient, api, threadId, requestId, answer.undo)
  live.setUndo(threadId, requestId, answer.undo)
  void assistantChanged(queryClient, queryClient.getQueryData(appsQuery(api).queryKey), looks, answer.changed)
  void queryClient.invalidateQueries({ queryKey: threadQuery(api, threadId).queryKey })
  return answeredPress(answer.undo, answer.line)
}

/**
 * Mail's rows and open emails leave the page: the lists and emails it kept are emptied
 * (one on the screen is read again, and its refusal says so), every island showing an
 * email closes, and the lists of emails the assistant showed, in each
 * chat as read and in each live turn, keep their words but no email (`withoutMail`), so
 * Open on their turns' lines opens none. On a Gmail sign-out (`gmailSignedOut`), and whenever a
 * read of Mail is refused as not connected.
 */
export function forgetMail(queryClient: QueryClient, looks: Looks, live: LiveTurns): Promise<void> {
  looks.forgetMail()
  live.forgetMail()
  queryClient.setQueriesData<Thread>({ queryKey: ['thread'] }, (thread) => {
    if (!thread) return thread
    const turns = thread.turns.map((turn) => {
      const parts = withoutMail(turn.parts)
      return parts === turn.parts ? turn : { ...turn, parts }
    })
    return turns.some((turn, index) => turn !== thread.turns[index]) ? { ...thread, turns } : thread
  })
  return queryClient.resetQueries({
    predicate: (query) => appOf(query.queryKey) === 'mail' && query.state.data !== undefined,
  })
}

/** Gmail was signed out: every island showing Mail closes, and Mail leaves the page (`forgetMail`). */
export function gmailSignedOut(queryClient: QueryClient, looks: Looks, live: LiveTurns): Promise<void> {
  looks.closeApp('mail')
  return forgetMail(queryClient, looks, live)
}

/** A read the page kept failed: refused as not connected, Mail is forgotten (`forgetMail`). */
export function readFailed(
  queryClient: QueryClient,
  looks: Looks,
  live: LiveTurns,
  error: unknown,
  key: QueryKey,
): void {
  if (appOf(key) === 'mail' && error instanceof ApiError && error.status === 409 && error.error === 'not_connected') {
    void forgetMail(queryClient, looks, live)
  }
}

/**
 * A `show` for the chat `threadId`: drawn in its island only when it arrived live and that
 * chat is the one in view (the island then opens on it, its rows and its email shown at
 * once; a tab or search it shows takes its rows as its first batch, in place of any the
 * page kept, so the island holds the rows the answer numbers); otherwise it is opened again
 * from its turn's line (Open). True when it was drawn.
 *
 * The island closed (`ShowClosed`) closes it, and the focus stays where it is. Back from
 * the item open to the list it is on (`backFrom`) is the person's own back: the list as
 * the page holds it (ChatApp brings the row that was open into sight), its rows taken
 * from the show only when they differ from the page's (`allHeld`).
 */
export function showLive(
  queryClient: QueryClient,
  api: Api,
  looks: Looks,
  threadId: string,
  show: Show | ShowClosed,
  live: boolean,
): boolean {
  if (!live || looks.inView() !== threadId) return false
  if (show.app === null) {
    looks.set(threadId, null)
    return true
  }
  const before = looks.get(threadId)
  const back = backFrom(before, show)
  if (back !== null && before?.open) {
    const { list } = back
    const held = 'shown' in list ? list.shown.rows : rowsOf(queryClient.getQueryData(itemsQuery(api, show.app, list).queryKey))
    if (allHeld(show.rows, held)) {
      looks.set(threadId, back)
      return true
    }
  }
  const look = lookOfShow({ ...show, open: show.open?.ref ?? null })
  // Only Mail's email is opened by the assistant.
  if (show.open && show.app === 'mail') queryClient.setQueryData(itemQuery(api, show.app, show.open.ref.id).queryKey, show.open)
  const { list } = look
  if (!('shown' in list) && show.what) {
    const key = itemsQuery(api, show.app, list).queryKey
    queryClient.setQueryData(key, { pages: [{ rows: show.rows, next: show.next, what: show.what.label }], pageParams: [null] })
  }
  looks.set(threadId, look)
  return true
}

/**
 * Where a saved item lives, by its kind: its app, and the tab that lists it (none: the
 * first of the app's tabs that holds it). A kind not here opens nothing.
 */
const LIVES: Partial<Record<Ref['kind'], { app: AppId; tab?: string }>> = {
  event: { app: 'calendar' },
  reminder: { app: 'reminders' },
  person: { app: 'knowledge', tab: 'people' },
  memory: { app: 'knowledge', tab: 'memories' },
  draft: { app: 'mail', tab: DRAFTS_TAB },
}

/**
 * The assistant changed `refs` in the chat `threadId`: a change made in a turn the person
 * spoke, at once or with their yes, opens by itself where it lives, on the list that holds
 * it, its row lit once (`Look.lit`); a draft is opened. Until the first meeting's goodbye it
 * opens however they talk: that is its tour of the app. `turn` is the turn as the news of the
 * change left it: while it holds no change that is done, `refs` were put back, which opens
 * nothing. Only for the chat in view, live, and over no app that the person or a `show`
 * opened (`Looks.mayOpen`). The lists are read as they are after the change: an item in none
 * of them (deleted, or on a day no tab shows), or lists that can not be read, open nothing.
 * True when it was opened.
 */
export async function savedLive(
  queryClient: QueryClient,
  api: Api,
  looks: Looks,
  threadId: string,
  refs: Ref[],
  isLive: boolean,
  turn: LiveTurn,
): Promise<boolean> {
  const made = turn.parts.some((part) => changeOf(part)?.outcome === 'done')
  const ref = refs.find((each) => LIVES[each.kind])
  const lives = ref && LIVES[ref.kind]
  const meeting = queryClient.getQueryData<DesktopProfile>(PROFILE)?.meeting
  const shows = turn.voice_input || (meeting?.state === 'talking' && meeting.thread_id === threadId)
  if (!isLive || !made || !shows || !ref || !lives) return false
  const { app } = lives
  const may = () => looks.inView() === threadId && looks.mayOpen(threadId, app)
  if (!may()) return false
  try {
    const apps = await queryClient.fetchQuery(appsQuery(api))
    const tabs = lives.tab ? [lives.tab] : (apps.find((info) => info.app === app)?.tabs.map((tab) => tab.id) ?? [])
    for (const tab of tabs) {
      const read = await queryClient.fetchInfiniteQuery({ ...itemsQuery(api, app, { tab }), staleTime: 0, pages: LIST_CEILING })
      const row = rowsOf(read).find((each) => sameRef(each.ref, ref))
      if (!row) continue
      const open = looks.get(threadId)?.open
      if (!may() || (open && sameRef(open.ref, ref))) return false
      looks.openBySelf(threadId, {
        app,
        list: { tab },
        ...(ref.kind === 'draft' ? { open: { ref, pos: row.pos } } : { open: null, lit: ref }),
      })
      return true
    }
  } catch {
    // The receipt in the chat says what was saved: an app that can not be read stays closed.
  }
  return false
}

/** When the talk ends (the microphone of `talk` goes off), what opened by itself closes. Returns how to stop. */
export function closesWithTalk(looks: Looks, talk: Pick<HandsFreeSession, 'current' | 'subscribe'>): () => void {
  let before = talk.current()
  return talk.subscribe(() => {
    const now = talk.current()
    if (now === 'off' && before !== 'off') looks.closeOwn()
    before = now
  })
}

/**
 * The chat `threadId` is deleted: the page keeps nothing of it (the chat as read, its
 * island and the rows in it), and the questions that wait are read again, so a row its
 * question locked is free.
 */
export function chatDeleted(queryClient: QueryClient, api: Api, looks: Looks, threadId: string): void {
  queryClient.removeQueries({ queryKey: threadQuery(api, threadId).queryKey })
  looks.set(threadId, null)
  void queryClient.invalidateQueries({ queryKey: waitingQuery(api).queryKey })
  // The first meeting's paper goes with its chat, and where the meeting stands is read again.
  if (queryClient.getQueryData<DesktopProfile>(PROFILE)?.meeting.thread_id === threadId) {
    queryClient.removeQueries({ queryKey: MEETING })
    void queryClient.invalidateQueries({ queryKey: PROFILE })
  }
}

/**
 * The quiet line a hand change wrote into the chat `threadId`: drawn at once as the last
 * part of its latest turn, where the chat as read has it.
 */
export function addHandLine(queryClient: QueryClient, api: Api, threadId: string, line: string, refs: Ref[]): void {
  queryClient.setQueryData<Thread>(threadQuery(api, threadId).queryKey, (thread) => {
    const last = thread?.turns.at(-1)
    if (!thread || !last) return thread
    const turn = { ...last, parts: [...last.parts, { type: 'hand' as const, line, refs }] }
    return { ...thread, turns: [...thread.turns.slice(0, -1), turn] }
  })
}
