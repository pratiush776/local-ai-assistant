import { describe, expect, it } from 'vitest'
import { speaksReply, SPOKEN_REPLIES } from '../src/core/replies'

describe("Settings' spoken replies", () => {
  it('are offered as When I speak, Always, Never', () => {
    expect(SPOKEN_REPLIES).toEqual(['spoken', 'always', 'never'])
  })

  it('read a spoken message’s answer aloud, a typed one’s only under Always', () => {
    const table = SPOKEN_REPLIES.map((choice) => [
      choice,
      speaksReply(choice, true),
      speaksReply(choice, false),
    ])
    expect(table).toEqual([
      ['spoken', true, false],
      ['always', true, true],
      ['never', false, false],
    ])
  })
})
