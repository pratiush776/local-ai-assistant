import { describe, expect, it } from 'vitest'
import { aboutMe, ABOUT_TAB, HEADINGS, redrawn, underHeadings, type DrawnLine, type MeetingLine } from '../src/core/meeting'

describe('About me', () => {
  it('treats only the local About me tab as owner review', () => {
    expect(aboutMe({ app: 'knowledge', list: { tab: ABOUT_TAB }, open: null })).toBe(true)
    expect(aboutMe({ app: 'knowledge', list: { q: ABOUT_TAB }, open: null })).toBe(false)
    expect(aboutMe({ app: 'mail', list: { tab: ABOUT_TAB }, open: null })).toBe(false)
    expect(aboutMe(null)).toBe(false)
  })
})

const line = (id: string, heading: MeetingLine['heading'], text = `line ${id}`): MeetingLine => ({ id, revision: 1, heading, text })

describe('the paper of the first meeting', () => {
  it('stands under its headings in their order, each only once it has a line', () => {
    const lines = [line('d', 'also'), line('c', 'mind'), line('owner-name', 'name'), line('b', 'mind')]
    expect(underHeadings(lines).map(({ heading, lines }) => [heading, lines.map(({ id }) => id)]))
      .toEqual([['name', ['owner-name']], ['mind', ['c', 'b']], ['also', ['d']]])
    expect(underHeadings([line('owner-name', 'open'), line('b', 'also')]).map(({ heading }) => HEADINGS[heading])).toEqual(['Also', 'Still open'])
    expect(underHeadings([])).toEqual([])
  })

  it('writes in what is new or reworded, and lets what is gone leave from its place', () => {
    const drawn: DrawnLine[] = [{ ...line('owner-name', 'name'), is: 'still' }, { ...line('b', 'mind'), is: 'still' }]
    expect(redrawn(drawn, [line('owner-name', 'name'), line('b', 'mind')])).toBe(drawn)
    const next = redrawn(drawn, [line('b', 'mind', 'other words'), line('c', 'day')])
    expect(next.map(({ id, is, text }) => [id, is, text]))
      .toEqual([['owner-name', 'gone', 'line owner-name'], ['b', 'new', 'other words'], ['c', 'new', 'line c']])
    expect(redrawn(next, [line('b', 'mind', 'other words'), line('c', 'day')])).toBe(next)
  })
  it('writes the name in again when it is told once more, under the id it always has', () => {
    const drawn = redrawn([{ ...line('owner-name', 'name', 'Mira'), is: 'still' }], [])
    expect(drawn.map(({ is }) => is)).toEqual(['gone'])
    for (const name of ['Mira', 'Ines']) {
      expect(redrawn(drawn, [line('owner-name', 'name', name)])).toEqual([{ ...line('owner-name', 'name', name), is: 'new' }])
    }
  })
})
