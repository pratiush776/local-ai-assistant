import { describe, expect, it } from 'vitest'
import { needsReview, reviewPrompt } from '../src/core/spokenInput'

describe('the words read over before they are sent', () => {
  it('waits for a draft, an open approval, or a requested review, and for nothing else', () => {
    expect(needsReview({ pending: false, draft: false })).toBe(false)
    expect(needsReview({ pending: false, draft: true })).toBe(true)
    expect(needsReview({ pending: true, draft: false })).toBe(true)
    expect(needsReview({ pending: false, draft: false, review: true })).toBe(true)
  })
  it('names the open approval, or the message', () => {
    expect(reviewPrompt(true)).toContain('request above')
    expect(reviewPrompt(false)).toBe('Review your message')
  })
})
