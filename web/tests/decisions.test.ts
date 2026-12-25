import { describe, expect, it } from 'vitest'
import { copyText, receiptOf, replacedIds, shownParts, waitingDecision } from '../src/core/decisions'
import type { Outcome } from '../src/core/types'
import { asked, made, reminder, text } from './helpers'

const first = reminder('call_1')
const corrected = reminder('call_2', {
  replaces: 'call_1',
  rows: [
    { label: 'Reminder', value: 'Submit the receipt', was: null },
    { label: 'When', value: 'Thursday, December 10 at 5:00 PM', was: '4:00 PM' },
  ],
})

describe('drawing a turn from its parts', () => {
  it('keeps the parts in order, text and questions as they came', () => {
    const parts = [text('Sure.'), asked(first, 'done'), text('Done.')]
    expect(shownParts(parts, true, new Set())).toEqual(parts)
  })

  it('draws a waiting question in the last turn as the card', () => {
    const parts = [asked(first)]
    expect(shownParts(parts, true, new Set())).toEqual([asked(first)])
    expect(waitingDecision(shownParts(parts, true, new Set()))).toBe(first)
  })

  it('draws a waiting question in a turn that is no longer the last as left', () => {
    const shown = shownParts([asked(first)], false, new Set())
    expect(shown).toEqual([asked(first, 'left')])
    expect(waitingDecision(shown)).toBeUndefined()
  })

  it('draws a question a later one replaces as replaced, whether it read waiting or left', () => {
    const replaced = replacedIds([[asked(first)], [text('Sure.'), asked(corrected)]])
    expect(replaced).toEqual(new Set(['call_1']))
    expect(shownParts([asked(first)], false, replaced)).toEqual([asked(first, 'replaced')])
    expect(shownParts([asked(first, 'left')], false, replaced)).toEqual([asked(first, 'replaced')])
  })

  it('draws a question that a change made at once replaces as replaced', () => {
    const replaced = replacedIds([[asked(first)], [made(corrected)]])
    expect(shownParts([asked(first)], false, replaced)).toEqual([asked(first, 'replaced')])
  })

  it('leaves a change made at once as it is, in the last turn or an earlier one', () => {
    const parts = [made(first), text('Added.')]
    expect(shownParts(parts, true, new Set())).toEqual(parts)
    expect(shownParts(parts, false, new Set(['call_1']))).toEqual(parts)
    expect(waitingDecision(parts)).toBeUndefined()
    expect(copyText(parts)).toBe('Added.')
  })

  it('never turns an answered question into replaced or left', () => {
    const replaced = new Set(['call_1'])
    const answered: Outcome[] = ['doing', 'done', 'failed', 'uncertain', 'declined']
    for (const outcome of answered) {
      expect(shownParts([asked(first, outcome)], false, replaced)).toEqual([asked(first, outcome)])
    }
  })
})

describe('what the copy button copies', () => {
  it('copies the text parts, a blank line between two, and no question', () => {
    expect(copyText([text('I can add that.'), asked(first, 'done'), text('Done.')])).toBe('I can add that.\n\nDone.')
  })

  it('copies nothing from a turn that only asked', () => {
    expect(copyText([asked(first)])).toBe('')
  })
})

describe('the receipt that takes a card’s place', () => {
  it.each([
    ['failed', { look: 'alert', words: "Couldn't add the reminder." }],
    [
      'uncertain',
      {
        look: 'alert',
        words: 'This may not have happened: Splash stopped while doing it. Check before asking again.',
      },
    ],
    ['declined', { look: 'quiet', words: 'Not added.' }],
    ['left', { look: 'quiet', words: 'Not added: you sent a message instead.' }],
    ['replaced', { look: 'quiet', words: 'Not added: you changed it.' }],
  ] as const)('`%s` reads %j', (outcome, receipt) => {
    expect(receiptOf(first, outcome)).toEqual(receipt)
  })

  it('`done` gives the words and the rows’ values joined by ", "', () => {
    expect(receiptOf(corrected, 'done')).toEqual({
      look: 'done',
      words: 'Reminder added',
      values: 'Submit the receipt, Thursday, December 10 at 5:00 PM',
    })
  })

  it.each(['waiting', 'doing'] as const)('`%s` is still the card', (outcome) => {
    expect(receiptOf(first, outcome)).toBeNull()
  })
})
