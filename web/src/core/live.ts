import type { Api } from './api'
import { BeatGate, type VoiceLane } from './beat'
import { readEvents } from './sse'
import type { Attachment, Part, PictureIntent, Ref, MessageScreen, Show, ShowClosed, Turn, TurnEvent, Undo } from './types'
import { pictureIntent } from './pictures'
import { answerStart, applyEvent, joinStart, startTurn, withoutMail, type LiveTurn } from './turn'
import { withUndo } from './undo'

/** The turn a chat is drawing from its event stream, until the chat is read again. */
export interface LiveEntry {
  /** Which send, join or answer this is; a newer one in the same chat replaces it. */
  readonly key: number
  /**
   * Which element draws it: its own `key`, or that of the message it grew from. A spoken
   * message the person goes on with is taken back and sent again with the rest, and stays
   * where it is on the screen.
   */
  readonly place: number
  /**
   * The person goes on with this message (`OpenMessage.grow`): its words and those heard
   * since, drawn in their place, with nothing of its answer. `null`: as it was sent.
   */
  readonly goesOn: string | null
  readonly turn: LiveTurn
  /** The backend said its turn is over: the chat, read again, holds it. */
  readonly over: boolean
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
  /** The texts pasted into the message, each as it stands in it. */
  pasted?: string[]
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
  /**
   * A message sent hands-free, without attachments: it can be taken back until its answer
   * reaches the person (web/API.md). Given the message as it is sent.
   */
  open?: (message: OpenMessage) => void
}

/** A message sent hands-free, for as long as it can be taken back. */
export interface OpenMessage {
  readonly text: string
  /**
   * Its answer has not reached the person: not a second of it has sounded (or, when it is
   * not spoken, no word of it is drawn), and no question, change or list of it is drawn.
   */
  readonly open: boolean
  /** Draws `text`, its words and those heard since, in its place, and nothing of its answer. */
  grow(text: string): void
  /** Asks the backend to forget it. True: it is as if never sent. False: it stands, drawn as it was. */
  takeBack(): Promise<boolean>
  /** Nobody listens for its rest any more: it stands. */
  close(): void
  /** Taken back, and nothing was added to it: it is sent as it was, its answer not spoken. */
  sendAgain(): void
  /** Taken back, and not wanted any more: it leaves the screen. */
  letGo(): void
}

/** What of an open message has reached the person. */
interface Opened {
  open: boolean
  /** Nothing of the answer will sound: its first words drawn are the answer. */
  silent: boolean
  /** Resolves once the message can not be taken back any more, or was. */
  readonly over: Promise<void>
  close(): void
}

function openedMessage(silent: boolean): Opened {
  let resolve = () => {}
  const over = new Promise<void>((done) => (resolve = done))
  const opened: Opened = {
    open: true,
    silent,
    over,
    close() {
      opened.open = false
      resolve()
    },
  }
  return opened
}

/** What a turn is drawn from: the message, its attachments and the parts, jobs and steps recorded for it. */
export type Recorded = PictureIntent &
  Pick<Turn, 'user' | 'pasted' | 'voice_input' | 'user_attachments' | 'parts' | 'jobs' | 'steps'>

export interface LiveHooks {
  /** The backend has the message (the `turn` event arrived). */
  turnStarted(threadId: string): void
  /**
   * The turn is over: read the chat again. Resolves with how many turns it has then, and
   * the live turn is dropped.
   */
  turnEnded(threadId: string): Promise<number>
  /** The backend stopped answering in the middle of a turn. */
  unreachable(threadId: string): void
  /**
   * The assistant showed a list or an item, or closed the app (`show`). `live`: on a
   * stream this page opened (a message, an answer) or joined again after it broke; not on
   * a turn joined from its start (`join`, after a reload), where it is history.
   */
  shown(threadId: string, show: Show | ShowClosed, live: boolean): void
  /**
   * The assistant changed these items (`changed`), in this chat; `live` as for `shown`.
   * `turn` is the turn as this event left it.
   */
  changed(threadId: string, refs: Ref[], live: boolean, turn: LiveTurn): void
  /** A change of an earlier turn of this chat was taken back in words (`undone`). */
  undone(threadId: string, requestId: string, undo: Undo): void
}

/** Consecutive failed attempts to reach a turn's stream before it is given up. */
const RETRIES = 5
const RETRY_DELAY_MS = 1000

/** How a turn ends whose message was taken back. */
const TAKEN_BACK = 'taken_back'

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
  /** The messages sent `open`, by the key of their entry. */
  private readonly opened = new Map<number, Opened>()
  /** The readings of a chat under way after a turn, by the key of its entry (`reread`). */
  private readonly readings = new Map<number, Promise<number | null>>()
  private readonly listeners = new Set<() => void>()
  private lastKey = 0

  constructor(api: Api, hooks: LiveHooks) {
    this.api = api
    this.hooks = hooks
  }

  /** Drop private turn payloads and prevent reconnects once their transport closes. */
  dispose(): void {
    for (const key of [...this.opened.keys()]) this.release(key)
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
   * first leave nothing on screen. A message taken back in this chat is replaced by it, in
   * its place. One that waited for the answer before goes out in the moment that one is
   * over: it shows once the chat was read again, or the exchange before would be nowhere.
   */
  async send(threadId: string, text: string, base: number, options: SendOptions = {}): Promise<SendResult> {
    const before = this.entries.get(threadId)
    if (before?.over && before.goesOn === null) base = (await this.reread(threadId, before.key)) ?? base
    const clientId = crypto.randomUUID()
    const attachments = options.attachments ?? []
    const { speak, voiceInput = false, pasted } = options
    const intent = pictureIntent(options)
    const key = this.begin(
      threadId,
      { user: text, pasted, voice_input: voiceInput, user_attachments: attachments, ...intent, parts: [], jobs: [], steps: [] },
      base,
    )
    const ids = attachments.map((attachment) => attachment.id)
    const screen = options.screen ?? null
    // Sending the same client_id again joins the turn it already started (web/API.md).
    const canBeTaken = !!options.open && voiceInput && ids.length === 0
    const open = () =>
      this.api.send(threadId, text, clientId, speak, ids, screen, { ...intent, voiceInput, pasted, open: canBeTaken })
    const { onEvent, lane } = options
    const told = onEvent && ((event: TurnEvent) => onEvent(event, clientId))
    if (canBeTaken) this.watch(threadId, key, lane)
    const sent = new Promise<SendResult>((resolve) => {
      void this.drive(threadId, key, open, resolve, told, lane)
    })
    if (canBeTaken) options.open?.(this.message(threadId, key, clientId, text, sent, options))
    return sent
  }

  /** Follows what of the answer to the open message `key` reaches the person. */
  private watch(threadId: string, key: number, lane: VoiceLane | undefined): void {
    const opened = openedMessage(!lane)
    this.opened.set(key, opened)
    lane?.subscribe((cue) => {
      if (cue.kind !== 'heard' || !opened.open) return
      if (cue.any) return opened.close()
      opened.silent = true
      this.reached(threadId, key)
    })
  }

  /** Closes an open message once what is drawn of its answer has reached the person. */
  private reached(threadId: string, key: number): void {
    const opened = this.opened.get(key)
    const turn = this.current(threadId, key)?.turn
    if (!opened?.open || !turn) return
    const drawn = (type: Part['type']) => turn.parts.some((part) => part.type === type)
    if (
      drawn('decision') ||
      drawn('change') ||
      drawn('shown') ||
      (opened.silent && (drawn('text') || turn.ended))
    ) {
      opened.close()
    }
  }

  private message(
    threadId: string,
    key: number,
    clientId: string,
    text: string,
    sent: Promise<SendResult>,
    options: SendOptions,
  ): OpenMessage {
    const opened = this.opened.get(key)!
    let taken: Promise<boolean> | undefined
    // Neither has anything to do for a message that stands, or that another has replaced.
    const once = (act: () => unknown) =>
      void taken?.then((yes) => {
        if (yes && this.current(threadId, key)) act()
      })
    return {
      text,
      get open() {
        return opened.open
      },
      grow: (words) => {
        const entry = this.current(threadId, key)
        if (entry && entry.goesOn !== words) this.put(threadId, { ...entry, goesOn: words })
      },
      close: () => opened.close(),
      takeBack: () => (taken ??= this.takeBack(threadId, key, clientId, sent)),
      sendAgain: () =>
        once(() =>
          this.send(threadId, text, 0, {
            ...options, speak: undefined, onEvent: undefined, lane: undefined, open: undefined,
          }),
        ),
      letGo: () => once(() => this.reread(threadId, key)),
    }
  }

  private async takeBack(threadId: string, key: number, clientId: string, sent: Promise<SendResult>): Promise<boolean> {
    const opened = this.opened.get(key)!
    opened.open = false
    let taken = false
    try {
      // Asked before the backend has the message, it would know nothing to forget.
      taken = (await sent) === 'started' && (await this.api.takeBack(threadId, clientId)).taken
    } catch {
      // Not answered: the turn's own stream may still have said it (below).
    }
    const entry = this.current(threadId, key)
    if (entry) {
      taken ||= entry.turn.stopped === TAKEN_BACK
      this.put(threadId, taken
        ? {
            ...entry,
            goesOn: entry.goesOn ?? entry.turn.user,
            turn: { ...startTurn(entry.turn.user), voice_input: entry.turn.voice_input, ended: true, stopped: TAKEN_BACK },
          }
        : { ...entry, goesOn: null })
    }
    opened.close()
    return taken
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

  /** The receipt of the change `requestId` in the chat's live turn, if it is there, offers `undo` from now on. */
  setUndo(threadId: string, requestId: string, undo: Undo): void {
    const entry = this.entries.get(threadId)
    if (!entry) return
    const parts = withUndo(entry.turn.parts, requestId, undo)
    if (parts !== entry.turn.parts) this.put(threadId, { ...entry, turn: { ...entry.turn, parts } })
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
    const before = this.entries.get(threadId)
    // The message taken back is in no reading of the chat: its rest goes where it stood.
    const grown = before !== undefined && before.goesOn !== null ? before : null
    if (before) this.release(before.key)
    this.put(threadId, {
      key,
      place: grown?.place ?? key,
      goesOn: null,
      turn: {
        ...startTurn(from.user, from.parts, from.user_attachments, from.jobs, from.steps),
        voice_input: from.voice_input,
        ...(from.pasted && { pasted: from.pasted }),
        ...pictureIntent(from),
      },
      over: false,
      base: grown?.base ?? base,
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
    this.release(key)
    this.entries.delete(threadId)
    this.emit()
  }

  /** The message `key` is not on the screen any more: nothing waits on whether it is taken back. */
  private release(key: number): void {
    this.opened.get(key)?.close()
    this.opened.delete(key)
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
      if (!entry || entry.turn.stopped === TAKEN_BACK) return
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
      const drawn: { event: TurnEvent; turn: LiveTurn }[] = []
      for (const event of events) {
        const next = applyEvent(turn, event)
        if (next === turn) continue // a replayed event
        turn = next
        drawn.push({ event, turn })
      }
      if (drawn.length === 0) return
      // One update for all of them: what was held lands in the same frame.
      this.put(threadId, { ...entry, turn, over: drawn.some(({ event }) => event.event === 'done') })
      this.reached(threadId, key)
      for (const { event, turn: then } of drawn) {
        told?.(event)
        if (event.event === 'turn') this.hooks.turnStarted(threadId)
        if (event.event === 'show') this.hooks.shown(threadId, event.data, live)
        if (event.event === 'changed') this.hooks.changed(threadId, event.data.refs, live, then)
        if (event.event === 'undone') this.hooks.undone(threadId, event.data.request_id, event.data.undo)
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

  /**
   * The turn is over: once its message can not be taken back any more, the chat is read
   * again and the recorded turn takes its place. One taken back stays for its rest.
   */
  private async settle(threadId: string, key: number): Promise<void> {
    await this.opened.get(key)?.over
    const entry = this.current(threadId, key)
    if (!entry || (entry.goesOn !== null && entry.turn.stopped === TAKEN_BACK)) return
    await this.reread(threadId, key)
  }

  /**
   * Reads the chat again, once however many ask, and drops the live turn. Resolves with how
   * many turns the chat has, or null when it could not be read: the ended turn then stays
   * on screen as it is.
   */
  private reread(threadId: string, key: number): Promise<number | null> {
    const under = this.readings.get(key)
    if (under) return under
    const reading = this.hooks.turnEnded(threadId).then(
      (turns) => {
        this.drop(threadId, key)
        return turns
      },
      () => null,
    ).finally(() => this.readings.delete(key))
    this.readings.set(key, reading)
    return reading
  }

  /**
   * The backend could not be reached: end the turn here with the no-answer line. Nothing
   * recorded this ending, so the entry stays until the next send in the chat replaces it.
   */
  private lose(threadId: string, key: number): void {
    const entry = this.current(threadId, key)
    if (!entry) return
    this.opened.get(key)?.close()
    const turn = { ...entry.turn, label: null, ended: true, stopped: 'model_error' }
    this.put(threadId, { ...entry, turn })
    this.hooks.unreachable(threadId)
  }
}
