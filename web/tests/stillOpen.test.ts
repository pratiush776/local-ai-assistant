import { describe, expect, it } from 'vitest'
import { dayTold } from '../src/core/knowledge'
import type { OwnerNote } from '../src/core/meeting'
import { openRows, talkAbout, type HeldRow } from '../src/core/stillOpen'

const note = (id: string, kind: OwnerNote['kind'] = 'open', revision = 1): OwnerNote =>
  ({ id, kind, text: `thing ${id}`, source: '', state: 'saved', revision, observed_at: null })
const kept = (id: string, under: string[], done = true): [string, HeldRow] => [id, { note: note(id), done, under, busy: false }]
const drawn = (read: OwnerNote[], ...held: [string, HeldRow][]) =>
  openRows(read, new Map(held)).map((row) => row.note.id + (row.done ? ' ticked' : ''))

describe('what is still open, as drawn', () => {
  it('is the open notes alone, as they were read', () => {
    expect(drawn([note('name', 'name'), note('c'), note('x', 'mind'), note('a')])).toEqual(['c', 'a'])
  })

  it('keeps a ticked row in its place and ticked, whatever a read says', () => {
    const b = kept('b', ['a'])
    expect(drawn([note('c'), note('b'), note('a')], b)).toEqual(['c', 'b ticked', 'a'])
    expect(drawn([note('c'), note('a')], b)).toEqual(['c', 'b ticked', 'a'])
    // Something new came, and what stood under it went.
    expect(drawn([note('d'), note('c')], b)).toEqual(['d', 'c', 'b ticked'])
    expect(drawn([], b)).toEqual(['b ticked'])
  })

  it('keeps several ticked rows in their order, in whichever order they were ticked', () => {
    const [c, b] = [kept('c', ['b', 'a']), kept('b', ['a'])]
    for (const held of [[b, c], [c, b]]) {
      expect(drawn([note('d'), note('a')], ...held)).toEqual(['d', 'c ticked', 'b ticked', 'a'])
    }
  })

  it('keeps a row put back until it is read again, then as it was read', () => {
    const back = kept('b', ['a'], false)
    expect(drawn([note('c'), note('a')], back)).toEqual(['c', 'b', 'a'])
    expect(openRows([note('b', 'open', 3)], new Map([back]))[0].note.revision).toBe(3)
  })

  it('is talked about in one sentence with one full stop, as the backend knows it', () => {
    expect(talkAbout('Redo the CV')).toBe("Let's talk about this: Redo the CV.")
    expect(talkAbout('Redo the CV.')).toBe("Let's talk about this: Redo the CV.")
  })
})

describe('the day it was told', () => {
  const told = (iso: string, now: string, zone = 'UTC') => dayTold(iso, new Date(now), 'en-US', zone)

  it('is today, yesterday, a weekday within the week, else a date', () => {
    const now = '2026-12-23T15:00:00Z' // a Wednesday
    expect(told('2026-12-23T01:00:00Z', now)).toBe('Today')
    expect(told('2026-12-22T23:00:00Z', now)).toBe('Yesterday')
    expect(told('2026-12-21T12:00:00Z', now)).toBe('Monday')
    expect(told('2026-12-17T00:00:00Z', now)).toBe('Thursday')
    expect(told('2026-12-16T23:59:59Z', now)).toBe('December 16')
    expect(told('2025-12-12T12:00:00Z', now)).toBe('December 12, 2025')
  })

  it('turns at midnight where the person is', () => {
    expect(told('2026-12-22T23:59:59Z', '2026-12-23T00:00:00Z')).toBe('Yesterday')
    expect(told('2026-12-23T00:00:00Z', '2026-12-23T23:59:59Z')).toBe('Today')
    const [told1, now] = ['2026-12-22T14:30:00Z', '2026-12-22T15:00:00Z']
    expect(told(told1, now)).toBe('Today')
    expect(told(told1, now, 'Asia/Tokyo')).toBe('Yesterday')
    // The night the clocks go back has 25 hours.
    expect(told('2026-11-01T04:30:00Z', '2026-11-02T04:45:00Z', 'America/New_York')).toBe('Today')
  })

  it('goes on over New Year, and then names the year', () => {
    const now = '2027-01-01T00:30:00Z'
    expect(told('2026-12-31T23:00:00Z', now)).toBe('Yesterday')
    expect(told('2026-12-28T12:00:00Z', now)).toBe('Monday')
    expect(told('2026-12-24T12:00:00Z', now)).toBe('December 24, 2026')
  })
})
