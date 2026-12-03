import type { Api } from './api'
import { readEvents } from './sse'
import { applyEvent, startTurn, type LiveTurn } from './turn'

/** The turn a chat is drawing from its event stream, until the chat is read again. */
export interface LiveEntry {
  /** Which send or join this is; a newer one in the same chat replaces it. */
  readonly key: number
  readonly turn: LiveTurn
  /** How many of the chat's recorded turns come before this one. */
  readonly base: number
}

export type SendResult = 'started' | 'busy' | 'missing'

export interface LiveHooks {
  /** The backend has the message (the `turn` event arrived). */
  turnStarted(threadId: string): void
  /** The turn is over: read the chat again. The live turn is dropped once this resolves. */
  turnEnded(threadId: string): Promise<void>
  /** The backend stopped answering in the middle of a turn. */
  unreachable(threadId: string): void
}

/** Consecutive failed attempts to reach a turn's stream before it is given up. */
const RETRIES = 5
const RETRY_DELAY_MS = 1000

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

/**
 * Drives the live turns of all chats: sends a message, joins a running turn, joins again
 * after a broken stream (`events?after={last id}`), and stops. The turn belongs to the
 * backend, so leaving a chat neither stops nor drops its stream.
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

  get = (threadId: string): LiveEntry | undefined => this.entries.get(threadId)

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  /**
   * Sends `text` as a new turn; it shows at once. Resolves when the backend has taken the
   * message ('started'), refused it because a turn already runs there ('busy'), or does
   * not know the chat ('missing'). The last two leave nothing on screen.
   */
  send(threadId: string, text: string, base: number): Promise<SendResult> {
    const clientId = crypto.randomUUID()
    const key = this.begin(threadId, text, base)
    // Sending the same client_id again joins the turn it already started (web/API.md).
    const open = () => this.api.send(threadId, text, clientId)
    return new Promise((resolve) => {
      void this.drive(threadId, key, open, resolve)
    })
  }

  /** Draws the turn already running in a chat, from its first event. */
  join(threadId: string, user: string, base: number): void {
    const key = this.begin(threadId, user, base)
    void this.drive(threadId, key, null, () => {})
  }

  /** Asks the backend to stop the chat's running turn; its stream then ends with `done`. */
  async stop(threadId: string): Promise<boolean> {
    return (await this.api.stop(threadId)).stopped
  }

  private begin(threadId: string, user: string, base: number): number {
    const key = ++this.lastKey
    this.put(threadId, { key, turn: startTurn(user), base })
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

      if (res?.status === 409 || res?.status === 404) {
        this.drop(threadId, key)
        report(res.status === 409 ? 'busy' : 'missing')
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
        const outcome = await this.consume(threadId, key, res.body)
        if (outcome === 'done') {
          // A turn refused as busy was never recorded: reading the chat again would take
          // your message off the screen. It stays, with its line and Try again.
          if (this.current(threadId, key)?.turn.stopped !== 'busy') {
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

  private async consume(
    threadId: string,
    key: number,
    body: ReadableStream<Uint8Array>,
  ): Promise<'done' | 'broken' | 'replaced'> {
    try {
      for await (const event of readEvents(body)) {
        const entry = this.current(threadId, key)
        if (!entry) return 'replaced'
        const turn = applyEvent(entry.turn, event)
        if (turn === entry.turn) continue // a replayed event
        this.put(threadId, { ...entry, turn })
        if (event.event === 'turn') this.hooks.turnStarted(threadId)
        if (turn.ended) return 'done'
      }
    } catch {
      // A stream that breaks mid-way is joined again from its last id by the caller.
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
