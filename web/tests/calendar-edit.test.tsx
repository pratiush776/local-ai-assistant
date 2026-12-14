import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { RowConfirm } from '../src/components/RowControls'
import { RowEdit } from '../src/components/RowEdit'
import { APP_CLOSE_ID, REFUSED_LINE } from '../src/core/apps'
import {
  deleteEventQuestion,
  EVENT_FIELDS,
  eventEditId,
  eventFieldId,
  eventFields,
  focusAfterEventEdit,
  refusedEvent,
} from '../src/core/calendar'
import type { CalendarRow } from '../src/core/types'

const noop = () => {}

const row = (id: string, pos: number, title: string, invited_by: string | null = null): CalendarRow => ({
  ref: { kind: 'event', id },
  pos,
  title,
  when: '9:00–9:30 AM',
  date: '2026-12-07',
  start: '09:00',
  end: '09:30',
  where: null,
  invited_by,
})

const OWN = row('1', 1, 'Dentist')
const INVITATION = row('2', 2, 'Team stand-up', 'dana@northwind.example')

const form = (of: CalendarRow) =>
  renderToStaticMarkup(
    <RowEdit
      label={`Edit "${of.title}"`}
      fields={EVENT_FIELDS}
      start={eventFields(of)}
      fieldId={eventFieldId}
      question={deleteEventQuestion(of)}
      onChange={async () => ({ done: true })}
      onCancel={noop}
    />,
  )

describe('an event row edited by hand', () => {
  it('opens a form of its title, a native date and native start and end times, labelled, from the event as stored', () => {
    const html = form(OWN)
    expect(html).toMatch(/<form aria-label="Edit &quot;Dentist&quot;" noValidate=""/)
    expect(html).toMatch(/<label for="event-title"[^>]*>Title<\/label><input[^>]*id="event-title" type="text"[^>]*value="Dentist"/)
    expect(html).toMatch(/<label for="event-date"[^>]*>Date<\/label><input[^>]*id="event-date" type="date"[^>]*value="2026-12-07"/)
    expect(html).toMatch(/<label for="event-start"[^>]*>Start time<\/label><input[^>]*id="event-start" type="time"[^>]*value="09:00"/)
    expect(html).toMatch(/<label for="event-end"[^>]*>End time<\/label><input[^>]*id="event-end" type="time"[^>]*value="09:30"/)
    const at = (id: string) => html.indexOf(`id="${id}"`)
    expect(at('event-title')).toBeLessThan(at('event-date'))
    expect(at('event-date')).toBeLessThan(at('event-start'))
    expect(at('event-start')).toBeLessThan(at('event-end'))
  })

  it('has Save, Cancel and Delete, and nothing else to press', () => {
    const buttons = [...form(OWN).matchAll(/<button[^>]*>([\s\S]*?)<\/button>/g)].map((m) => m[1].replace(/<[^>]+>/g, ''))
    expect(buttons).toEqual(['Save', 'Cancel', 'Delete'])
    expect(form(OWN)).toMatch(/<button type="submit"[^>]*>Save<\/button>/)
  })

  it('holds the stored fields', () => {
    expect(eventFields(OWN)).toEqual({ title: 'Dentist', date: '2026-12-07', start: '09:00', end: '09:30' })
  })

  it('asks before a delete in its own words; an invitation names who sent it', () => {
    expect(deleteEventQuestion(OWN)).toBe('Delete this event?')
    expect(deleteEventQuestion(INVITATION)).toBe('Delete this invitation from dana@northwind.example?')
    const html = renderToStaticMarkup(
      <RowConfirm
        question={deleteEventQuestion(INVITATION)}
        id="q"
        onDelete={async () => ({ done: true })}
        onKeep={noop}
        lineClassName=""
      />,
    )
    expect(html).toContain('<span id="q" class="sr-only">Delete this invitation from dana@northwind.example?</span>')
    expect([...html.matchAll(/<button[^>]*aria-label="([^"]*)"/g)].map((m) => m[1])).toEqual(['Delete', 'Keep it'])
  })
})

describe('a refused change of an event', () => {
  it('says why under the form, with the field it is about', () => {
    expect(refusedEvent('edit', 'title')).toEqual({ done: false, line: 'An event needs a title.', close: false, field: 'title' })
    expect(refusedEvent('edit', 'date')).toEqual({ done: false, line: "That isn't a date.", close: false, field: 'date' })
    expect(refusedEvent('edit', 'start')).toEqual({ done: false, line: "That isn't a time.", close: false, field: 'start' })
    expect(refusedEvent('edit', 'end')).toEqual({
      done: false,
      line: 'The end needs to be a time after the start.',
      close: false,
      field: 'end',
    })
  })

  it('closes the form saying nothing when nothing changed; changed meanwhile or gone, it closes saying so', () => {
    expect(refusedEvent('edit', 'unchanged')).toEqual({ done: false, line: null, close: true })
    expect(refusedEvent('edit', 'changed')).toEqual({ done: false, line: 'This event just changed. Look at it again.', close: true })
    expect(refusedEvent('delete', 'not_found')).toEqual({ done: false, line: 'This event is no longer there.', close: true })
  })

  it('says the three refusals of any hand change as the island does, and anything else plainly', () => {
    for (const word of ['waiting', 'busy', 'away'] as const) {
      expect(refusedEvent('delete', word)).toEqual({ done: false, line: REFUSED_LINE[word], close: false, field: undefined })
    }
    expect(refusedEvent('edit', null)).toMatchObject({ line: "Couldn't save that just now.", close: false })
    expect(refusedEvent('delete', 'fields')).toMatchObject({ line: "Couldn't delete that just now.", close: false })
  })
})

describe('the focus after a change of an event', () => {
  const after = (titles: string[]) => titles.map((title, index) => row(title, index + 1, title))
  const changed = row('b', 2, 'b')

  it('follows the row to its new place', () => {
    expect(focusAfterEventEdit(after(['a', 'c', 'b']), changed)).toBe(eventEditId(3))
  })

  it('goes to the row that took its place when it left the tab, else the last row, else the close button', () => {
    expect(focusAfterEventEdit(after(['a', 'c']), changed)).toBe(eventEditId(2))
    expect(focusAfterEventEdit(after(['a']), changed)).toBe(eventEditId(1))
    expect(focusAfterEventEdit([], changed)).toBe(APP_CLOSE_ID)
  })
})
