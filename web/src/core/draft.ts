import type { Thread } from './types'

const STORAGE_KEY = 'splash-draft-chat'

function storedDraft(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY)
  } catch {
    return null // storage is blocked (a private window): no draft is remembered
  }
}

/**
 * The new-chat screen's draft chat: the one chat the apps opened on that screen live in,
 * made the first time an app is opened there (Shell), so that opening apps there makes no
 * pile of blank chats. The person has said nothing in it, so it is not a chat for the list
 * (the backend lists only chats with a message from the person). Their first message from
 * that screen goes into it and moves the page there; from then on it is a chat like any
 * other and no longer the draft (`forget`). Remembered on this device across a reload,
 * and checked at start (`restore`).
 */
export class DraftChat {
  private id: string | undefined = undefined
  private readonly listeners = new Set<() => void>()
  /** Settles once the draft remembered on this device has been checked (`restore`). */
  ready: Promise<void> = Promise.resolve()
  /** The draft being made, which a second ask waits for instead of making another. */
  private making: Promise<string> | null = null

  /** The draft chat's id, or `undefined` while there is none. */
  current = (): string | undefined => this.id

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  /**
   * At start: the draft remembered on this device is the draft again only if the backend
   * still has it and the person has said nothing in it (`read` reads that chat). Otherwise
   * it is forgotten, and so it is when it can not be read.
   */
  restore(read: (id: string) => Promise<Thread>): void {
    const stored = storedDraft()
    if (stored === null) return
    this.ready = read(stored).then(
      (thread) => (thread.turns.length === 0 ? this.set(stored) : this.forget()),
      () => this.forget(),
    )
  }

  /**
   * The draft chat, made with `create` and remembered when there is none. Asked again while
   * it is being made, the same chat comes, so an app opened and a picture attached at once
   * make one chat.
   */
  make(create: () => Promise<string>): Promise<string> {
    this.making ??= (async () => {
      try {
        await this.ready
        const id = this.id ?? (await create())
        this.remember(id)
        return id
      } finally {
        this.making = null
      }
    })()
    return this.making
  }

  remember(id: string): void {
    try {
      localStorage.setItem(STORAGE_KEY, id)
    } catch {
      // Storage is blocked: the draft holds until the page closes.
    }
    this.set(id)
  }

  forget(): void {
    try {
      localStorage.removeItem(STORAGE_KEY)
    } catch {
      // Storage is blocked: nothing was remembered.
    }
    this.set(undefined)
  }

  private set(id: string | undefined): void {
    if (id === this.id) return
    this.id = id
    for (const listener of this.listeners) listener()
  }
}
