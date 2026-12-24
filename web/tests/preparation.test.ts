import { describe, expect, it, vi } from 'vitest'
import { createApi } from '../src/core/api'
import type { PrivateSession } from '../src/core/private'
import { choices, parseTopics, type Preparation } from '../src/core/preparation'

describe('daily look-up boundaries', () => {
  it('only forwards the hour and the approved topics', () => {
    const before: Preparation = { epoch: 4, topics: ['Public topic'], hour: 3, checked_at: null, state: 'ready' }
    expect(choices(before, { hour: 8 })).toEqual({ hour: 8, topics: ['Public topic'] })
    expect(choices(before, { topics: [] })).toEqual({ hour: 3, topics: [] })
  })
  it('keeps submitted search phrases separate and allows clearing all', () => {
    expect(parseTopics('  morning light\n\n plant care \n')).toEqual(['morning light', 'plant care'])
    expect(parseTopics('   ')).toEqual([])
    for (const invalid of ['ab', 'word\nWord', 'x'.repeat(101), 'one\ntwo\nthree\nfour']) {
      expect(parseTopics(invalid)).toBeUndefined()
    }
  })
  it('refuses private access to every daily setting', () => {
    const request = vi.fn()
    const api = createApi('', { request } as unknown as PrivateSession)
    expect(() => api.preparation.status()).toThrow(/private chat/)
    expect(() => api.preparation.save({ hour: 3, topics: [] })).toThrow(/private chat/)
    expect(() => api.preparation.run()).toThrow(/private chat/)
    expect(request).not.toHaveBeenCalled()
  })
})
