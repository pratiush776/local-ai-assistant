import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { ASKING } from '../src/components/AppList'
import type { RowWait } from '../src/components/AppShell'
import { CalendarRows } from '../src/components/CalendarApp'
import { APP_CLOSE_ID } from '../src/core/apps'
import { countByKind, eventDeleteId, eventEditId } from '../src/core/calendar'
import { sameRef } from '../src/core/looks'
import { reminderDeleteId, reminderEditId, reminderTickId } from '../src/core/reminders'
import { focusAfterEdit, focusAfterTick, isReminder, rowControlId } from '../src/core/rowFocus'
import type { CalendarRow, EventRow, ReminderRow } from '../src/core/types'

/*
 * Calendar's list with the reminders beside the events. What a press does (a tick, one form
 * at a time, where the focus goes) is seen in a browser: e2e/calendar-reminders.spec.ts.
 */

const event = (id: string, pos: number, title: string, when: string, where: string | null = null): EventRow => ({
  ref: { kind: 'event', id: `event-${id}` }, pos, title, when, date: '2026-12-07', start: '09:00', end: '09:30', where, invited_by: null,
})
const reminder = (id: string, pos: number, text: string, when: string, more: Partial<ReminderRow> = {}): ReminderRow => ({
  ref: { kind: 'reminder', id: `reminder-${id}` }, pos, text, when, date: '2026-12-07', time: null, done: false, overdue: false, note: null, ...more,
})

const LATE = reminder('1', 1, 'Return the book', 'Saturday, December 5 at 5:00 PM', { overdue: true, note: 'At the desk' })
const DAY: CalendarRow[] = [
  LATE,
  reminder('2', 2, 'Take the bins out', 'Any time'),
  event('2', 3, 'Team stand-up', '9:00–9:30 AM', 'Video call'),
  reminder('3', 4, 'Call the bank', '2:00 PM', { time: '14:00', note: 'Ask for the PIN' }),
]
const WEEK: CalendarRow[] = [
  event('2', 1, 'Team stand-up', 'Monday, December 7, 9:00–9:30 AM', 'Video call'),
  reminder('3', 2, 'Call the bank', 'Monday, December 7 at 2:00 PM', { time: '14:00', note: 'Ask for the PIN' }),
]

const free: RowWait = () => null
const drawn = (rows: CalendarRow[], { wait = free, empty = null }: { wait?: RowWait; empty?: string | null } = {}) =>
  renderToStaticMarkup(
    <CalendarRows
      rows={rows}
      name="calendar"
      empty={empty}
      wait={wait}
      changing={[]}
      onTick={async () => true}
      onReminder={async () => ({ done: true })}
      onEvent={async () => ({ done: true })}
    />,
  )
const items = (html: string) => html.match(/<li\b[\s\S]*?<\/li>/g) ?? []
const words = (html: string) => [...html.matchAll(/>([^<]+)</g)].map((m) => m[1])
const labels = (html: string) => [...html.matchAll(/aria-label="([^"]*)"/g)].map((m) => m[1].replaceAll('&quot;', '"'))

describe('a day of events and reminders', () => {
  const rows = items(drawn(DAY))

  it('has the time in the column at the left: a time, "Any time", or "Overdue" with its day and time under the words', () => {
    expect(rows.map(words)).toEqual([
      ['Overdue', 'Return the book', 'Saturday, December 5 at 5:00 PM', 'At the desk'],
      ['Any time', 'Take the bins out'],
      ['9:00–9:30 AM', 'Team stand-up', 'Video call'],
      ['2:00 PM', 'Call the bank', 'Ask for the PIN'],
    ])
    for (const row of rows) expect(row).toMatch(/^<li class="[^"]*\bcol-span-3 grid-cols-subgrid\b/)
    // The note stops at two lines, as on Reminders.
    expect(rows[3]).toMatch(/line-clamp-2[^>]*>Ask for the PIN</)
  })

  it('has a tick before a reminder’s words and none before an event’s, and Edit and Delete on both', () => {
    expect(rows.map(labels)).toEqual([
      ['Mark "Return the book" as done', 'Edit "Return the book"', 'Delete "Return the book"'],
      ['Mark "Take the bins out" as done', 'Edit "Take the bins out"', 'Delete "Take the bins out"'],
      ['Edit "Team stand-up"', 'Delete "Team stand-up"'],
      ['Mark "Call the bank" as done', 'Edit "Call the bank"', 'Delete "Call the bank"'],
    ])
    expect(rows[3].indexOf(`id="${reminderTickId(4)}"`)).toBeLessThan(rows[3].indexOf('Call the bank</span>'))
  })
})

describe('several days of events and reminders', () => {
  it('lead with the words, the day and time under them, then the note; the tick in front', () => {
    const rows = items(drawn(WEEK))
    expect(rows.map(words)).toEqual([
      ['Team stand-up', 'Monday, December 7, 9:00–9:30 AM', 'Video call'],
      ['Call the bank', 'Monday, December 7 at 2:00 PM', 'Ask for the PIN'],
    ])
    expect(rows[1]).toContain(`id="${reminderTickId(2)}"`)
    for (const row of rows) expect(row).not.toContain('grid-cols-subgrid')
  })
})

describe('a list of Calendar', () => {
  it('is empty only when it holds neither', () => {
    expect(drawn([], { empty: 'Nothing on.' })).toContain('Nothing on.')
    expect(drawn([LATE], { empty: null })).not.toContain('Nothing on.')
    expect(drawn([])).toBe('')
  })

  it('locks a reminder a question waits on, by its kind too: an event of the same number is free', () => {
    const wait: RowWait = (ref) => (sameRef(ref, DAY[1].ref) ? { onGoTo: null } : null)
    const rows = items(drawn(DAY, { wait }))
    expect(rows[1]).toContain(ASKING)
    expect(rows[1]).toContain('bg-tint')
    expect(rows[1]).toMatch(/aria-disabled="true"/)
    expect(labels(rows[1])).toEqual(['Mark "Take the bins out" as done'])
    expect(DAY[2].ref.id).toBe('event-2')
    expect(rows[2]).not.toContain(ASKING)
    expect(labels(rows[2])).toHaveLength(2)
  })

  it('counts its rows by kind', () => {
    expect(countByKind(DAY)).toBe('1 event and 3 reminders')
    expect(countByKind(WEEK)).toBe('1 event and 1 reminder')
    expect(countByKind([DAY[2]])).toBe('1 event')
  })
})

describe('the controls of a row, and the focus after a change', () => {
  const [late, bins, standup, bank] = DAY

  it('name the row by its kind', () => {
    expect([isReminder(bins), isReminder(standup)]).toEqual([true, false])
    expect([rowControlId(bins, 'edit'), rowControlId(bins, 'delete')]).toEqual([reminderEditId(2), reminderDeleteId(2)])
    expect([rowControlId(standup, 'edit'), rowControlId(standup, 'delete')]).toEqual([eventEditId(3), eventDeleteId(3)])
  })

  const read = (...rows: CalendarRow[]) => rows.map((row, index) => ({ ...row, pos: index + 1 }))

  it('follow the row changed to where it is now, whichever kind', () => {
    expect(focusAfterEdit(read(late, standup, bins), bins)).toBe(reminderEditId(3))
    expect(focusAfterEdit(read(standup, late, bins), standup)).toBe(eventEditId(1))
  })

  it('go to the row that took its place: a reminder’s tick, an event’s Edit; else the last row, else the close button', () => {
    expect(focusAfterEdit(read(late, standup, bank), bins)).toBe(eventEditId(2))
    expect(focusAfterEdit(read(late, bins, bank), standup)).toBe(reminderTickId(3))
    expect(focusAfterTick(read(late, bins, standup), 4)).toBe(eventEditId(3))
    expect(focusAfterEdit(read(standup), bank)).toBe(eventEditId(1))
    expect(focusAfterEdit([], bank)).toBe(APP_CLOSE_ID)
  })

  it('find it in a list the assistant showed too, whose rows keep their positions', () => {
    expect(focusAfterEdit([late, standup, bank], bins)).toBe(eventEditId(3))
  })
})
