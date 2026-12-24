import { describe, expect, it } from 'vitest'
import { cardAnswer } from '../src/core/cardAnswer'
import { aboutMe, ABOUT_TAB, HEADINGS, keepId, redrawn, underHeadings, type DrawnLine, type MeetingLine } from '../src/core/meeting'

describe('About me', () => {
  it('treats only the local About me tab as owner review', () => {
    expect(aboutMe({ app: 'knowledge', list: { tab: ABOUT_TAB }, open: null })).toBe(true)
    expect(aboutMe({ app: 'knowledge', list: { q: ABOUT_TAB }, open: null })).toBe(false)
    expect(aboutMe({ app: 'mail', list: { tab: ABOUT_TAB }, open: null })).toBe(false)
    expect(aboutMe(null)).toBe(false)
  })
})

const line = (id: number, heading: MeetingLine['heading'], text = `line ${id}`): MeetingLine => ({ id, heading, text })

describe('the paper of the first meeting', () => {
  it('stands under its headings in their order, each only once it has a line', () => {
    const lines = [line(4, 'also'), line(3, 'mind'), line(1, 'name'), line(2, 'mind')]
    expect(underHeadings(lines).map(({ heading, lines }) => [heading, lines.map(({ id }) => id)]))
      .toEqual([['name', [1]], ['mind', [3, 2]], ['also', [4]]])
    expect(underHeadings([line(1, 'open'), line(2, 'also')]).map(({ heading }) => HEADINGS[heading])).toEqual(['Also', 'Still open'])
    expect(underHeadings([])).toEqual([])
  })

  it('writes in what is new or reworded, and lets what is gone leave from its place', () => {
    const drawn: DrawnLine[] = [{ ...line(1, 'name'), is: 'still' }, { ...line(2, 'mind'), is: 'still' }]
    expect(redrawn(drawn, [line(1, 'name'), line(2, 'mind')])).toBe(drawn)
    const next = redrawn(drawn, [line(2, 'mind', 'other words'), line(3, 'day')])
    expect(next.map(({ id, is, text }) => [id, is, text]))
      .toEqual([[1, 'gone', 'line 1'], [2, 'new', 'other words'], [3, 'new', 'line 3']])
    expect(redrawn(next, [line(2, 'mind', 'other words'), line(3, 'day')])).toBe(next)
  })

  it('asks another question once a line came, went or was reworded', () => {
    const asked = keepId([line(1, 'name')])
    expect(keepId([line(1, 'name')])).toBe(asked)
    for (const lines of [[], [line(1, 'name', 'Maya')], [line(1, 'name'), line(2, 'day')]]) {
      expect(keepId(lines)).not.toBe(asked)
    }
  })

  it('is kept by a plain yes and by its own words, and not by a yes with more to it', () => {
    const card = { action: 'Keep these', no: 'Keep nothing', title: 'Should I keep these?' }
    for (const yes of ['Yes.', 'Keep these', 'Yeah, keep them', 'Sure, go ahead']) expect(cardAnswer(card, yes, true), yes).toBe('yes')
    for (const no of ['No.', 'No, thanks', 'Keep nothing', "No, don't keep them"]) expect(cardAnswer(card, no, true), no).toBe('no')
    expect(cardAnswer(card, 'Yes, but I run on Fridays', true)).toBe('message')
    expect(cardAnswer(card, 'Yeah', false)).toBe('unsure')
  })
})
