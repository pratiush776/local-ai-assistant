import { describe, expect, it } from 'vitest'
import { needsReview } from '../src/core/spokenInput'

describe('the words read over before they are sent', () => {
  it('waits for a draft or a requested review, and for nothing else', () => {
    expect(needsReview({ draft: false })).toBe(false)
    expect(needsReview({ draft: true })).toBe(true)
    expect(needsReview({ draft: false, review: true })).toBe(true)
  })
})
