import type { SendResult } from './live'
import type { Attachment, MessageScreen, PictureIntent } from './types'
import { pictureIntent } from './pictures'

/** A message sent while Splash was away making a video: it waits to be posted to its chat. */
export interface WaitingMessage extends PictureIntent {
  readonly key: number
  readonly threadId: string
  readonly text: string
  readonly attachments: Attachment[]
  readonly voiceInput: boolean
  /** The texts pasted into it, if any. */
  readonly pasted?: string[]
  /** What was on the screen as it was sent (an app open), which it carries when it is posted. */
  readonly screen: MessageScreen | null
}

/**
 * The messages sent while Splash is away making a video (web/API.md: the backend refuses a
 * message then, `409 away`), in the order they were sent, across chats. They are posted
 * in that order once it is back (`flush`), each after the turn of the one before has
 * ended. Kept by the page alone: a reload loses them.
 *
 * `refused` says a message or an answer was refused as away since the status was last
 * read: Splash is away, whatever a read made before it said.
 */
export class WaitingMessages {
  private messages: readonly WaitingMessage[] = []
  private refusedSince = false
  private lastKey = 0
  private flushing = false
  private readonly listeners = new Set<() => void>()

  /** Every message waiting, in order. The same list until it changes. */
  all = (): readonly WaitingMessage[] => this.messages

  refused = (): boolean => this.refusedSince

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  /** Puts a message at the end of the line. */
  add(
    threadId: string,
    text: string,
    options: PictureIntent & {
      attachments?: Attachment[]
      voiceInput?: boolean
      pasted?: string[]
      screen?: MessageScreen | null
    } = {},
  ): void {
    this.lastKey += 1
    const message = {
      key: this.lastKey,
      threadId,
      text,
      attachments: options.attachments ?? [],
      ...pictureIntent(options),
      voiceInput: options.voiceInput === true,
      ...(options.pasted && { pasted: options.pasted }),
      screen: options.screen ?? null,
    }
    this.set([...this.messages, message])
  }

  /** Takes a message out of the line (its × was pressed). */
  remove(key: number): void {
    this.set(this.messages.filter((message) => message.key !== key))
  }

  /** The backend refused a message or an answer as away. */
  refuse(): void {
    if (this.refusedSince) return
    this.refusedSince = true
    this.emit()
  }

  /** The status was read after the last refusal; true when there had been one. */
  settle(): boolean {
    const was = this.refusedSince
    if (was) {
      this.refusedSince = false
      this.emit()
    }
    return was
  }

  /**
   * Posts the messages in order with `send`, which resolves once the message's turn has
   * ended (or with the refusal). A message is out of the line while it is posted; refused
   * (away, busy) or not sent at all, it goes back to the front and the rest wait for the
   * next flush. A chat the backend does not know loses its messages. One flush at a time:
   * a second call while one runs does nothing.
   */
  async flush(send: (message: WaitingMessage) => Promise<SendResult>): Promise<void> {
    if (this.flushing) return
    this.flushing = true
    try {
      for (let next = this.messages[0]; next !== undefined; next = this.messages[0]) {
        this.set(this.messages.slice(1))
        let result: SendResult
        try {
          result = await send(next)
        } catch {
          result = 'busy' // not sent: tried again at the next flush
        }
        if (result === 'missing') {
          const gone = next.threadId
          this.set(this.messages.filter((message) => message.threadId !== gone))
        } else if (result !== 'started') {
          if (result === 'away') this.refuse()
          this.set([next, ...this.messages])
          return
        }
      }
    } finally {
      this.flushing = false
    }
  }

  private set(messages: readonly WaitingMessage[]): void {
    this.messages = messages
    this.emit()
  }

  private emit(): void {
    for (const listener of this.listeners) listener()
  }
}
