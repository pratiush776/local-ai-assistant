import type {
  About,
  Attachment,
  AttachmentKind,
  Connection,
  DeleteResult,
  Models,
  ModelSwitch,
  SaveResult,
  Settings,
  Status,
  Thread,
  ThreadSummary,
  Turn,
  View,
  ViewAction,
  ViewResult,
} from './types'
import type { VoiceTimings } from './stopwatch'

/** One of the voices Splash can speak in: its name as saved, and as shown. */
export interface VoiceName {
  name: string
  label: string
}

/**
 * What the backend can do by voice: turn speech into words, read an answer aloud, the
 * sample rate of that speech (null when it can not speak), and the voices, styles and
 * paces it speaks in (empty when it can not speak).
 */
export interface VoiceAbility {
  listen: boolean
  speak: boolean
  sample_rate: number | null
  voices: VoiceName[]
  styles: string[]
  paces: string[]
}

const isVoiceName = (voice: unknown): voice is VoiceName =>
  typeof (voice as VoiceName | null)?.name === 'string' &&
  typeof (voice as VoiceName | null)?.label === 'string'

const strings = (list: unknown): string[] =>
  Array.isArray(list) ? list.filter((item): item is string => typeof item === 'string') : []

const KINDS: readonly string[] = ['image', 'audio', 'video'] satisfies AttachmentKind[]

const isAttachment = (item: unknown): item is Attachment =>
  typeof (item as Attachment | null)?.id === 'string' &&
  KINDS.includes((item as Attachment).kind) &&
  typeof (item as Attachment).media_type === 'string'

/** The attachments of a message as read: those of a kind the page draws; none when the list is not there. */
const attachments = (list: unknown): Attachment[] => (Array.isArray(list) ? list.filter(isAttachment) : [])

/** A turn as read, with both of its messages' attachment lists and the sentence it ended with. */
const readTurn = (turn: Turn): Turn => ({
  ...turn,
  user_attachments: attachments(turn.user_attachments),
  reply_attachments: attachments(turn.reply_attachments),
  ending: typeof turn.ending === 'string' ? turn.ending : null,
})

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

/**
 * The calls of web/API.md. `base` is the backend's origin; an empty string means the
 * page's own origin. The four streaming calls return the raw response, because their
 * status codes (204, 404, 409) are part of the conversation, not errors.
 */
export function createApi(base: string) {
  const url = (path: string) => base + path
  const thread = (id: string) => `/v0/threads/${encodeURIComponent(id)}`

  async function json<T>(path: string, init?: RequestInit): Promise<T> {
    const res = await fetch(url(path), init)
    if (!res.ok) {
      throw new ApiError(res.status, `${init?.method ?? 'GET'} ${path} answered ${res.status}`)
    }
    return (await res.json()) as T
  }

  return {
    status: () => json<Status>('/v0/status'),

    /** The models that can answer, and the one that does. */
    models: () => json<Models>('/v0/models'),

    /**
     * Switches the model that answers. Throws when the backend can not be reached or
     * refuses it for any reason but `busy`.
     */
    setModel: async (name: string): Promise<ModelSwitch> => {
      const path = '/v0/models/current'
      const res = await fetch(url(path), {
        method: 'PUT',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ model: name }),
      })
      if (res.ok) return 'switched'
      if (res.status === 409) {
        const body: unknown = await res.json().catch(() => null)
        if ((body as { error?: unknown } | null)?.error === 'busy') return 'busy'
      }
      throw new ApiError(res.status, `PUT ${path} answered ${res.status}`)
    },

    /** What Settings keeps that the page applies itself. */
    settings: () => json<Settings>('/v0/settings'),

    /** Changes some of the settings; the settings as they are now. */
    saveSettings: (change: Partial<Settings>) =>
      json<Settings>('/v0/settings', {
        method: 'PUT',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(change),
      }),

    /** The outside services this copy reads, and where each stands. */
    connections: async () =>
      (await json<{ connections: Connection[] }>('/v0/connections')).connections,

    /** Starts a connection's sign-in in the browser; the connection as it is now. */
    signIn: (name: string) =>
      json<Connection>(`/v0/connections/${encodeURIComponent(name)}/signin`, { method: 'POST' }),

    /** Signs a connection out; the connection as it is now. */
    signOut: (name: string) =>
      json<Connection>(`/v0/connections/${encodeURIComponent(name)}/signout`, { method: 'POST' }),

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
     * Sends a message, with the ids of the pictures uploaded for it (`attachments`); `speak`
     * when it was spoken, so its answer is read aloud too.
     */
    send: (id: string, text: string, clientId: string, speak?: boolean, attachments: string[] = []) =>
      fetch(url(`${thread(id)}/messages`), {
        method: 'POST',
        headers: { 'content-type': 'application/json', accept: 'text/event-stream' },
        body: JSON.stringify({
          text,
          client_id: clientId,
          ...(speak ? { speak: true } : {}),
          ...(attachments.length > 0 ? { attachments } : {}),
        }),
      }),

    /** Answers the question a turn waits on; the stream is the rest of that turn. */
    answer: (id: string, requestId: string, answer: 'yes' | 'no') =>
      fetch(url(`${thread(id)}/decisions/${encodeURIComponent(requestId)}`), {
        method: 'POST',
        headers: { 'content-type': 'application/json', accept: 'text/event-stream' },
        body: JSON.stringify({ answer }),
      }),

    events: (id: string, after: number) =>
      fetch(url(`${thread(id)}/events?after=${after}`), {
        headers: { accept: 'text/event-stream' },
      }),

    /**
     * A click in the chat's island, naming the `version` of the view it was made on
     * (`null` for `start`, which is made with no view). A refusal is an answer (`stale`,
     * `busy`); anything else that is not the new view (`null` only after `close`), the
     * backend not reached included, is `failed`.
     */
    view: async (id: string, click: ViewAction, version: number | null): Promise<ViewResult> => {
      let res: Response
      try {
        res = await fetch(url(`${thread(id)}/view`), {
          method: 'POST',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify(version === null ? click : { ...click, version }),
        })
      } catch {
        return { kind: 'failed' }
      }
      const body: unknown = await res.json().catch(() => null)
      if (res.ok) {
        const view = (body as { view?: View | null } | null)?.view
        if (view === null && click.action === 'close') return { kind: 'view', view: null }
        return view ? { kind: 'view', view } : { kind: 'failed' }
      }
      if (res.status === 409) {
        const reason = (body as { error?: unknown } | null)?.error
        if (reason === 'stale' || reason === 'busy') return { kind: reason }
      }
      return { kind: 'failed' }
    },

    stop: (id: string) => json<{ stopped: boolean }>(`${thread(id)}/stop`, { method: 'POST' }),

    /** The new-chat screen is open: the backend gets a new chat's first word ready. */
    prepare: async () => {
      await fetch(url('/v0/prepare'), { method: 'POST' })
    },

    /** What the backend can do by voice; nothing when it can not be asked. */
    voice: async (): Promise<VoiceAbility> => {
      try {
        const ability = await json<Partial<Record<keyof VoiceAbility, unknown>>>('/v0/voice')
        const rate = ability.sample_rate
        return {
          listen: ability.listen === true,
          speak: ability.speak === true,
          sample_rate: typeof rate === 'number' && rate > 0 ? rate : null,
          voices: Array.isArray(ability.voices) ? ability.voices.filter(isVoiceName) : [],
          styles: strings(ability.styles),
          paces: strings(ability.paces),
        }
      } catch {
        return { listen: false, speak: false, sample_rate: null, voices: [], styles: [], paces: [] }
      }
    },

    /** The words of a recorded clip (WAV), and the backend's time in speech-to-text. */
    transcribe: (wav: Blob) =>
      json<{ text: string; ms: number }>('/v0/voice/transcribe', {
        method: 'POST',
        headers: { 'content-type': 'audio/wav' },
        body: wav,
      }),

    /** The spoken answer of the message `clientId` sent in the chat: its own event stream. */
    speech: (id: string, clientId: string, signal: AbortSignal) =>
      fetch(url(`${thread(id)}/speech?client_id=${encodeURIComponent(clientId)}`), {
        headers: { accept: 'text/event-stream' },
        signal,
      }),

    /** The sample line in the voice Settings has: an event stream as a spoken answer's. */
    preview: (signal: AbortSignal) =>
      fetch(url('/v0/voice/preview'), {
        method: 'POST',
        headers: { accept: 'text/event-stream' },
        signal,
      }),

    /** A spoken turn's stopwatch, appended to the backend's file of them. */
    timings: async (record: VoiceTimings) => {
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
