import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, createApi } from '../src/core/api'
import { contextShare } from '../src/core/details'

/** Answers every fetch with `response` and records what was asked. */
function answer(response: () => Response) {
  const calls: { url: string; method: string | undefined }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, method: init?.method })
      return response()
    }),
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('deleteThread', () => {
  const api = createApi('http://backend')

  it('sends DELETE, with unsaved only when it is given', async () => {
    const calls = answer(() => new Response(null, { status: 204 }))
    await api.deleteThread('a b')
    await api.deleteThread('t', 'save')
    await api.deleteThread('t', 'discard')
    expect(calls).toEqual([
      { url: 'http://backend/v0/threads/a%20b', method: 'DELETE' },
      { url: 'http://backend/v0/threads/t?unsaved=save', method: 'DELETE' },
      { url: 'http://backend/v0/threads/t?unsaved=discard', method: 'DELETE' },
    ])
  })

  it.each([
    [204, null, { kind: 'deleted' }],
    [202, { memory: 'saving' }, { kind: 'saving' }],
    [404, { error: 'not_found' }, { kind: 'missing' }],
    [409, { error: 'not_saved' }, { kind: 'refused', reason: 'not_saved' }],
    [409, { error: 'saving' }, { kind: 'refused', reason: 'saving' }],
    [409, { error: 'busy' }, { kind: 'refused', reason: 'busy' }],
  ])('answers %i %j as %j', async (status, body, expected) => {
    answer(() => (body === null ? new Response(null, { status }) : Response.json(body, { status })))
    expect(await api.deleteThread('t')).toEqual(expected)
  })

  it('throws on an answer outside the contract', async () => {
    answer(() => Response.json({ error: 'something_else' }, { status: 409 }))
    await expect(api.deleteThread('t')).rejects.toBeInstanceOf(ApiError)
    answer(() => new Response('<html>', { status: 409 }))
    await expect(api.deleteThread('t')).rejects.toBeInstanceOf(ApiError)
    answer(() => Response.json({ error: 'forbidden' }, { status: 403 }))
    await expect(api.deleteThread('t')).rejects.toMatchObject({ status: 403 })
  })

  it('throws when the backend can not be reached', async () => {
    answer(() => {
      throw new TypeError('fetch failed')
    })
    await expect(api.deleteThread('t')).rejects.toThrow('fetch failed')
  })
})

describe("the ring's share", () => {
  const stats = (context_tokens: number | null, window_tokens = 16384) => ({
    context_tokens,
    window_tokens,
    turns: 1,
    summaries: 0,
  })

  it('is empty before the first answer', () => {
    expect(contextShare(stats(null))).toBeNull()
  })

  it('is 0 at no tokens, rounded in the middle, and capped at 100', () => {
    expect(contextShare(stats(0))).toBe(0)
    expect(contextShare(stats(5240))).toBe(32)
    expect(contextShare(stats(8111))).toBe(50) // 49.506…
    expect(contextShare(stats(20000))).toBe(100)
  })

  it('is empty when the window is unknown', () => {
    expect(contextShare(stats(100, 0))).toBeNull()
  })
})
