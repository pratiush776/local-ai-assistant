import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { HourGrid } from '../src/components/HourGrid'
import { clock, type Morning, type MorningItem } from '../src/core/day'
import { timeline } from '../src/core/dayAgenda'
import { appointments, openingLabel } from '../src/core/hourGrid'

const date = '2026-12-16T'
const event: MorningItem = {
  title: 'Workshop', kind: 'event', start: date + '09:32:00', end: date + '09:45:00',
  leave_at: null, update: null, location: 'Studio',
}
const reminder: MorningItem = {
  title: 'Take a break', kind: 'reminder', start: date + '11:35:00', end: null,
  leave_at: null, update: null, location: null,
}
const day: Morning = {
  name: 'Mira', at: date + '09:18:00', revision: 1, phase: 'brief', exercise: null,
  ideas: [], next_time: null, can_start: false, nudge: null, minutes_free: 14,
  items: [event, reminder], mail_available: true,
}
function schedule(changes: Partial<Morning> = {}) {
  return renderToStaticMarkup(<HourGrid pane={{ current: null }} morning={{ ...day, ...changes }}
    open={() => {}} place={() => {}} />)
}

describe('Schedule at a glance', () => {
  it('distinguishes the verified current window from future calendar gaps', () => {
    const html = schedule()
    expect(html).not.toContain('>Schedule</h2>')
    expect(html).toContain('aria-label="Schedule" aria-describedby="schedule-summary"')
    expect(html).toContain('14 min open until ' + clock('09:32'))
    expect(html).toContain('data-now-line')
    expect(html).not.toContain(clock('09:18'))
    expect(html).not.toContain('aria-controls="day-hours"')
    expect(html).toContain(event.location!)
    expect(html).toContain('1 h 50 min open')
    expect(html).toContain(clock('09:45') + ' – ' + clock('11:35'))
    expect(html.match(/data-hour=/g)).toHaveLength(24)
  })

  it('uses a departure before the event and switches from travel to the event at its start', () => {
    const items = [{ ...event, leave_at: date + '09:22:00' }]
    expect(schedule({ items, minutes_free: 4 })).toContain('4 min before you leave at ' + clock('09:22'))
    expect(schedule({ items, at: date + '09:26:00', minutes_free: 0 })).toContain('Travel until ' + clock('09:32'))
    expect(schedule({ items, at: event.start, minutes_free: 0 })).toContain('In progress until ' + clock('09:45'))
    expect(schedule({ items: [event, event], at: event.start, minutes_free: 0 })).toContain('2 commitments now')
    expect(schedule({ at: reminder.start, minutes_free: 0 })).toContain('Reminder due now')
  })

  it('does not promise time through midnight, with an inconsistent budget or with missing availability', () => {
    const clear = schedule({ items: [], minutes_free: 882 })
    expect(clear).toContain('Nothing else scheduled today')
    expect(clear).not.toContain(' open')
    const tomorrow = { ...reminder, start: '2026-12-17T00:00:00' }
    expect(schedule({ items: [tomorrow], minutes_free: 882 })).not.toContain(' open')
    expect(schedule({ minutes_free: 13 })).not.toContain(' open')
    expect(schedule({ minutes_free: 13 })).toContain('Next at ' + clock('09:32'))
    expect(schedule({ minutes_free: null })).not.toContain(' open')
  })

  it('fits a label between the reminder target and travel without counting either as available', () => {
    const later = { ...event, start: date + '13:00:00', end: date + '15:30:00', leave_at: date + '12:53:00' }
    const items = [reminder, later]
    const html = schedule({ items, minutes_free: 137 })
    expect(html).toContain('1 h 17 min open')
    expect(html).toContain(clock('11:36') + ' – ' + clock('12:53'))
    const blocks = appointments(timeline(day.at, items))
    const gap = { kind: 'opening' as const, start: 695, end: 773, afterReminder: true }
    const label = openingLabel(gap, blocks)!
    expect(label.center).toBeGreaterThan(blocks[0].bottom)
    expect(label.center).toBeLessThan(blocks[1].top)
    expect(openingLabel({ ...gap, end: 735 }, blocks)).toBeUndefined()
    const laterGap = { kind: 'opening' as const, start: 930, end: 1330, afterReminder: false }
    expect(openingLabel(laterGap, blocks)!.center).toBeLessThan(990)
    expect(openingLabel({ ...laterGap, end: 950 }, blocks)!.center).toBe(940)
  })
})
