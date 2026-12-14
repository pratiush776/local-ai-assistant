import { isValidElement, type ReactElement, type ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { DayView } from '../src/components/DayView'
import { dayLine, dayLook, dayPart, dueDay, hasDay, moreLine, waitingPath, type Day } from '../src/core/day'
import type { CalendarRow, ReminderRow, WaitingQuestion } from '../src/core/types'

// Dates are built from local parts, so these hold in any time zone the tests run in.
const now = new Date(2026, 11, 10, 8, 30) // Thursday, 10 December, 8:30 in the morning

const event = (id: string, title: string, when: string, where: string | null = null): CalendarRow => ({
  ref: { kind: 'event', id },
  pos: Number(id),
  title,
  when,
  date: '2026-12-10',
  start: '09:00',
  end: '09:30',
  where,
  invited_by: null,
})

const reminder = (id: string, text: string, date: string): ReminderRow => ({
  ref: { kind: 'reminder', id },
  pos: Number(id),
  text,
  when: date,
  date,
  time: null,
  done: false,
  overdue: date < '2026-12-10',
  note: null,
})

const question = (thread: string, title: string, threadTitle: string): WaitingQuestion => ({
  thread_id: thread,
  request_id: `call_${thread}`,
  title,
  thread_title: threadTitle,
  refs: [],
})

const day = (changes: Partial<Day> = {}): Day => ({
  events: dayPart<CalendarRow>([]),
  reminders: dayPart<ReminderRow>([]),
  waiting: dayPart<WaitingQuestion>([]),
  ...changes,
})

const noop = () => {}
const draw = (shown: Day) => renderToStaticMarkup(<DayView day={shown} now={now} onOpen={noop} onChat={noop} />)
/** The words of each button the markup holds, tags dropped, in order. */
const buttons = (html: string) =>
  [...html.matchAll(/<button[^>]*>(.*?)<\/button>/g)].map((m) => m[1].replace(/<[^>]+>/g, '').replaceAll('&#x27;', "'"))
const headings = (html: string) => [...html.matchAll(/<h2[^>]*>(.*?)<\/h2>/g)].map((m) => m[1])

describe("the day's line", () => {
  it('names the day and says it is the day', () => {
    expect(dayLine(now, 'en-US')).toBe("Thursday, December 10. Here's your day.")
  })
})

describe("a reminder's day", () => {
  it.each([
    ['2026-12-10', 'today'],
    ['2026-12-09', 'yesterday'],
    ['2026-12-08', 'Dec 8'],
    ['2026-11-30', 'Nov 30'],
  ])('%s is "%s"', (date, words) => {
    expect(dueDay(date, now, 'en-US')).toBe(words)
  })

  it('reads the stored day as a day of the device, never as midnight UTC', () => {
    // Late at night the day is still the stored one, whatever the time zone.
    expect(dueDay('2026-12-10', new Date(2026, 11, 10, 23, 59), 'en-US')).toBe('today')
    expect(dueDay('2026-12-10', new Date(2026, 11, 11, 0, 1), 'en-US')).toBe('yesterday')
  })

  it('is left out for a day that can not be read', () => {
    expect(dueDay('2026-02-30', now)).toBeNull()
    expect(dueDay('soon', now)).toBeNull()
  })
})

describe('a part of the day', () => {
  const six = ['1', '2', '3', '4', '5', '6'].map((id) => reminder(id, `Task ${id}`, '2026-12-10'))

  it('shows at most five rows and says how many more', () => {
    const part = dayPart(six)
    expect(part.rows.map((row) => row.text)).toEqual(['Task 1', 'Task 2', 'Task 3', 'Task 4', 'Task 5'])
    expect(part.more).toBe(1)
    expect(moreLine(part)).toBe('and 1 more')
  })

  it('says "N+" when its list goes on past what was read', () => {
    expect(moreLine(dayPart(six, true))).toBe('and 1+ more')
  })

  it('is empty when its list was not read or its read failed', () => {
    expect(dayPart(null, true)).toEqual({ rows: [], more: 0, atLeast: false })
  })

  it('makes a day only with a row in one of its parts', () => {
    expect(hasDay(day())).toBe(false)
    expect(hasDay(day({ waiting: dayPart([question('t1', 'Add this reminder?', 'Errands')]) }))).toBe(true)
  })
})

describe('the day under the greeting', () => {
  it('draws nothing when there is nothing: the welcome stays as it is', () => {
    expect(draw(day())).toBe('')
  })

  it('draws the line, then each part with rows, in order, and no other', () => {
    const html = draw(
      day({
        events: dayPart([event('1', 'Dentist', '3:30–4:15 PM', "Dr. Lee's office"), event('2', 'Call Mum', '6:00–6:30 PM')]),
        reminders: dayPart([reminder('3', 'Return the library book', '2026-12-09'), reminder('4', 'Call the dentist', '2026-12-10')]),
      }),
    )
    expect(html).toContain('Here&#x27;s your day.')
    expect(headings(html)).toEqual(['Today', 'Reminders due'])
    expect(buttons(html)).toEqual([
      "3:30–4:15 PMDentist · Dr. Lee's office",
      '6:00–6:30 PMCall Mum',
      'Return the library book · yesterday',
      'Call the dentist · today',
    ])
  })

  it('puts the days of an event that ends on another day under its title, out of the time column', () => {
    const html = draw(day({ events: dayPart([event('1', 'Conference', 'Thursday, December 10, 9:00 AM – Friday, December 11, 5:00 PM')]) }))
    expect(html).not.toContain('whitespace-nowrap')
    expect(buttons(html)).toEqual(['ConferenceThursday, December 10, 9:00 AM – Friday, December 11, 5:00 PM'])
    expect(html).toMatch(/Conference<span class="block[^"]*">Thursday/)
  })

  it('lists the questions waiting with their chat, a chat with no name as a new one', () => {
    const html = draw(
      day({ waiting: dayPart([question('t1', 'Add this reminder?', 'Errands'), question('t2', 'Delete this event?', '')]) }),
    )
    expect(headings(html)).toEqual(['Waiting for your yes'])
    expect(buttons(html)).toEqual(['Add this reminder? · Errands', 'Delete this event? · New chat'])
  })

  it('caps a part at five rows, its "and N more" a row that opens the app; for questions, plain words', () => {
    const events = ['1', '2', '3', '4', '5', '6', '7'].map((id) => event(id, `Meeting ${id}`, '9:00–9:30 AM'))
    const asked = ['1', '2', '3', '4', '5', '6'].map((id) => question(`t${id}`, `Question ${id}?`, 'Chat'))
    const html = draw(day({ events: dayPart(events), waiting: dayPart(asked) }))
    const pressed = buttons(html)
    expect(pressed.filter((words) => words.includes('Meeting'))).toHaveLength(5)
    expect(pressed).toContain('and 2 more')
    expect(pressed.filter((words) => words.includes('Question'))).toHaveLength(5)
    expect(pressed).not.toContain('and 1 more')
    expect(html).toContain('and 1 more')
  })

  it('has no amber, and every row is a 2.75rem target', () => {
    const html = draw(day({ events: dayPart([event('1', 'Dentist', '3:30–4:15 PM')]) }))
    expect(html).not.toContain('amber')
    for (const button of html.match(/<button[^>]*>/g) ?? []) expect(button).toContain('min-h-11')
  })
})

/** The text of a drawn node, components expanded. */
function words(node: ReactNode): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(words).join('')
  if (!isValidElement(node)) return ''
  const element = node as ReactElement<{ children?: ReactNode }>
  if (typeof element.type === 'function') return words((element.type as (props: object) => ReactNode)(element.props))
  return words(element.props.children)
}

/** Each button of a drawn node, by its words, with what a press on it does; components expanded. */
function presses(node: ReactNode, found = new Map<string, () => void>()): Map<string, () => void> {
  if (Array.isArray(node)) node.forEach((each) => presses(each, found))
  if (!isValidElement(node)) return found
  const element = node as ReactElement<{ children?: ReactNode; onClick?: () => void }>
  if (typeof element.type === 'function') return presses((element.type as (props: object) => ReactNode)(element.props), found)
  if (element.type === 'button' && element.props.onClick) found.set(words(element.props.children), element.props.onClick)
  return presses(element.props.children, found)
}

describe('what a row of the day opens', () => {
  it('a press on a row of Today or Reminders due, or on its "and N more", opens that app; on a question, its chat', () => {
    const opened: string[] = []
    const chats: string[] = []
    const events = ['1', '2', '3', '4', '5', '6'].map((id) => event(id, `Meeting ${id}`, '9:00–9:30 AM'))
    const tree = DayView({
      day: day({
        events: dayPart(events),
        reminders: dayPart([reminder('9', 'Call the dentist', '2026-12-10')]),
        waiting: dayPart([question('t1', 'Add this reminder?', 'Errands')]),
      }),
      now,
      onOpen: (app) => opened.push(app),
      onChat: (asked) => chats.push(asked.thread_id),
    })
    const pressed = presses(tree)
    pressed.get('9:00–9:30 AMMeeting 1')!()
    pressed.get('and 1 more')!()
    pressed.get('Call the dentist · today')!()
    pressed.get('Add this reminder? · Errands')!()
    expect(opened).toEqual(['calendar', 'calendar', 'reminders'])
    expect(chats).toEqual(['t1'])
  })


  it('opens Today and Reminders due in the island at their Today tab, nothing open', () => {
    expect(dayLook('calendar')).toEqual({ app: 'calendar', list: { tab: 'today' }, open: null })
    expect(dayLook('reminders')).toEqual({ app: 'reminders', list: { tab: 'today' }, open: null })
  })

  it("opens a waiting question's chat", () => {
    expect(waitingPath(question('a b/c', 'Add this?', 'Errands'))).toBe('/c/a%20b%2Fc')
  })
})
