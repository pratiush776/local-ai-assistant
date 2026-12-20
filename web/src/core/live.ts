import type { Api } from './api'
import { BeatGate, type VoiceLane } from './beat'
import { readEvents } from './sse'
import type { Attachment, PictureIntent, Ref, MessageScreen, Show, ShowClosed, Turn, TurnEvent } from './types'
import { pictureIntent } from './pictures'
import { answerStart, applyEvent, joinStart, startTurn, withoutMail, type LiveTurn } from './turn'

/** The turn a chat is drawing from its event stream, until the chat is read again. */
export interface LiveEntry {
  /** Which send, join or answer this is; a newer one in the same chat replaces it. */
  readonly key: number
  readonly turn: LiveTurn
  /** How many of the chat's recorded turns come before this one. */
  readonly base: number
  /**
   * How many of the turn's parts were read back with the chat (a join, an answer); the
   * ones after them arrived live. A turn that starts from none is a message just sent.
   */
  readonly seeded: number
  /** How many of the turn's jobs were read back with the chat; the ones after them arrived live. */
  readonly seededJobs: number
  /** The question this entry answers, or `null` for a message sent or a turn joined. */
  readonly answered: string | null
}

/**
 * How the backend took a message or an answer: 'started', refused because a turn already
 * runs there ('busy'), refused because Splash is away making a video ('away'), a chat it
 * does not know ('missing'), or, for an answer only, a question that is no longer waiting
 * ('decided': the chat is read again).
 */
export type SendResult = 'started' | 'busy' | 'away' | 'missing' | 'decided'

/** How a message is sent. */
export interface SendOptions extends PictureIntent {
  /** Audio output and microphone input are independent preferences. */
  speak?: boolean
  voiceInput?: boolean
  /** The pictures uploaded for the message, which it carries. */
  attachments?: Attachment[]
  /** What is on the screen as it is sent (`null`: no app open): sent again with a retry. */
  screen?: MessageScreen | null
  /**
   * Told each event of the message's stream as it is drawn, with the client id the message
   * was sent with: the id its spoken answer is asked for by.
   */
  onEvent?: (event: TurnEvent, clientId: string) => void
  /**
   * The voice of the message's spoken answer, as the page plays it: the response's screen
   * change and words wait for its sound (`BeatGate`). Without it, the turn is not spoken.
   */
  lane?: VoiceLane
}

/** What a turn is drawn from: the message, its attachments and the parts, jobs and steps recorded for it. */
export type Recorded = PictureIntent & Pick<Turn, 'user' | 'voice_input' | 'user_attachments' | 'parts' | 'jobs' | 'steps'>

export interface LiveHooks {
  /** The backend has the message (the `turn` event arrived). */
  turnStarted(threadId: string): void
  /** The turn is over: read the chat again. The live turn is dropped once this resolves. */
  turnEnded(threadId: string): Promise<void>
  /** The backend stopped answering in the middle of a turn. */
  unreachable(threadId: string): void
  /**
   * The assistant showed a list or an item, or closed the app (`show`). `live`: on a
   * stream this page opened (a message, an answer) or joined again after it broke; not on
   * a turn joined from its start (`join`, after a reload), where it is history.
   */
  shown(threadId: string, show: Show | ShowClosed, live: boolean): void
  /** The assistant changed these items (`changed`). */
  changed(refs: Ref[]): void
}

/** Consecutive failed attempts to reach a turn's stream before it is given up. */
const RETRIES = 5
const RETRY_DELAY_MS = 1000

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

/** The `error` of a refusal's body (`{"error": "busy" | "away" | "decided"}`), if it names one. */
async function refusal(res: Response): Promise<unknown> {
  const body: unknown = await res.json().catch(() => null)
  return (body as { error?: unknown } | null)?.error
}

/**
 * Drives the live turns of all chats: sends a message, answers a question, joins a running
 * turn, joins again after a broken stream (`events?after={last id}`), and stops. The turn
 * belongs to the backend, so leaving a chat neither stops nor drops its stream.
 */
export class LiveTurns {
  private readonly api: Api
  private readonly hooks: LiveHooks
  private readonly entries = new Map<string, LiveEntry>()
  private readonly listeners = new Set<() => void>()
  private lastKey = 0

  constructor(api: Api, hooks: LiveHooks) {
    this.api = api
    this.hooks = hooks
  }

  /** Drop private turn payloads and prevent reconnects once their transport closes. */
  dispose(): void {
    this.entries.clear()
    this.listeners.clear()
  }

  get = (threadId: string): LiveEntry | undefined => this.entries.get(threadId)

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  /**
   * Sends `text` as a new turn; it shows at once. Resolves when the backend has taken the
   * message ('started'), refused it because a turn already runs there ('busy') or Splash
   * is away making a video ('away'), or does not know the chat ('missing'). All but the
   * first leave nothing on screen.
   */
  send(threadId: string, text: string, base: number, options: SendOptions = {}): Promise<SendResult> {
    const clientId = crypto.randomUUID()
    const attachments = options.attachments ?? []
    const { speak, voiceInput = false } = options
    const intent = pictureIntent(options)
    const key = this.begin(
      threadId,
      { user: text, voice_input: voiceInput, user_attachments: attachments, ...intent, parts: [], jobs: [], steps: [] },
      base,
    )
    const ids = attachments.map((attachment) => attachment.id)
    const screen = options.screen ?? null
    // Sending the same client_id again joins the turn it already started (web/API.md).
    const open = () => this.api.send(threadId, text, clientId, speak, ids, screen, { ...intent, voiceInput })
    const { onEvent, lane } = options
    const told = onEvent && ((event: TurnEvent) => onEvent(event, clientId))
    return new Promise((resolve) => {
      void this.drive(threadId, key, open, resolve, told, lane)
    })
  }

  /**
   * Draws the turn already running in a chat: from its recorded parts up to its last
   * question that is no longer waiting, then its events from the first (web/API.md). Its
   * steps all come from those events: the recorded ones of the run being joined are among
   * them again. The steps before that question are not, and show once the turn has ended
   * and the chat is read again.
   */
  join(threadId: string, turn: Recorded, base: number): void {
    const key = this.begin(threadId, { ...turn, parts: joinStart(turn.parts), steps: [] }, base)
    void this.drive(threadId, key, null, () => {})
  }

  /**
   * Answers a question of the recorded `turn` (the chat's last, `base` turns before it).
   * The turn is drawn on from that question at once: a yes reads `doing`, a no stays as
   * it is until its outcome comes; its steps so far all came before the question, and the
   * answer's own follow them. Resolves like a send; 'decided' (answered already, two
   * clicks or two tabs) reads the chat again, and 'busy' leaves the card as it was.
   */
  answer(
    threadId: string,
    requestId: string,
    answer: 'yes' | 'no',
    base: number,
    turn: Recorded,
    options: SendOptions = {},
  ): Promise<SendResult> {
    const parts = answerStart(turn.parts, requestId, answer)
    if (!parts) return Promise.reject(new Error(`no question ${requestId} in this turn`))
    const key = this.begin(threadId, { ...turn, parts }, base, requestId)
    const id = options.speak ? crypto.randomUUID() : undefined
    const open = () => id ? this.api.answer(threadId, requestId, answer, id) : this.api.answer(threadId, requestId, answer)
    const told = id && options.onEvent ? (event: TurnEvent) => options.onEvent?.(event, id) : undefined
    return new Promise((resolve) => {
      void this.drive(threadId, key, open, resolve, told, options.lane)
    })
  }

  /** Every live turn keeps no email in a list it showed (`withoutMail`). */
  forgetMail(): void {
    let changed = false
    for (const [threadId, entry] of this.entries) {
      const parts = withoutMail(entry.turn.parts)
      if (parts === entry.turn.parts) continue
      this.entries.set(threadId, { ...entry, turn: { ...entry.turn, parts } })
      changed = true
    }
    if (changed) this.emit()
  }

  /** Asks the backend to stop the chat's running turn; its stream then ends with `done`. */
  async stop(threadId: string): Promise<boolean> {
    return (await this.api.stop(threadId)).stopped
  }

  private begin(threadId: string, from: Recorded, base: number, answered: string | null = null): number {
    const key = ++this.lastKey
    this.put(threadId, {
      key,
      turn: {
        ...startTurn(from.user, from.parts, from.user_attachments, from.jobs, from.steps),
        voice_input: from.voice_input,
        ...pictureIntent(from),
      },
      base,
      seeded: from.parts.length,
      seededJobs: from.jobs.length,
      answered,
    })
    return key
  }

  private current(threadId: string, key: number): LiveEntry | undefined {
    const entry = this.entries.get(threadId)
    return entry?.key === key ? entry : undefined
  }

  private put(threadId: string, entry: LiveEntry): void {
    this.entries.set(threadId, entry)
    this.emit()
  }

  private drop(threadId: string, key: number): void {
    if (!this.current(threadId, key)) return
    this.entries.delete(threadId)
    this.emit()
  }

  private emit(): void {
    for (const listener of this.listeners) listener()
  }

  private async drive(
    threadId: string,
    key: number,
    open: (() => Promise<Response>) | null,
    report: (result: SendResult) => void,
    told?: (event: TurnEvent) => void,
    lane?: VoiceLane,
  ): Promise<void> {
    let failures = 0
    for (;;) {
      const entry = this.current(threadId, key)
      if (!entry) return
      const before = entry.turn.lastId

      let res: Response | null
      try {
        res =
          open && before === 0 ? await open() : await this.api.events(threadId, before)
      } catch {
        res = null // the backend could not be reached: tried again below
      }

      const refused = res?.status === 409 ? await refusal(res) : null
      if (refused === 'decided') {
        // The question was answered already: the chat as it is now says how.
        report('decided')
        await this.settle(threadId, key)
        return
      }
      if (res?.status === 409 || res?.status === 404) {
        this.drop(threadId, key)
        report(res.status === 404 ? 'missing' : refused === 'away' ? 'away' : 'busy')
        return
      }
      if (res?.status === 204) {
        // Nothing to join: the turn is over and recorded.
        report('started')
        await this.settle(threadId, key)
        return
      }
      if (res?.ok && res.body) {
        report('started')
        // A turn joined from its start is history; one this page opened is live, also when
        // joined again after its stream broke.
        const outcome = await this.consume(threadId, key, res.body, open !== null, told, lane)
        if (outcome === 'done') {
          // A message refused as busy was never recorded: reading the chat again would take
          // it off the screen. It stays, with its line and Try again. An answer refused as
          // busy leaves its question waiting in the record, so the chat is read again.
          const ended = this.current(threadId, key)
          if (ended?.turn.stopped !== 'busy' || ended.answered !== null) {
            await this.settle(threadId, key)
          }
          return
        }
        if (outcome === 'replaced') return
        if ((this.current(threadId, key)?.turn.lastId ?? before) > before) failures = 0
      } else if (res && !res.ok && res.status < 500) {
        // A refusal that asking again will not change.
        this.lose(threadId, key)
        report('started')
        return
      }

      failures += 1
      if (failures > RETRIES) {
        this.lose(threadId, key)
        report('started')
        return
      }
      await wait(RETRY_DELAY_MS)
    }
  }

  /**
   * Draws the events of a turn's stream as they come. On a stream this page opened, they
   * pass a `BeatGate` first, so a response's screen change and its words land together,
   * and with their sound when the turn is spoken (`lane`). Whatever it still holds when
   * the stream ends or breaks is drawn then, before the stream is joined again.
   */
  private async consume(
    threadId: string,
    key: number,
    body: ReadableStream<Uint8Array>,
    live: boolean,
    told?: (event: TurnEvent) => void,
    lane?: VoiceLane,
  ): Promise<'done' | 'broken' | 'replaced'> {
    const draw = (events: TurnEvent[]) => {
      const entry = this.current(threadId, key)
      if (!entry) return
      let turn = entry.turn
      const drawn: TurnEvent[] = []
      for (const event of events) {
        const next = applyEvent(turn, event)
        if (next === turn) continue // a replayed event
        turn = next
        drawn.push(event)
      }
      if (drawn.length === 0) return
      // One update for all of them: what was held lands in the same frame.
      this.put(threadId, { ...entry, turn })
      for (const event of drawn) {
        told?.(event)
        if (event.event === 'turn') this.hooks.turnStarted(threadId)
        if (event.event === 'show') this.hooks.shown(threadId, event.data, live)
        if (event.event === 'changed') this.hooks.changed(event.data.refs)
      }
    }
    const gate = live ? new BeatGate(lane ?? null, draw) : null
    try {
      for await (const event of readEvents(body)) {
        if (!this.current(threadId, key)) return 'replaced'
        if (gate) gate.admit(event)
        else draw([event])
        if (this.current(threadId, key)?.turn.ended) return 'done'
      }
    } catch {
      // A stream that breaks mid-way is joined again from its last id by the caller.
    } finally {
      gate?.close()
    }
    return 'broken'
  }

  /** The turn is over: read the chat again, then let the recorded turn take its place. */
  private async settle(threadId: string, key: number): Promise<void> {
    try {
      await this.hooks.turnEnded(threadId)
    } catch {
      // The chat could not be read again; the ended turn stays on screen as it is.
      return
    }
    this.drop(threadId, key)
  }

  /**
   * The backend could not be reached: end the turn here with the no-answer line. Nothing
   * recorded this ending, so the entry stays until the next send in the chat replaces it.
   */
  private lose(threadId: string, key: number): void {
    const entry = this.current(threadId, key)
    if (!entry) return
    const turn = { ...entry.turn, label: null, ended: true, stopped: 'model_error' }
    this.put(threadId, { ...entry, turn })
    this.hooks.unreachable(threadId)
  }
}
