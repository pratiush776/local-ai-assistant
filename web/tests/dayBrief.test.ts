import { describe, expect, it } from 'vitest'
import { calendarInsights, hasDetail } from '../src/core/dayBrief'
import type { Finding, Morning, MorningItem } from '../src/core/day'

const day = '2026-12-16T'
function event(title: string, location: string, start: string, end: string): MorningItem {
  return { kind: 'event', title, location, start: day + start, end: day + end, leave_at: null, update: null }
}
const workshop = event('Workshop', 'Studio', '10:00:00', '11:00:00')
const lunch = event('Lunch', 'Cafe', '11:25:00', '12:30:00')
const morning: Morning = {
  at: day + '09:00:00', revision: 2, night_status: 'ready', name: 'A', ideas: [], can_start: false,
  phase: 'brief', next_time: null, minutes_free: 60, nudge: null, exercise: null, mail_available: true,
  items: [workshop, lunch],
}

function signals(changes: Partial<Morning>) {
  const current = { ...morning, ...changes }
  return calendarInsights(current, current.items).map(row => row.kind)
}

describe('What earns a brief row', () => {
  it('keeps recap, expired availability and inferred journeys out of the brief', () => {
    expect(signals({ items: [workshop] })).toEqual([])
    expect(signals({ items: [], minutes_free: 900 })).toEqual([])
    expect(signals({})).toEqual(['opening', 'transfer'])
    expect(signals({ minutes_free: 30 })).toEqual(['transfer'])
    expect(signals({ minutes_free: null })).toEqual(['transfer'])
    expect(signals({ items: [workshop, { ...lunch, location: 'Studio' }] })).toEqual(['opening'])
    expect(signals({ items: [workshop, { ...lunch, leave_at: day + '11:05:00' }] })).toEqual(['opening'])
  })

  it('prioritizes an overlap and avoids volunteering a tight transfer twice', () => {
    expect(signals({ items: [workshop, { ...lunch, start: day + '10:40:00' }] })).toEqual(['overlap'])
    expect(signals({ at: day + '09:50:00', minutes_free: 10 })).toEqual(['transfer'])
  })

  it('does not propose openings or transfers while quiet or under partial checks', () => {
    for (const night_status of ['partial', 'missed'] as const) expect(signals({ night_status })).toEqual([])
    expect(signals({ phase: 'quiet' })).toEqual([])
    expect(signals({ brief_quiet: true })).toEqual([])
  })

  it('requires more than the same sentence for a click', () => {
    const item: Finding = { id: 'f', kind: 'study', version: 'v', summary: 'Class starts late.',
      sources: [], expires_at: day + '12:00:00', idea_id: null }
    expect(hasDetail(item)).toBe(false)
    expect(hasDetail({ ...item, sources: [{ title: 'Notice', text: item.summary }] })).toBe(false)
    expect(hasDetail({ ...item, sources: [{ title: 'Notice', text: 'First hour cancelled due to snow.' }] })).toBe(true)
  })
})
