/**
 * A private chat's capability lives only here. Never put it in a URL, a query
 * key, router state or storage. Give the private screen its own transport, so
 * that a late request (including a voice or upload callback) can only go to
 * this session or fail. No retry can fall back to the regular profile.
 */
export class PrivateSession {
  readonly threadId: string
  readonly #token: string
  readonly #base: string
  readonly #expired: () => void
  readonly #abort = new AbortController()
  readonly #media = new Map<string, Promise<string>>()
  readonly #urls = new Set<string>()
  #updating?: Promise<void>
  #lastAction = Date.now()

  get lastAction(): number {
    return this.#lastAction
  }

  private constructor(base: string, token: string, threadId: string, expired: () => void) {
    this.#base = base
    this.#token = token
    this.threadId = threadId
    this.#expired = expired
  }

  static async start(base: string, expired: () => void): Promise<PrivateSession> {
    const res = await fetch(base + '/v0/private', {
      method: 'POST', cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer',
    })
    if (!res.ok) throw new Error('Private chat unavailable')
    const { token, thread_id } = await res.json()
    if (typeof token !== 'string' || !token.trim() || typeof thread_id !== 'string' || !thread_id) {
      throw new Error('Invalid private chat')
    }
    return new PrivateSession(base, token, thread_id, expired)
  }

  async request(url: string, init?: RequestInit): Promise<Response> {
    const signal = this.#abort.signal
    // Never race a Knowledge switch with the next turn. In particular, the
    // next question must not use Knowledge while the off request is in flight.
    if (init?.method === 'POST' && this.#updating) await this.#updating
    signal.throwIfAborted()
    if (!url.startsWith(this.#base + '/v0/')) throw new Error('Invalid private request')
    if ((init?.method === 'POST' && !url.includes('/v0/voice/listen/')) || init?.method === 'PATCH') this.#lastAction = Date.now()
    const headers = new Headers(init?.headers)
    headers.set('X-Splash-Private', this.#token)
    const response = await fetch(url, {
      ...init, headers, cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer',
      signal: init?.signal ? AbortSignal.any([signal, init.signal]) : signal,
    })
    if (!signal.aborted && response.status === 410) this.#expired()
    return response
  }

  async knowledge(knowledge: boolean): Promise<void> {
    if (this.#updating) throw new Error('Already changing Knowledge access')
    this.#updating = this.request(this.#base + '/v0/private', {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ knowledge }),
    }).then(res => {
      if (!res.ok) throw new Error('Knowledge access unchanged')
    }, error => {
      // A lost acknowledgment leaves read access unknown. End the session
      // instead of drawing an off state that could actually be on.
      if (!this.#abort.signal.aborted) this.#expired()
      throw error
    }).finally(() => { this.#updating = undefined })
    await this.#updating
  }

  /** Preview a local upload. Take responsibility for releasing even unsent files. */
  preview = (blob: Blob): string => {
    this.#abort.signal.throwIfAborted()
    const url = URL.createObjectURL(blob)
    this.#urls.add(url)
    return url
  }

  revoke = (url: string) => {
    if (this.#urls.delete(url)) URL.revokeObjectURL(url)
  }

  /** Media elements cannot supply a header. Fetch once and give them a blob URL. */
  media(url: string): Promise<string> {
    const existing = this.#media.get(url)
    if (existing) return existing
    const pending = this.request(url).then(async res => {
      if (!res.ok) throw new Error('Media unavailable')
      return this.preview(await res.blob())
    }).catch(error => {
      this.#media.delete(url)
      throw error
    })
    this.#media.set(url, pending)
    return pending
  }

  /** Revoke local access before waiting for server cleanup, even when offline. */
  async close(): Promise<void> {
    this.#abort.abort()
    this.#media.clear()
    for (const url of this.#urls) this.revoke(url)
    // Resource-timing names can include local resource IDs even with no-store.
    // Clear on entry to cleanup and after its final request, including offline.
    performance.clearResourceTimings?.()
    const res = await fetch(this.#base + '/v0/private', {
      method: 'DELETE', headers: { 'X-Splash-Private': this.#token },
      cache: 'no-store', keepalive: true, redirect: 'error', referrerPolicy: 'no-referrer',
    }).finally(() => performance.clearResourceTimings?.())
    if (!res.ok && res.status !== 410) throw new Error('Private cleanup unconfirmed')
  }
}
