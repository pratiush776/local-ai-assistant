import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../src/core/api'
import { DraftChat } from '../src/core/draft'
import type { Thread } from '../src/core/types'

const KEY = 'splash-draft-chat'

/** This device's storage, as a map. */
function storage(entries: Record<string, string> = {}) {
  const map = new Map(Object.entries(entries))
  return {
    map,
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => void map.set(key, value),
    removeItem: (key: string) => void map.delete(key),
  }
}

/** A chat as read, with `turns` turns from the person. */
function chat(id: string, turns: number): Thread {
  return {
    thread_id: id,
    title: '',
    turns: Array.from({ length: turns }, (_, i) => ({ turn_id: `t${i}`, user: 'hi', user_attachments: [], parts: [], reply_attachments: [], jobs: [], stopped: null, ending: null })),
    running: false,
    naming: false,
    memory: turns ? 'pending' : 'none',
    deleting: false,
    created_at: '2026-12-06T09:00:00Z',
    stats: { context_tokens: null, window_tokens: 0, turns, summaries: 0 },
    view: null,
  }
}

describe('the draft chat', () => {
  let stored: ReturnType<typeof storage>
  beforeEach(() => {
    stored = storage()
    vi.stubGlobal('localStorage', stored)
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('is none at first; remembered, it is the draft on this device, and forgotten, none again', () => {
    const draft = new DraftChat()
    const changes = vi.fn()
    draft.subscribe(changes)
    expect(draft.current()).toBeUndefined()
    draft.remember('d1')
    expect(draft.current()).toBe('d1')
    expect(stored.map.get(KEY)).toBe('d1')
    draft.forget()
    expect(draft.current()).toBeUndefined()
    expect(stored.map.has(KEY)).toBe(false)
    expect(changes).toHaveBeenCalledTimes(2)
  })

  it('is made once when asked for twice at once (an app opened, a picture attached), and kept after', async () => {
    const draft = new DraftChat()
    let made = 0
    const create = vi.fn(async () => `d${++made}`)
    const [first, second] = await Promise.all([draft.make(create), draft.make(create)])
    expect([first, second]).toEqual(['d1', 'd1'])
    expect(await draft.make(create)).toBe('d1')
    expect(create).toHaveBeenCalledTimes(1)
    expect(stored.map.get(KEY)).toBe('d1')
  })

  it('after a reload is the draft again while the backend has it and the person has said nothing in it', async () => {
    stored.map.set(KEY, 'd1')
    const draft = new DraftChat()
    const read = vi.fn(async (id: string) => chat(id, 0))
    draft.restore(read)
    expect(draft.current()).toBeUndefined() // until it is checked
    await draft.ready
    expect(read).toHaveBeenCalledWith('d1')
    expect(draft.current()).toBe('d1')
    expect(stored.map.get(KEY)).toBe('d1')
  })

  it('is not used again once a message has gone into it', async () => {
    stored.map.set(KEY, 'd1')
    const draft = new DraftChat()
    draft.restore(async (id) => chat(id, 1))
    await draft.ready
    expect(draft.current()).toBeUndefined()
    expect(stored.map.has(KEY)).toBe(false)
  })

  it('is not used again when the backend no longer has it, or can not be asked', async () => {
    for (const failure of [new ApiError(404, 'GET answered 404'), new TypeError('Failed to fetch')]) {
      stored.map.set(KEY, 'd1')
      const draft = new DraftChat()
      draft.restore(() => Promise.reject(failure))
      await draft.ready
      expect(draft.current()).toBeUndefined()
      expect(stored.map.has(KEY)).toBe(false)
    }
  })

  it('reads nothing when none is remembered, or the storage is blocked', async () => {
    const read = vi.fn(async (id: string) => chat(id, 0))
    const fresh = new DraftChat()
    fresh.restore(read)
    await fresh.ready
    vi.stubGlobal('localStorage', {
      getItem: () => {
        throw new Error('blocked')
      },
      setItem: () => {
        throw new Error('blocked')
      },
      removeItem: () => {
        throw new Error('blocked')
      },
    })
    const blocked = new DraftChat()
    blocked.restore(read)
    await blocked.ready
    expect(read).not.toHaveBeenCalled()
    // A draft made while the storage is blocked holds for this page.
    blocked.remember('d2')
    expect(blocked.current()).toBe('d2')
    blocked.forget()
    expect(blocked.current()).toBeUndefined()
  })
})
