import { describe, expect, it } from 'vitest'
import { needsReview, recentNames, reviewPrompt, suggestedWords } from '../src/core/spokenInput'
import type { VoiceFinal } from '../src/core/capture'

const heard: VoiceFinal = { text: 'Call Joy.', review: null, error: null, ms: 92 }
describe('spoken message repair', () => {
  it('only offers bounded candidates from the caller’s context', () => {
    expect(recentNames('Please call Nathan. Remind Lara to ask Nathan.')).toEqual(['Nathan', 'Lara'])
    expect(recentNames('Anne Bert Cath Dana Emil Fred Gina Hugo Ines')).toHaveLength(8)
    expect(recentNames('')).toEqual([])
  })
  it('stops for a draft, an open approval, or a requested review', () => {
    expect(needsReview(heard, { pending: false, draft: false })).toBe(false)
    expect(needsReview(heard, { pending: false, draft: true })).toBe(true)
    expect(needsReview(heard, { pending: true, draft: false })).toBe(true)
    expect(needsReview(heard, { pending: false, draft: false, review: true })).toBe(true)
  })
  it('keeps the proposed change short for a name or a time', () => {
    expect(suggestedWords('Call Jo tomorrow', 'Call Joy tomorrow')).toBe('Joy')
    expect(suggestedWords('Tomorrow attend to call home', 'Tomorrow at ten to call home')).toBe('at ten')
    expect(reviewPrompt({ ...heard, review: 'time' }, false)).toBe('Did I hear the time right?')
  })
  it('offers a repair regardless of user settings for an uncertain final', () => {
    for (const review of ['name', 'number', 'time', 'negation', 'unclear'] as const) {
      const final = { ...heard, review }
      expect(needsReview(final, { pending: false, draft: false, review: false })).toBe(true)
      expect(reviewPrompt(final, true)).toContain('request above')
      expect(reviewPrompt(final, false)).toContain('?')
    }
  })
})
