import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { MorningView } from '../src/components/MorningView'
import { ActivityDetail, DayAgenda } from '../src/components/DayAgenda'
import type { Activity, Morning, MorningItem } from '../src/core/day'
import { appointments, conflict, gridDrop } from '../src/core/hourGrid'
import { EditScheduleItem, PickTime } from '../src/components/ScheduleActivity'
import { deadline, dropTime, hhmm, timeline } from '../src/core/dayAgenda'

const date = '2026-12-16T'
const studio: MorningItem = {
  kind: 'event', title: 'Design studio', start: date + '10:00:00', end: date + '11:00:00',
  leave_at: date + '09:50:00', location: 'Hall', update: null,
}
const library: MorningItem = {
  kind: 'reminder', title: 'Library', start: date + '17:00:00', end: null,
  leave_at: null, location: null, update: null,
}
const sketch: Activity = {
  id: 'sketch', title: 'Sketch', summary: 'Draw two doors', minutes: 8, reason: 'A study in light',
  steps: ['Draw a door twice.'], slots: ['09:30'], can_start: true, completed: false, scheduled_at: null,
}
const morning: Morning = {
  at: date + '09:18:00', revision: 1, name: 'Mira', mail_available: true, minutes_free: 32,
  phase: 'brief', ideas: [sketch], exercise: null, items: [studio, library], can_start: true,
  next_time: '09:46', nudge: null,
}

const gaps = (items: MorningItem[], now = morning.at) =>
  timeline(now, items).filter(s => s.kind === 'opening')

function html(overrides: Partial<Morning> = {}) {
  return renderToStaticMarkup(<DayAgenda morning={{ ...morning, ...overrides }}
    disabled={false} onDrag={() => {}} change={() => {}} />)
}

describe('Schedule geometry', () => {
  it('limits a placement to the last full minute before its deadline in local time', () => {
    expect(deadline(morning.at, '2026-12-17T09:00:00')).toBe(1440)
    expect(deadline(morning.at, null)).toBe(1440)
    expect(deadline(morning.at, '2026-12-15T09:00:00')).toBe(0)
    const end = deadline(morning.at, date + '09:30:00')
    expect(dropTime({ ...gaps([])[0], end }, 5, 100, 100)).toBe('09:25')
  })

  it('preserves travel and presents the real span before each commitment, including an unscheduled afternoon', () => {
    const items = [library, { ...studio, kind:'upcoming' as const }, studio]
    const segments = timeline(morning.at, items)
    expect(segments.map(s => [s.kind, hhmm(s.start)])).toEqual([
      ['opening', '09:18'], ['travel', '09:50'], ['item', '10:00'], ['opening', '11:00'],
      ['item', '17:00'], ['opening', '17:00'],
    ])
    const [first, noon, evening] = gaps(items)
    expect(dropTime(first, 8, 12, 52)).toBe('09:18')
    expect(dropTime(first, 8, 51, 52)).toBe('09:42')
    expect(dropTime(noon, 8, 12, 84)).toBe('11:00')
    expect(dropTime(noon, 8, 300, 84)).toBe('16:52')
    expect(dropTime(evening, 8, 0, 44)).toBe('17:01')
    expect(dropTime(evening, 8, 44, 44)).toBe('23:52')
  })

  it('clips an overnight commitment and merges overlapping busy intervals without hiding either event', () => {
    const overnight = { ...studio, start: '2026-12-15T22:00', end: date + '09:58', leave_at: null }
    const overlap = { ...studio, start: date + '10:30', end: date + '12:00', leave_at: null }
    const items = [overlap, overnight, studio, { ...library, start: date + '10:40' }]
    expect(gaps(items)).toEqual([{ kind: 'opening', start: 720, end: 1440, afterReminder: false }])
    expect(timeline(morning.at, items).filter(s => s.kind === 'item')).toHaveLength(4)
    expect(gaps(items, date + '13:15')[0].start).toBe(795)
  })

  it('excludes elapsed time, respects short gaps and never straddles a reminder', () => {
    const [short] = gaps([studio], date + '09:46')
    expect(dropTime(short, 5, 0, 50)).toBeNull()
    expect(dropTime(short, 4, 45, 50)).toBe('09:46')
    const [gap] = gaps([{ ...library, start: date + '09:18' }, studio])
    expect(dropTime(gap, 32, 0, 60)).toBeNull()
    expect(dropTime(gap, 31, 0, 60)).toBe('09:19')
    expect(gaps([], date + '23:59:30')).toEqual([])
  })

  it('keeps every pointer preview within the opening, even when a five-minute snap would go beyond it', () => {
    const [window] = gaps([studio])
    for (let y = -2; y < 140; y += 1) {
      const time = dropTime(window, 9, y, 84)!
      expect(time >= '09:18' && time <= '09:41').toBe(true)
    }
    expect(dropTime(window, 9, 42, 84)).toBe('09:30')
    expect(dropTime(window, 9, 42, 0)).toBeNull()
  })
})

describe('DayAgenda', () => {
  it('presents a single timeline, separate proposals, native drag and accessible exact placement without inline nudges', () => {
    const view = html({ nudge: sketch.id, phase: 'offer' })
    expect(view).toContain('32 min open')
    expect(view).toContain('6 h open')
    expect(view).toContain('data-slot="11:00"')
    expect(view.indexOf('Design studio')).toBeLessThan(view.indexOf('6 h open'))
    expect(view.indexOf('Library')).toBeLessThan(view.indexOf('Proposed activities'))
    expect(view).toContain('draggable="true"')
    expect(view).toContain('Add to calendar')
    expect(view).not.toMatch(/Quiet today|Later|Drop .* into your calendar/)
  })

  it('keeps a calendar entry removable even if its proposal has been retired', () => {
    const view = html({ ideas: [], items: [{ ...studio, idea_id: sketch.id, title: sketch.title }] })
    expect(view).toContain('Remove from calendar')
    expect(view).not.toMatch(/Proposed activities|Add to calendar/)
  })

  it('accepts empty calendars without inventing a commitment or a nudge', () => {
    const view = html({ items: [], ideas: [] })
    expect(view).toContain('Schedule')
    expect(view).toContain('data-slot="09:18"')
    expect(view).not.toContain('Proposed activities')
  })
})

describe('Practical morning', () => {
  const practical = { ...morning, practical: true, continuity: true, suggested_id: sketch.id }
  function overview(changes: Partial<Morning> = {}) {
    return renderToStaticMarkup(<MorningView morning={{ ...practical, ...changes }} disabled={false} change={() => {}} />)
  }
  function schedule(ideas: Activity[]) {
    return renderToStaticMarkup(<DayAgenda morning={{ ...practical, ideas }} openDetail={() => {}}
      disabled={false} onDrag={() => {}} change={() => {}} />)
  }

  it('separates the commitment, the opening before departure and the optional duration', () => {
    const result = overview({ at: date + '08:48:00', minutes_free: 62 })
    expect(result).toMatch(/Up next.*Leave in 1 h 2 min.*Design studio.*Suggested.*8 min.*Sketch/)
    expect(result).toContain('dateTime="08:56"')
    expect(result).toContain('54 min to spare')
    expect(result).not.toContain('aria-haspopup="dialog"')
  })

  it('uses the first real boundary when a reminder interrupts a longer gap', () => {
    const first = { ...library, start: date + '09:38:00' }
    expect(overview({ items: [studio, first], minutes_free: 20 })).toMatch(/In 20 min.*Library.*Due .*12 min to spare/)
    expect(overview({ items: [{ ...studio, leave_at: null }], minutes_free: 42 })).toMatch(/In 42 min.*Design studio.*34 min to spare/)
  })

  it('prioritizes the departure even if a reminder is due on the way', () => {
    const result = overview({ items: [{ ...library, start: date + '09:55:00' }, studio] })
    expect(result).toContain(studio.title)
    expect(result).toContain('Leave in 32 min')
    expect(result).toContain('24 min to spare')
    expect(result).not.toContain(library.title)
  })

  it('describes an exact fit and active or imminent commitments without empty intervals', () => {
    const exact = overview({ at: date + '09:42:00', minutes_free: 8 })
    expect(exact).toContain('dateTime="09:50"')
    expect(exact).toContain('No time to spare')
    expect(overview({ at: date + '09:50:00', minutes_free: 0 })).toContain('Leave now')
    expect(overview({ at: date + '10:12:00', minutes_free: 0 })).toContain('Ends in 48 min')
    expect(overview({ at: library.start, minutes_free: 0 })).toMatch(/Now.*Library.*Due /)
  })

  it('keeps the countdown independent of an unverified opening or unavailable suggestion', () => {
    const result = overview({ minutes_free: null, ideas: [] })
    expect(result).toContain('Leave in 32 min')
    expect(result).not.toMatch(/Suggested|Finish at|to spare/)
  })

  it('avoids spurious free time on an empty calendar, inconsistent budget or delayed option', () => {
    for (const changes of [
      { items: [], minutes_free: 882 },
      { minutes_free: null },
      { minutes_free: 31 },
      { ideas: [{ ...sketch, can_start: false }] },
      { at: date + '10:12:00', minutes_free: 0 },
    ]) {
      expect(overview(changes)).not.toMatch(/Finish at|to spare/)
    }
  })

  it('renders the scrollable list in source order without duplicate or unavailable activities', () => {
    const result = schedule([
      { ...sketch, completed: true, id: 'done', title: 'Done' },
      { ...sketch, scheduled_at: library.start, id: 'later', title: 'Booked' },
      sketch,
      { ...sketch, id: 'mix', title: 'Mix' },
      { ...sketch, id: 'stretch', title: 'Stretch' },
    ])
    expect(result.match(/draggable="true"/g)).toHaveLength(3)
    expect(result).toContain('data-activity-scroll')
    expect(result).toContain('data-activity-thumb')
    expect(result).not.toMatch(/1 ?\/ ?3/)
    expect(result).toContain('Previous activity')
    expect(result).toContain('Next activity')
    expect(result).toMatch(/Sketch.*Mix.*Stretch/)
    expect(result).not.toMatch(/Done|Booked/)
    expect(schedule([sketch])).not.toMatch(/Previous activity|Next activity/)
    expect(schedule([])).not.toContain('Proposed activities')
  })

  it('explains a plan before starting, including a recall exercise with no supplied steps', () => {
    const plan = (idea: Activity) => renderToStaticMarkup(<ActivityDetail idea={idea} morning={practical}
      change={() => {}} pick={() => {}} />)
    expect(plan(sketch)).toMatch(/A study in light.*Draw a door twice.*Start/)
    expect(plan({ ...sketch, id: 'bridge', steps: [] })).toMatch(/Fill in each blank.*Reveal the answer.*Start/)
  })
})

describe('All-day calendar grid', () => {
  const items = [studio, library]
  const drop = (pointer: number, minutes = 12, until?: string) => gridDrop(morning.at, items, pointer, minutes, until)

  it('accepts an evening start beside a reminder but protects a reminder within the block', () => {
    expect(drop(17 * 60 + 1, 60)).toEqual({ start: 1020, error: undefined })
    expect(drop(16 * 60 + 30, 60).error).toMatch(/reminder/)
    expect(drop(16 * 60, 60).error).toBeUndefined()
    expect(drop(20 * 60 + 14, 60)).toEqual({ start: 1215, error: undefined })
  })

  it('protects passed times, travel, events, deadline and midnight, with exact manual boundaries', () => {
    expect(drop(558).start).toBe(558)
    expect(drop(360).error).toMatch(/passed/)
    expect(drop(585).error).toMatch(/travel/)
    expect(drop(615).error).toMatch(/booked/)
    expect(drop(680, 30, date + '11:45').error).toMatch(/deadline/)
    expect(drop(1430).error).toMatch(/today/)
    expect(conflict(morning.at, items, 587, 3)).toBeUndefined()
    expect(conflict(morning.at, items, 1439, 1)).toBeUndefined()
  })

  it('keeps proportional time while giving adjacent short entries and reminders their own targets', () => {
    const short = { ...studio, start: library.start, end: date + '17:05:00', leave_at: null }
    const later = { ...short, start: short.end, end: date + '17:18:00' }
    const entries = appointments(timeline(morning.at, [studio, library, short, later]))
    const time = entries.find(e => e.item === studio && e.kind === 'item')!
    expect(time.bottom - time.top).toBe(60)
    const group = entries.filter(e => e.top >= 1020)
    expect(group.map(e => [e.top, e.columns, e.column])).toEqual([[1020, 3, 0], [1020, 3, 1], [1025, 3, 2]])
    expect(group.every(e => e.bottom - e.top >= 30)).toBe(true)
  })

  it('renders all 24 hours even when the morning has no commitments', () => {
    const calendar = renderToStaticMarkup(<DayAgenda morning={{ ...morning, practical: true, items: [] }} openDetail={() => {}}
      disabled={false} onDrag={() => {}} change={() => {}} />)
    expect(calendar.match(/data-hour=/g)).toHaveLength(24)
    expect(calendar).toMatch(/data-hour="00:00".*data-hour="17:00".*data-hour="23:00"/)
    expect(calendar).toContain('data-day-timeline')
  })

  it('provides a manual duration for new placements and requires an item token to enable edits', () => {
    const form = renderToStaticMarkup(<PickTime idea={sketch} at={morning.at} items={items} close={() => {}} schedule={() => {}} />)
    expect(form).toContain('Duration (min)')
    expect(form).toContain('value="8"')
    const editable = (item: MorningItem) => renderToStaticMarkup(<EditScheduleItem item={item} morning={morning} change={() => {}} cancel={() => {}} />)
    expect(editable(studio)).toBe('')
    for (const item of items) expect(editable({ ...item, item_id: 'current' })).toContain('Save changes')
  })
})
