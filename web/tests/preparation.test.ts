import { describe, expect, it, vi } from 'vitest'
import { createApi } from '../src/core/api'
import type { PrivateSession } from '../src/core/private'
import { choices, parseTopics, type Preparation } from '../src/core/preparation'

describe('daily preparation boundaries', () => {
  it('only forwards saved permissions, never derived project text', () => {
    const before: Preparation = {
      enabled: true, knowledge: true, topics: ['Public topic'], hour: 3, checked_at: null, state: 'ready', count: 1,
      projects: [{ key: 'project-a', action: 'Private action', done: false, next_step: 'Private evidence' }],
    }
    expect(choices(before, { hour: 8 })).toEqual({ enabled: true, knowledge: true, hour: 8, topics: ['Public topic'] })
  })
  it('keeps submitted search phrases separate and allows clearing all', () => {
    expect(parseTopics('  morning light\n\n plant care \n')).toEqual(['morning light', 'plant care'])
    expect(parseTopics('   ')).toEqual([])
    for (const invalid of ['ab', 'word\nWord', 'x'.repeat(101), 'one\ntwo\nthree\nfour']) {
      expect(parseTopics(invalid)).toBeUndefined()
    }
  })
  it('refuses private access to every daily setting and derived project', () => {
    const request = vi.fn()
    const api = createApi('', { request } as unknown as PrivateSession)
    expect(() => api.preparation.status()).toThrow(/private chat/)
    expect(() => api.preparation.save({ enabled: true, knowledge: false, hour: 3, topics: [] })).toThrow(/private chat/)
    expect(() => api.preparation.run()).toThrow(/private chat/)
    expect(() => api.preparation.project('project-id', true)).toThrow(/private chat/)
    expect(request).not.toHaveBeenCalled()
  })
})
