import type {
  About,
  AppId,
  AppInfo,
  Attachment,
  AttachmentKind,
  Away,
  Connection,
  DeleteResult,
  FeatureName,
  Features,
  FeatureSwitch,
  FileText,
  Items,
  Job,
  JobHold,
  JobState,
  OAuthClient,
  OpenItems,
  PictureIntent,
  PictureJob,
  Ref,
  SaveResult,
  MessageScreen,
  Settings,
  Status,
  Thread,
  ThreadSummary,
  Turn,
  VideoJob,
  VideoStage,
  VoiceReadiness,
  WaitingQuestion,
} from './types'
import type { Day, DayChange, FindingSource, MorningAction } from './day'
import type { ListenResult, Patience } from './capture'
import type { VoiceTimings } from './stopwatch'
import { pictureIntent } from './pictures'
import { PrivateSession } from './private'
import type { Preparation, PreparationChoices } from './preparation'
import { storageApi } from './storage'

import type { Meeting, NoteChange, OwnerNote } from './meeting'

export interface DesktopProfile {
  name: string
  meeting: Pick<Meeting, 'state' | 'thread_id'>
}

export interface FindingReply {
  answer: string
  sources: FindingSource[]
  record_reply?: 'update' | 'recall' | 'stop' | null
  can_keep?: boolean
  keep_token?: string | null
  clarify?: 'who' | 'which' | null
  reviewed_text?: string | null
}

/** One of the voices Splash can speak in: its name as saved, and as shown. */
export interface VoiceName {
  name: string
  label: string
}

/**
 * What the backend can do by voice: turn speech into words and read an answer aloud (both
 * only while voice is switched on and ready), where voice is (`state`, as the features
 * give it), the sample rate of its speech, and the voices, styles and paces it speaks in
 * (null and empty when this Mac has no speech-out engine).
 */
export interface VoiceAbility {
  streaming?: boolean
  listen: boolean
  speak: boolean
  state: VoiceReadiness
  sample_rate: number | null
  voices: VoiceName[]
  styles: string[]
  paces: string[]
}

const isVoiceName = (voice: unknown): voice is VoiceName =>
  typeof (voice as VoiceName | null)?.name === 'string' &&
  typeof (voice as VoiceName | null)?.label === 'string'

const VOICE_STATES: readonly string[] = ['off', 'loading', 'ready', 'away', 'failed'] satisfies VoiceReadiness[]

/** What the page knows of voice when the backend can not be asked: nothing it can do. */
const NO_VOICE: VoiceAbility = {
  listen: false,
  speak: false,
  state: 'off',
  sample_rate: null,
  voices: [],
  styles: [],
  paces: [],
}

/**
 * A refusal's body (`{"error": "<word>", "detail": "<text>"}`): its word, or `null` when it
 * names none, and the source's own words for it (`detail`, Gmail's), or `null`.
 */
async function refusal(res: Response): Promise<{ word: string | null; detail: string | null }> {
  const body = (await res.json().catch(() => null)) as { error?: unknown; detail?: unknown } | null
  const word = body?.error
  const detail = body?.detail
  return {
    word: typeof word === 'string' ? word : null,
    detail: typeof detail === 'string' && detail.trim() !== '' ? detail : null,
  }
}

/** The word of a refusal's body (`{"error": "<word>"}`), or `null` when it names none. */
async function refusalWord(res: Response): Promise<string | null> {
  return (await refusal(res)).word
}

/** The backend refused a voice call because voice is not switched on and ready (409 `voice_off`). */
export async function isVoiceOff(res: Response): Promise<boolean> {
  if (res.status !== 409) return false
  const body: unknown = await res.json().catch(() => null)
  return (body as { error?: unknown } | null)?.error === 'voice_off'
}

const strings = (list: unknown): string[] =>
  Array.isArray(list) ? list.filter((item): item is string => typeof item === 'string') : []

const KINDS: readonly string[] = ['image', 'audio', 'video'] satisfies AttachmentKind[]

const isAttachment = (item: unknown): item is Attachment =>
  typeof (item as Attachment | null)?.id === 'string' &&
  KINDS.includes((item as Attachment).kind) &&
  typeof (item as Attachment).media_type === 'string'

/** The attachments of a message as read: those of a kind the page draws; none when the list is not there. */
const attachments = (list: unknown): Attachment[] => (Array.isArray(list) ? list.filter(isAttachment) : [])

const JOB_STATES: readonly string[] = ['waiting', 'working', 'done', 'failed', 'cancelled'] satisfies JobState[]

const JOB_HOLDS: readonly string[] = ['turn', 'speech'] satisfies JobHold[]

const VIDEO_STAGES: readonly string[] = [
  'waiting',
  'reading',
  'drawing',
  'sharpening',
  'sound',
  'joining',
] satisfies VideoStage[]

/** The sentence of a failed job the backend gave none for, by its kind. */
const NOT_MADE = { picture: 'The picture could not be made.', video: 'The video could not be made.' }

const count = (value: unknown): number => (typeof value === 'number' && Number.isFinite(value) ? value : 0)

/**
 * A job as read: `null` for one of a kind or state the page does not know, as an
 * attachment of an unknown kind is dropped. Counts that are not numbers read as 0; a
 * video's stage the page does not know reads as the one its state says (`waiting`, or
 * `reading` once it works).
 */
export function readJob(item: unknown): Job | null {
  const job = item as Partial<Record<keyof PictureJob | keyof VideoJob, unknown>> | null
  const kind = job?.kind
  if (
    typeof job?.id !== 'string' ||
    (kind !== 'picture' && kind !== 'video') ||
    !JOB_STATES.includes(job.state as string)
  ) {
    return null
  }
  const state = job.state as JobState
  const attachment = isAttachment(job.attachment)
    ? { id: job.attachment.id, kind: job.attachment.kind, media_type: job.attachment.media_type }
    : null
  const ids = job.source_ids
  const shared = {
    id: job.id,
    ...(Array.isArray(ids) && ids.length && ids.every(id => typeof id === 'string' && id)
      ? { source_ids: ids }
      : {}),
    state,
    step: count(job.step),
    steps: count(job.steps),
    elapsed_s: typeof job.elapsed_s === 'number' && Number.isFinite(job.elapsed_s) ? job.elapsed_s : null,
    ahead: count(job.ahead),
    description: typeof job.description === 'string' ? job.description : '',
    attachment: state === 'done' ? attachment : null,
    error: state === 'failed' ? (typeof job.error === 'string' && job.error ? job.error : NOT_MADE[kind]) : null,
    held: state === 'waiting' && JOB_HOLDS.includes(job.held as string) ? (job.held as JobHold) : null,
    said: (state === 'done' || state === 'failed') && typeof job.said === 'string' && job.said ? job.said : null,
  }
  if (kind === 'picture') return { ...shared, kind, size: job.size as PictureJob['size'] }
  const stage = VIDEO_STAGES.includes(job.stage as string)
    ? (job.stage as VideoStage)
    : state === 'waiting'
      ? 'waiting'
      : 'reading'
  return {
    ...shared,
    kind,
    stage,
    ...(typeof job.source_job_id === 'string' && job.source_job_id ? { source_job_id: job.source_job_id } : {}),
    length_s: count(job.length_s),
    piece: count(job.piece),
    pieces: count(job.pieces),
  }
}

/** What Splash is away making, as `/v0/status` says it: `null` when it is not away, or says it in a shape the page does not know. */
function readAway(item: unknown): Away | null {
  const away = item as Partial<Record<keyof Away, unknown>> | null
  if (typeof away?.job_id !== 'string' || typeof away.thread_id !== 'string') return null
  if (away.kind !== 'video' && away.kind !== 'picture') return null
  return { job_id: away.job_id, thread_id: away.thread_id, kind: away.kind }
}

/** A turn's jobs as read: those the page knows; none when the list is not there. */
const jobs = (list: unknown): Job[] =>
  Array.isArray(list) ? list.map(readJob).filter((job): job is Job => job !== null) : []

/**
 * A turn as read, with both of its messages' attachment lists, its jobs, its steps and its
 * sources (none when a list is not there) and the sentence it ended with.
 */
const readTurn = (turn: Turn): Turn => ({
  ...turn,
  user_attachments: attachments(turn.user_attachments),
  reply_attachments: attachments(turn.reply_attachments),
  jobs: jobs(turn.jobs),
  steps: Array.isArray(turn.steps) ? turn.steps : [],
  sources: Array.isArray(turn.sources) ? turn.sources : [],
  ending: typeof turn.ending === 'string' ? turn.ending : null,
})

export class ApiError extends Error {
  readonly status: number
  /** The word of a refusal's body (`{"error": "not_connected"}`), when it names one. */
  readonly error: string | null
  /** The source's own words for a refusal (a refused send: what Gmail said), when it gave any. */
  readonly detail: string | null

  constructor(status: number, message: string, error: string | null = null, detail: string | null = null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.error = error
    this.detail = detail
  }
}

/** A list of an app, as asked for: one of its tabs (`null` for an app with none), or search words. */
/**
 * What a list asks the backend for: a tab, the person's search words, or both on a tab
 * whose search reads its own items alone (Knowledge's Spaces, web/API.md).
 */
export type ListQuery = { tab: string | null } | { q: string } | { tab: string; q: string }

/**
 * How a hand change was taken: made (the items it changed, and the quiet line written into
 * the chat, `null` when none was), or refused: a question waits on the item, a turn runs in
 * the chat, or Splash is away making a video.
 */
export type ActResult =
  | { kind: 'done'; changed: Ref[]; line: string | null }
  | { kind: 'refused'; reason: 'waiting' | 'busy' | 'away' }

/**
 * How a draft's send, or the person's answer to Gmail's own question about it, was taken:
 * as `ActResult`, a send made carrying a line for the person (`note`, `null` when none),
 * or waiting on the person's answer to Gmail's question (`asks`).
 */
export type SendResult =
  | { kind: 'done'; changed: Ref[]; line: string | null; note: string | null }
  | { kind: 'asks'; asks: { id: string; text: string; choices: string[] | null } }
  | { kind: 'refused'; reason: 'waiting' | 'busy' | 'away' }

/**
 * The calls of web/API.md. `base` is the backend's origin; an empty string means the
 * page's own origin. The four streaming calls return the raw response, because their
 * status codes (204, 404, 409) are part of the conversation, not errors.
 */
export function createApi(base: string, session?: PrivateSession) {
  const fetch = (url: string, init?: RequestInit) =>
    session ? session.request(url, init) : globalThis.fetch(url, init)
  const url = (path: string) => base + path
  const thread = (id: string) => `/v0/threads/${encodeURIComponent(id)}`
  const job = (id: string) => `/v0/jobs/${encodeURIComponent(id)}`
  const readable = (body: unknown): Job => {
    const read = readJob(body)
    if (!read) throw new Error('the backend answered with a job the page can not draw')
    return read
  }

  async function json<T>(path: string, init?: RequestInit): Promise<T> {
    const res = await fetch(url(path), init)
    if (!res.ok) {
      throw new ApiError(res.status, `${init?.method ?? 'GET'} ${path} answered ${res.status}`)
    }
    return (await res.json()) as T
  }

  /**
   * One `.../act` of the item `id`: the answer's body when it was taken, or a refusal named
   * in `ActResult`; any other refusal throws, carrying its word and, for a refused send,
   * what Gmail said (`detail`), when it said anything.
   */
  async function acted(
    name: AppId,
    id: string,
    action: string,
    threadId: string | null,
    text?: string,
    fields?: Readonly<Record<string, string>>,
    keepalive = false,
    items?: readonly string[],
    before?: readonly string[],
  ): Promise<
    | {
        kind: 'taken'
        body: {
          changed?: Ref[]
          line?: string | null
          note?: string | null
          asks?: { id?: unknown; text?: unknown; choices?: unknown }
        }
      }
    | { kind: 'refused'; reason: 'waiting' | 'busy' | 'away' }
  > {
    const path = `${app(name)}/items/${encodeURIComponent(id)}/act`
    const res = await fetch(url(path), {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      keepalive,
      body: JSON.stringify({
        action,
        ...(threadId === null ? {} : { thread_id: threadId }),
        ...(text === undefined ? {} : { text }),
        ...(fields === undefined ? {} : { fields }),
        ...(items === undefined ? {} : { items }),
        ...(before === undefined ? {} : { before }),
      }),
    })
    if (res.ok) return { kind: 'taken', body: await res.json() }
    const { word, detail } = await refusal(res)
    if (res.status === 409 && (word === 'waiting' || word === 'busy' || word === 'away')) {
      return { kind: 'refused', reason: word }
    }
    throw new ApiError(res.status, `POST ${path} answered ${res.status}`, word, detail)
  }

  /** As `json`, and a refusal's error word is kept on the `ApiError`. */
  async function read<T>(path: string, init?: RequestInit): Promise<T> {
    const res = await fetch(url(path), init)
    if (!res.ok) {
      const { word, detail } = await refusal(res)
      throw new ApiError(res.status, `${init?.method ?? 'GET'} ${path} answered ${res.status}`, word, detail)
    }
    return (await res.json()) as T
  }
  function preparation(path: string, method: 'GET' | 'POST' | 'PUT', body?: unknown, epoch?: number, signal?: AbortSignal) {
    if (session) throw new Error('Today preparation unavailable in private chat')
    const headers = new Headers()
    if (body !== undefined) headers.set('Content-Type', 'application/json')
    // Another tab can revoke a search or Knowledge grant while this one is open.
    if (epoch !== undefined) headers.set('If-Match', '"' + epoch + '"')
    return read<Preparation>('/v0/preparation' + path, {
      method, cache: 'no-store', signal, headers, body: JSON.stringify(body),
    })
  }
  const app = (name: AppId) => `/v0/apps/${encodeURIComponent(name)}`

  return {
    startPrivate: (expired: () => void) => PrivateSession.start(base, expired),
    storage: storageApi(session ? () => { throw new Error('Storage unavailable in private chat') } : url),
    preparation: {
      status: (signal?: AbortSignal) => preparation('', 'GET', undefined, undefined, signal),
      save: (choices: PreparationChoices, epoch?: number) => preparation('', 'PUT', choices, epoch),
      run: (epoch?: number) => preparation('/run', 'POST', undefined, epoch),
      project: (key: string, done: boolean, next_step?: string) => preparation('/project', 'POST', { key, done, next_step }),
    },
    day: (offset: 0 | 1, signal?: AbortSignal, overview?: boolean) =>
      read<Day>(`/v0/day?offset=${offset}${!offset && overview !== undefined ? '&overview=' + overview : ''}`, { signal, cache: 'no-store' }),
    askFinding: (revision: number, id: string, version: string, question: string, prior_report?: string) =>
      read<FindingReply>('/v0/day/ask', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ revision, id, version, question, prior_report }),
      }),
    changeMorning: (revision: number, action: MorningAction, live = false) =>
      read<Day>(live ? '/v0/day/schedule' : '/v0/day/morning', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(typeof action === 'string' ? { revision, action } : { revision, ...action }),
      }),
    changeDay: (change: DayChange) =>
      read<Day>('/v0/day', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(change),
      }),

    status: async (): Promise<Status> => {
      const status = await json<Status>('/v0/status')
      return { ...status, away: readAway(status.away) }
    },

    owner: () => json<{ notes: OwnerNote[] }>('/v0/owner', { cache: 'no-store' }),
    changeNote: (id: string, change: NoteChange) =>
      json<unknown>(`/v0/owner/${encodeURIComponent(id)}`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(change),
      }),

    profile: () => json<DesktopProfile>('/v0/profile', { cache: 'no-store' }),
    saveProfile: (change: { name: string }) =>
      json<DesktopProfile>('/v0/profile', {
        method: 'PUT',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(change),
      }),

    /** The first meeting and its paper, as they are now. */
    meeting: () => json<Meeting>('/v0/meeting', { cache: 'no-store' }),
    /** Begins the first meeting, or gives the open one. */
    beginMeeting: () => json<Meeting>('/v0/meeting', { method: 'POST' }),
    /** Ends a meeting not begun, or an open one, without its paper. */
    skipMeeting: () => json<Meeting>('/v0/meeting/skip', { method: 'POST' }),
    /** Takes a line off the paper; one no longer there is off it already. */
    takeOffLine: async (id: number): Promise<void> => {
      const path = `/v0/meeting/lines/${id}`
      const res = await fetch(url(path), { method: 'DELETE' })
      if (!res.ok && res.status !== 404) throw new ApiError(res.status, `DELETE ${path} answered ${res.status}`)
    },
    /** Keeps these lines as notes and ends the meeting; 409 when one is no longer there. */
    keepLines: (lines: number[]) =>
      json<Meeting>('/v0/meeting/keep', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ lines }),
      }),
    /** A line of the meeting's own, read aloud: an event stream as a spoken answer's. */
    meetingSpeech: (line: 'hello' | 'question', signal: AbortSignal) =>
      fetch(url('/v0/meeting/speech'), {
        method: 'POST',
        headers: { accept: 'text/event-stream', 'content-type': 'application/json' },
        body: JSON.stringify({ line }),
        signal,
      }),

    /** What Settings keeps that the page applies itself. */
    settings: () => json<Settings>('/v0/settings'),

    /** Changes some of the settings; the settings as they are now. */
    saveSettings: (change: Partial<Settings>) =>
      json<Settings>('/v0/settings', {
        method: 'PUT',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(change),
      }),

    /** Voice and pictures: installed, switched on, and where voice is. */
    features: () => json<Features>('/v0/features'),

    /**
     * Switches a feature on or off. Throws when the backend can not be reached or refuses
     * it for any reason but `busy`.
     */
    setFeature: async (name: FeatureName, on: boolean): Promise<FeatureSwitch> => {
      const path = `/v0/features/${name}`
      const res = await fetch(url(path), {
        method: 'PUT',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ on }),
      })
      if (res.ok) return (await res.json()) as Features
      if (res.status === 409) {
        const body: unknown = await res.json().catch(() => null)
        if ((body as { error?: unknown } | null)?.error === 'busy') return 'busy'
      }
      throw new ApiError(res.status, `PUT ${path} answered ${res.status}`)
    },

    /** The outside services this copy reads, and where each stands. */
    connections: async () =>
      (await json<{ connections: Connection[] }>('/v0/connections')).connections,

    /**
     * Starts a connection's sign-in in the browser (also to widen a connected one, which
     * stays connected until the new sign-in is granted); the connection as it is now. With
     * `client`, while no sign-in is kept, the connection keeps that client first and signs
     * in with it (its first sign-in, or another client in place of the kept one).
     */
    signIn: (name: string, client?: OAuthClient) =>
      read<Connection>(
        `/v0/connections/${encodeURIComponent(name)}/signin`,
        client
          ? { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(client) }
          : { method: 'POST' },
      ),

    /** Sends the browser to the sign-in page of the sign-in under way again. */
    signInAgain: (name: string) =>
      read<Connection>(`/v0/connections/${encodeURIComponent(name)}/signin/again`, { method: 'POST' }),

    /** Cancels the sign-in under way; the connection as it was before it. */
    cancelSignIn: (name: string) =>
      read<Connection>(`/v0/connections/${encodeURIComponent(name)}/signin/cancel`, { method: 'POST' }),

    /** Signs a connection out; the connection as it is now. */
    signOut: (name: string) =>
      read<Connection>(`/v0/connections/${encodeURIComponent(name)}/signout`, { method: 'POST' }),

    /** Where this copy keeps its data. */
    about: () => json<About>('/v0/about'),

    threads: async () => (await json<{ threads: ThreadSummary[] }>('/v0/threads')).threads,

    createThread: async () =>
      (await json<{ thread_id: string }>('/v0/threads', { method: 'POST' })).thread_id,

    thread: async (id: string): Promise<Thread> => {
      const read = await json<Thread>(thread(id))
      return { ...read, turns: read.turns.map(readTurn) }
    },

    /**
     * Uploads a picture to a chat, its type as its `Content-Type`; the attachment the
     * backend keeps. Throws when it is refused (413 too large, 415 not that type, 404 no
     * such chat) or the backend can not be reached.
     */
    upload: async (id: string, picture: Blob): Promise<Attachment> => {
      const path = `${thread(id)}/attachments`
      const res = await fetch(url(path), {
        method: 'POST',
        headers: { 'content-type': picture.type },
        body: picture,
      })
      if (res.status !== 201) throw new ApiError(res.status, `POST ${path} answered ${res.status}`)
      const { id: attachmentId, kind, media_type } = (await res.json()) as Attachment
      return { id: attachmentId, kind, media_type }
    },

    /** Where an attachment of a chat is read from. */
    attachmentUrl: (id: string, attachmentId: string) =>
      url(`${thread(id)}/attachments/${encodeURIComponent(attachmentId)}`),

    /**
     * Deletes a chat. A chat not yet in memory is deleted only with an explicit `unsaved`:
     * `save` saves it first (the backend answers 202 and deletes it after), `discard`
     * deletes it with nothing saved. Throws when the backend can not be reached or answers
     * outside the contract.
     */
    deleteThread: async (id: string, unsaved?: 'save' | 'discard'): Promise<DeleteResult> => {
      const path = thread(id) + (unsaved ? `?unsaved=${unsaved}` : '')
      const res = await fetch(url(path), { method: 'DELETE' })
      if (res.status === 204) return { kind: 'deleted' }
      if (res.status === 202) return { kind: 'saving' }
      if (res.status === 404) return { kind: 'missing' }
      if (res.status === 409) {
        const body: unknown = await res.json().catch(() => null)
        const reason = (body as { error?: unknown } | null)?.error
        if (reason === 'not_saved' || reason === 'saving' || reason === 'busy') {
          return { kind: 'refused', reason }
        }
      }
      throw new ApiError(res.status, `DELETE ${path} answered ${res.status}`)
    },

    /**
     * Saves a chat to memory now; the chat stays. Throws when the backend can not be reached
     * or answers outside the contract.
     */
    saveThread: async (id: string): Promise<SaveResult> => {
      const path = `${thread(id)}/save`
      const res = await fetch(url(path), { method: 'POST' })
      if (res.status === 202) return 'saving'
      if (res.status === 204) return 'nothing'
      if (res.status === 404) return 'missing'
      if (res.status === 409) {
        const body: unknown = await res.json().catch(() => null)
        if ((body as { error?: unknown } | null)?.error === 'busy') return 'busy'
      }
      throw new ApiError(res.status, `POST ${path} answered ${res.status}`)
    },

    /**
     * Send the message with any uploaded picture IDs. `speak` requests audio output.
     * `voiceInput` tells Splash the user spoke, regardless of playback preferences.
     * `pasted` holds the texts the person pasted into it, each as it stands in `text`.
     * Send `screen` even when no app is open (null). Clients without a screen omit it.
     */
    send: (
      id: string,
      text: string,
      clientId: string,
      speak?: boolean,
      attachments: string[] = [],
      screen: MessageScreen | null = null,
      options?: PictureIntent & { voiceInput?: boolean; open?: boolean; pasted?: string[] },
    ) =>
      fetch(url(`${thread(id)}/messages`), {
        method: 'POST',
        headers: { 'content-type': 'application/json', accept: 'text/event-stream' },
        body: JSON.stringify({
          text,
          client_id: clientId,
          ...(speak ? { speak: true } : {}),
          voice_input: options?.voiceInput === true,
          ...(options?.open ? { open: true } : {}),
          ...(options?.pasted?.length ? { pasted: options.pasted } : {}),
          ...(attachments.length > 0 ? { attachments } : {}),
          ...(attachments.length > 0 && pictureIntent(options)),
          screen,
        }),
      }),

    /** Answers the question a turn waits on; the stream is the rest of that turn. */
    answer: (id: string, requestId: string, answer: 'yes' | 'no', clientId?: string) =>
      fetch(url(`${thread(id)}/decisions/${encodeURIComponent(requestId)}`), {
        method: 'POST',
        headers: { 'content-type': 'application/json', accept: 'text/event-stream' },
        body: JSON.stringify({ answer, ...(clientId && { client_id: clientId }) }),
      }),

    /** What is said to an answer that does not count, read aloud: an event stream as a spoken answer's. */
    questionSpeech: (id: string, requestId: string, signal: AbortSignal) =>
      fetch(url(`${thread(id)}/decisions/${encodeURIComponent(requestId)}/speech`), {
        method: 'POST',
        headers: { accept: 'text/event-stream' },
        signal,
      }),

    events: (id: string, after: number) =>
      fetch(url(`${thread(id)}/events?after=${after}`), {
        headers: { accept: 'text/event-stream' },
      }),

    /** The apps the island holds, in the order the page lists them. */
    apps: async () => (await read<{ apps: AppInfo[] }>('/v0/apps')).apps,

    /**
     * One batch of an app's list: of a tab or search words (`ask`), after `cursor` (the
     * batch before's `next`). Throws an `ApiError` carrying the refusal's word
     * (`not_connected`, `unreachable`, …).
     */
    items: (name: AppId, ask: ListQuery, cursor: string | null = null): Promise<Items> => {
      const query = new URLSearchParams()
      if ('tab' in ask && ask.tab !== null) query.set('tab', ask.tab)
      if ('q' in ask) query.set('q', ask.q)
      if (cursor !== null) query.set('cursor', cursor)
      const search = query.toString()
      return read<Items>(`${app(name)}/items${search ? `?${search}` : ''}`)
    },

    /** The item `id` of an app, open (Mail's email or draft, a Knowledge item). Throws as `items` does. */
    item: <A extends keyof OpenItems>(name: A, id: string) =>
      read<OpenItems[A]>(`${app(name)}/items/${encodeURIComponent(id)}`),

    /**
     * A change made by hand to the item `id` (a reminder done or not done, edited or
     * deleted; an event edited or deleted; a memory corrected or erased; a draft edited or
     * deleted), with the chat in
     * view (`threadId`) for its quiet line, and the person's new words for an action that
     * takes them: a memory's (`text`), or each field of an edit (`fields`); and the ids of
     * the other items it acts with (`items`: Knowledge's things added to a space, or the
     * spaces a thing is in) and the original spaces (`before`) for a membership change.
     * A refusal named in `ActResult` is an answer; any other throws,
     * carrying its word (`unchanged`, `exists`, …) and, for a refused send, what Gmail said
     * (`detail`), when it said anything.
     */
    act: async (
      name: AppId,
      id: string,
      action: string,
      threadId: string | null,
      text?: string,
      fields?: Readonly<Record<string, string>>,
      items?: readonly string[],
      before?: readonly string[],
    ): Promise<ActResult> => {
      const taken = await acted(name, id, action, threadId, text, fields, false, items, before)
      if (taken.kind === 'refused') return taken
      return { kind: 'done', changed: taken.body.changed ?? [], line: taken.body.line ?? null }
    },

    /**
     * The text Splash read from the file `id` of Knowledge, for the page alone: whole, or
     * its first `limit` characters cut at a word (`cut`). Throws an `ApiError` carrying the
     * refusal's word (`being_read`, `not_read`, `not_found`).
     */
    fileText: (id: string, limit?: number): Promise<FileText> =>
      read<FileText>(
        `${app('knowledge')}/items/${encodeURIComponent(id)}/text${limit === undefined ? '' : `?limit=${limit}`}`,
      ),

    /** Where the bytes of the file `id` of Knowledge are saved from, as they were added. */
    originalUrl: (id: string): string => url(`${app('knowledge')}/items/${encodeURIComponent(id)}/original`),

    /**
     * The person's send of the draft `id` (with its fields as shown, `fields`), or their
     * answer to Gmail's own question about it (`answer`: the question's id, and Send or
     * Cancel, or the option picked where Gmail asks a choice), through `.../act`, with the chat in view (`threadId`). An answer may be sent
     * as the page goes away (`keepalive`). Refused as `act` is.
     */
    sendDraft: async (
      id: string,
      threadId: string | null,
      send:
        | { fields: Readonly<Record<string, string>> }
        | { answer: { id: string; accept: boolean; choice?: number } },
      keepalive = false,
    ): Promise<SendResult> => {
      const taken =
        'fields' in send
          ? await acted('mail', id, 'send', threadId, undefined, send.fields)
          : await acted(
              'mail',
              id,
              'send_answer',
              threadId,
              send.answer.id,
              // An option of Gmail's choice is named by its position, in figures.
              {
                answer: !send.answer.accept
                  ? 'cancel'
                  : send.answer.choice === undefined
                    ? 'send'
                    : String(send.answer.choice),
              },
              keepalive,
            )
      if (taken.kind === 'refused') return taken
      const { body } = taken
      const asks = body.asks
      if (asks && typeof asks.id === 'string' && typeof asks.text === 'string') {
        const listed: unknown = asks.choices
        const choices = Array.isArray(listed)
          ? listed.flatMap((option: unknown) => {
              const label = (option as { label?: unknown } | null)?.label
              return typeof label === 'string' ? [label] : []
            })
          : null
        return { kind: 'asks', asks: { id: asks.id, text: asks.text, choices } }
      }
      return { kind: 'done', changed: body.changed ?? [], line: body.line ?? null, note: body.note ?? null }
    },

    /**
     * Adds a file to Knowledge (`POST /v0/apps/knowledge/files`), with the chat in view
     * (`threadId`) for its quiet line: the file's ref, and the line written into the chat
     * (`null` when none was). Throws an `ApiError` carrying the refusal's word (`type`,
     * `too_big`, `empty`, `exists`, `busy`, `away`, …), or when the backend can not be reached.
     */
    addFile: async (file: File, threadId: string | null): Promise<{ changed: Ref[]; line: string | null }> => {
      const path = `${app('knowledge')}/files`
      const form = new FormData()
      form.append('file', file, file.name)
      if (threadId !== null) form.append('thread_id', threadId)
      const res = await fetch(url(path), { method: 'POST', body: form })
      if (res.ok) {
        const body = (await res.json()) as { changed?: Ref[]; line?: string | null }
        return { changed: body.changed ?? [], line: body.line ?? null }
      }
      throw new ApiError(res.status, `POST ${path} answered ${res.status}`, await refusalWord(res))
    },

    /**
     * Makes a space in Knowledge (`POST /v0/apps/knowledge/spaces`) with the person's
     * name and what it is for, with the chat in view (`threadId`) for its quiet line.
     * Refused as `act` is: busy or away is an answer; any other refusal (`text`, `exists`)
     * throws, carrying its word.
     */
    makeSpace: async (fields: { name: string; description: string }, threadId: string | null): Promise<ActResult> => {
      const path = `${app('knowledge')}/spaces`
      const res = await fetch(url(path), {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ ...fields, ...(threadId === null ? {} : { thread_id: threadId }) }),
      })
      if (res.ok) {
        const body = (await res.json()) as { changed?: Ref[]; line?: string | null }
        return { kind: 'done', changed: body.changed ?? [], line: body.line ?? null }
      }
      const word = await refusalWord(res)
      if (res.status === 409 && (word === 'busy' || word === 'away')) return { kind: 'refused', reason: word }
      throw new ApiError(res.status, `POST ${path} answered ${res.status}`, word)
    },

    /** The questions waiting across the chats, oldest first. */
    waiting: async () => (await read<{ waiting: WaitingQuestion[] }>('/v0/waiting')).waiting,

    stop: (id: string) => json<{ stopped: boolean }>(`${thread(id)}/stop`, { method: 'POST' }),

    /** Takes back what the message of the turn `turnId` changed in the notes about the person. */
    unnote: async (id: string, turnId: string): Promise<void> => {
      const path = `${thread(id)}/turns/${encodeURIComponent(turnId)}/unnote`
      const res = await fetch(url(path), { method: 'POST' })
      if (!res.ok) throw new ApiError(res.status, `POST ${path} answered ${res.status}`)
    },

    /** The message `clientId`, sent `open`, is to be forgotten: `taken` when it was, with all of its answer. */
    takeBack: (id: string, clientId: string) =>
      json<{ taken: boolean }>(`${thread(id)}/take-back`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ client_id: clientId }),
      }),

    /**
     * A job as it stands. Throws an `ApiError` (404 for a job the backend does not know)
     * when it is not read, and an `Error` for a job the page can not draw.
     */
    job: async (jobId: string): Promise<Job> => readable(await json<unknown>(job(jobId))),

    /** Cancels a job; the job as it stands after. Throws as `job` does. */
    cancelJob: async (jobId: string): Promise<Job> =>
      readable(await json<unknown>(`${job(jobId)}/cancel`, { method: 'POST' })),

    /** The new-chat screen is open: the backend gets a new chat's first word ready. */
    prepare: async () => {
      await fetch(url('/v0/prepare'), { method: 'POST' })
    },

    /**
     * The person is saying their next message in the chat (null: a new one): the backend
     * reads what is certain of it while they speak. If it can not be told, the first word
     * of the answer is only slower.
     */
    ahead(threadId: string | null, text: string, screen: MessageScreen | null): void {
      void fetch(url('/v0/ahead'), {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ thread_id: threadId, text, screen }),
      }).catch(() => {})
    },

    /** The next packet of what the microphone hears. `turn`: how a hands-free turn ends, and whether the last one goes on. */
    async listen(
      id: string, seq: number, mode: 'hold' | 'handsfree', pcm: ArrayBuffer, finish: boolean, signal: AbortSignal,
      turn: { patience?: Patience; reopen?: boolean } = {},
    ): Promise<ListenResult> {
      const query = new URLSearchParams({ seq: String(seq), mode, finish: String(finish) })
      if (turn.patience) query.set('patience', turn.patience)
      if (turn.reopen) query.set('reopen', 'true')
      const res = await fetch(url('/v0/voice/listen/' + encodeURIComponent(id) + '?' + query), {
        method: 'POST', signal, body: pcm, cache: 'no-store',
        headers: { 'content-type': 'application/octet-stream' },
      })
      if (!res.ok) {
        const err = await res.json().catch(() => null)
        throw new Error(err?.error === 'voice_off' ? 'voice_off' : res.status === 503 ? 'unavailable' : 'stream_failed')
      }
      return res.json()
    },
    async closeListen(id: string): Promise<void> {
      await fetch(url('/v0/voice/listen/' + encodeURIComponent(id)), {
        method: 'DELETE', cache: 'no-store', keepalive: true,
      })
    },
    /** What the backend can do by voice; nothing when it can not be asked. */
    voice: async (): Promise<VoiceAbility> => {
      try {
        const ability = await json<Partial<Record<keyof VoiceAbility, unknown>>>('/v0/voice')
        const rate = ability.sample_rate
        return {
          listen: ability.listen === true,
          ...(ability.streaming === true && { streaming: true }),
          speak: ability.speak === true,
          state: VOICE_STATES.includes(ability.state as string) ? (ability.state as VoiceReadiness) : 'off',
          sample_rate: typeof rate === 'number' && rate > 0 ? rate : null,
          voices: Array.isArray(ability.voices) ? ability.voices.filter(isVoiceName) : [],
          styles: strings(ability.styles),
          paces: strings(ability.paces),
        }
      } catch {
        return NO_VOICE
      }
    },

    /**
     * The words of a recorded clip (WAV), and the backend's time in speech-to-text;
     * `voice_off` while voice is not switched on and ready. Throws on any other refusal,
     * and when the backend can not be reached.
     */
    transcribe: async (wav: Blob): Promise<{ text: string; ms: number } | 'voice_off'> => {
      const path = '/v0/voice/transcribe'
      const res = await fetch(url(path), {
        method: 'POST',
        headers: { 'content-type': 'audio/wav' },
        body: wav,
      })
      if (res.ok) return (await res.json()) as { text: string; ms: number }
      if (await isVoiceOff(res)) return 'voice_off'
      throw new ApiError(res.status, `POST ${path} answered ${res.status}`)
    },

    /** The spoken answer of the message `clientId` sent in the chat: its own event stream. */
    speech: (id: string, clientId: string, signal: AbortSignal) =>
      fetch(url(`${thread(id)}/speech?client_id=${encodeURIComponent(clientId)}`), {
        headers: { accept: 'text/event-stream' },
        signal,
      }),

    /**
     * The spoken answer of the message `clientId` sent in the chat finished playing, or was
     * stopped: a picture or a video waiting for it may start.
     */
    speechPlayed: async (id: string, clientId: string) => {
      const path = `${thread(id)}/speech/played?client_id=${encodeURIComponent(clientId)}`
      const res = await fetch(url(path), { method: 'POST' })
      if (!res.ok) throw new ApiError(res.status, `POST ${path} answered ${res.status}`)
    },

    /** What Splash says of an ended job, read aloud: an event stream as a spoken answer's. */
    jobSpeech: (jobId: string, signal: AbortSignal) =>
      fetch(url(`/v0/jobs/${encodeURIComponent(jobId)}/speech`), {
        method: 'POST',
        headers: { accept: 'text/event-stream' },
        signal,
      }),

    /** The sample line in the voice Settings has: an event stream as a spoken answer's. */
    preview: (signal: AbortSignal, playful = false) =>
      fetch(url('/v0/voice/preview' + (playful ? '?playful=true' : '')), {
        method: 'POST',
        headers: { accept: 'text/event-stream' },
        signal,
      }),

    /** A spoken turn's stopwatch, appended to the backend's file of them. */
    timings: async (record: VoiceTimings) => {
      if (session) return
      const res = await fetch(url('/v0/voice/timings'), {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(record),
      })
      if (!res.ok) throw new ApiError(res.status, `POST /v0/voice/timings answered ${res.status}`)
    },
  }
}

export type Api = ReturnType<typeof createApi>
