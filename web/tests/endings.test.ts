import { describe, expect, it } from 'vitest'
import { ENDINGS, endingFor } from '../src/core/endings'

// The codes of "How a turn can end" in web/API.md, copied by hand: when the contract adds a
// code, add it here and the table must follow.
const API_CODES = [
  'cancelled',
  'cut_off',
  'time',
  'repeat',
  'empty',
  'model_error',
  'model_in_use',
  'model_missing',
  'context_overflow',
  'max_steps',
  'working_room',
  'needs_decision',
  'busy',
  'taken_back',
  'unsupported',
]

const NO_ANSWER = "I couldn't answer just now. Your Mac may be busy."

describe('the endings table', () => {
  it('has an entry for every code in API.md, and no other', () => {
    expect(Object.keys(ENDINGS).sort()).toEqual([...API_CODES].sort())
  })

  it.each([
    ['cancelled', 'You stopped this answer.', true],
    ['cut_off', 'This answer was cut off before it finished.', true],
    ['time', 'This took too long, so I stopped.', true],
    ['repeat', 'I got stuck repeating a step, so I stopped.', true],
    ['empty', NO_ANSWER, true],
    ['model_error', NO_ANSWER, true],
    ['model_in_use', 'Another Splash on this Mac is using the model. Close it, then try again.', true],
    ['model_missing', "My model isn't on this Mac, so I can't answer.", true],
    [
      'context_overflow',
      'This chat has grown too long for me to read. Start a new chat and ask again.',
      false,
    ],
    ['busy', "I'm still finishing something else in this chat.", true],
    ['unsupported', "I can't see pictures yet.", false],
  ])('`%s` reads "%s" (try again: %s)', (code, line, retry) => {
    expect(endingFor(code)).toEqual({ line, retry })
  })

  // A turn waiting on a question shows no line: its card says it. Of one taken back nothing is drawn.
  it.each(['max_steps', 'working_room', 'needs_decision', 'taken_back'])('`%s` shows no line', (code) => {
    expect(endingFor(code)).toBeNull()
  })

  it("reads the backend's own sentence where it wrote one, keeping whether to offer Try again", () => {
    const sentence = 'I can only look at pictures.'
    expect(endingFor('unsupported', sentence)).toEqual({ line: sentence, retry: false })
    expect(endingFor('unsupported', null)).toEqual({ line: "I can't see pictures yet.", retry: false })
    expect(endingFor(null, sentence)).toBeNull()
  })

  it('shows no line for a normal answer', () => {
    expect(endingFor(null)).toBeNull()
  })

  it.each(['brand_new_code', 'toString', '__proto__'])(
    'reads a code it does not know (`%s`) as model_error',
    (code) => {
      expect(endingFor(code)).toEqual({ line: NO_ANSWER, retry: true })
    },
  )
})
