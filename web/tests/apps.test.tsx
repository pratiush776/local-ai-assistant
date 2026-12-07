import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ListFeed } from '../src/components/AppList'
import { AppShell } from '../src/components/AppShell'
import { TICK_HOLD_MS } from '../src/components/RemindersApp'
import {
  APP_CLOSE_ID,
  APPS,
  appName,
  askingRow,
  clickView,
  failureLine,
  rowsLocked,
  startApp,
} from '../src/core/apps'
import { changesDone, focusAfterTick, keyedRows, reminderTickId, sameRow } from '../src/core/reminders'
import { listName } from '../src/theme/motion'
import { asked, reminder, text } from './helpers'
import { carriesDay, clockFace } from '../src/core/time'
import type {
  CalendarView,
  ClockView,
  RemindersView,
  View,
  ViewAction,
  ViewResult,
} from '../src/core/types'

/** Today's reminders of the prototype's mockups, with any field changed. */
function remindersView(changes: Partial<RemindersView> = {}): RemindersView {
  return {
    app: 'reminders',
    version: 4,
    title: 'Today',
    filter: { tab: 'today', search: null },
    tabs: [
      { id: 'today', label: 'Today' },
      { id: 'week', label: 'This week' },
      { id: 'later', label: 'Later' },
      { id: 'done', label: 'Done' },
    ],
    rows: [
      { n: 1, text: 'Return the library book', when: 'Saturday, December 5', done: false, overdue: true },
      { n: 2, text: 'Call the dentist', when: 'Sunday, December 6', done: false, overdue: false },
      { n: 3, text: 'Submit the receipt', when: 'Sunday, December 6 at 5:00 PM', done: false, overdue: false },
    ],
    asking: null,
    more: false,
    window: { first: 1, last: 3 },
    ...changes,
  }
}

function calendarView(changes: Partial<CalendarView> = {}): CalendarView {
  return {
    app: 'calendar',
    version: 5,
    title: 'Tomorrow',
    as_of: '2026-12-05T14:00:00Z',
    filter: { tab: 'tomorrow', search: null },
    tabs: [
      { id: 'today', label: 'Today' },
      { id: 'tomorrow', label: 'Tomorrow' },
      { id: 'week', label: 'This week' },
    ],
    rows: [
      { n: 1, title: 'Team stand-up', when: '9:00–9:30 AM', where: 'Video call' },
      { n: 2, title: 'Happy hour', when: '5:30–7:00 PM', where: null },
    ],
    open: null,
    asking: null,
    more: false,
    window: { first: 1, last: 2 },
    ...changes,
  }
}

/** The week's events, each time with its day, as the backend writes a list of several days. */
const weekRows = [
  { n: 1, title: 'Team stand-up', when: 'Monday, December 7, 9:00–9:30 AM', where: 'Video call' },
  {
    n: 2,
    title: 'Late show',
    when: 'Monday, December 7 at 11:00 PM – Tuesday, December 8 at 1:00 AM',
    where: null,
  },
]

function clockView(changes: Partial<ClockView> = {}): ClockView {
  return {
    app: 'clock',
    version: 6,
    title: 'Clock',
    as_of: '2026-12-05T14:30:00Z',
    filter: { tab: null, search: null },
    tabs: [],
    rows: [
      { n: 1, text: 'Lunch with Sarah', when: '12:30 PM' },
      { n: 2, text: 'Submit the receipt', when: '5:00 PM' },
    ],
    open: null,
    asking: null,
    more: false,
    window: { first: 1, last: 2 },
    now: 'Saturday, December 5 at 2:30 PM',
    ...changes,
  }
}

/** A view of an app the page does not know, as it could arrive: only what every view has. */
const notesView = { app: 'notes', version: 2, title: 'Recent' } as unknown as View

const noop = () => {}

/** A list's feed that has nothing on its way and has said nothing, with any field changed. */
const feed = (changes: Partial<ListFeed> = {}): ListFeed => ({
  batch: null,
  ready: true,
  loaded: null,
  onMore: noop,
  onWindow: noop,
  asking: null,
  onNewer: null,
  refreshed: null,
  ...changes,
})

function shell(view: View, options: { locked?: boolean; failure?: string | null; feed?: ListFeed } = {}) {
  return renderToStaticMarkup(
    <AppShell
      view={view}
      locked={options.locked ?? false}
      failure={options.failure ?? null}
      feed={options.feed ?? feed()}
      onRow={noop}
      onTick={async () => true}
      changing={false}
      onBack={noop}
      onTab={noop}
      onSearch={noop}
      onSwitch={noop}
      onClose={noop}
    />,
  )
}

/** The text of `html` with its tags taken out, its pieces joined by `|`. */
const words = (html: string) => html.replace(/<[^>]+>/g, '|').split('|').filter(Boolean)
/** The words of `html` a screen reader hears: those of an `aria-hidden` copy left out. */
const heard = (html: string) => words(html.replace(/<span aria-hidden="true"[^>]*>[^<]*<\/span>/g, ''))
/** The markup of each list row, in order. */
const rowsOf = (html: string) => html.match(/<li[^>]*>[\s\S]*?<\/li>/g) ?? []
/** The markup of each tab's button, in order. */
const tabsOf = (html: string) => html.match(/<button[^>]*aria-pressed[^>]*>[^<]*<\/button>/g) ?? []
/** The markup of the head: everything up to the close button's end. */
const headOf = (html: string) =>
  html.slice(0, html.indexOf('</button>', html.indexOf(`id="${APP_CLOSE_ID}"`)) + '</button>'.length)
/** The opening tag of the button that switches app. */
const switcherOf = (html: string) => /<button[^>]*aria-label="Switch app, current: [^"]*"[^>]*>/.exec(html)?.[0] ?? ''

describe('the apps', () => {
  it('are Mail, Reminders, Calendar and Clock, in that order', () => {
    expect(APPS.map((app) => app.name)).toEqual(['Mail', 'Reminders', 'Calendar', 'Clock'])
    expect(APPS.map((app) => app.id)).toEqual(['mail', 'reminders', 'calendar', 'clock'])
  })

  it("are named by their own name, an app the page does not know by its id", () => {
    expect(appName('reminders')).toBe('Reminders')
    expect(appName('notes')).toBe('Notes')
  })
})

describe('the shell', () => {
  it("has each app's head: its name in the centre, a button that switches app, and a close button named after it", () => {
    for (const view of [remindersView(), calendarView(), clockView(), notesView]) {
      const name = appName(view.app)
      const head = headOf(shell(view))
      expect(head).toMatch(/^<div class="grid [^"]*grid-cols-\[2\.75rem_minmax\(0,1fr\)_2\.75rem\]/)
      expect(head).toMatch(
        new RegExp(
          `<h2 class="col-start-2 [^"]*justify-self-center[^"]*"><button type="button"[^>]*aria-haspopup="menu"[^>]*aria-label="Switch app, current: ${name}".*${name}<svg.*</button></h2>`,
        ),
      )
      expect(head).toContain(`id="${APP_CLOSE_ID}" aria-label="Close ${name}"`)
      expect(head.replace(/<[^>]+>/g, '')).toBe(name)
    }
  })

  it("switches app from a 2.75rem target with a chevron after the name, the pill's look kept", () => {
    const html = shell(remindersView())
    const switcher = switcherOf(html)
    expect(switcher).toMatch(/class="group flex min-h-11 /)
    expect(switcher).not.toContain('aria-disabled')
    expect(switcher).toContain('cursor-pointer')
    const pill = html.slice(html.indexOf(switcher) + switcher.length, html.indexOf('</button>', html.indexOf(switcher)))
    // Marked as the title the island folds into when it switches app.
    expect(pill).toMatch(/^<span data-island-title="" class="flex min-h-8 items-center gap-2 rounded-full bg-ink [^"]*text-paper [^"]*group-focus-visible:outline-2/)
    expect(pill).toMatch(/Reminders<svg aria-hidden="true" class="size-3 shrink-0" viewBox="0 0 12 12"[^>]*><path d="M3 4.5 6 7.5l3-3"><\/path><\/svg><\/span>$/)
  })

  it('lets the switcher wait as the tabs do while the rows wait: off, yet still in the focus order', () => {
    const switcher = switcherOf(shell(remindersView(), { locked: true }))
    expect(switcher).toContain('aria-disabled="true"')
    expect(switcher).toContain('cursor-default')
    expect(switcher).not.toMatch(/ disabled[ =>]/)
    expect(switcher).not.toContain('tabindex="-1"')
  })

  it("draws the tabs it is sent, the list's own selected; none for an app without tabs", () => {
    const tabs = tabsOf(shell(remindersView({ filter: { tab: 'week' } })))
    expect(tabs.map((tab) => tab.replace(/<[^>]+>/g, ''))).toEqual(['Today', 'This week', 'Later', 'Done'])
    expect(tabs.map((tab) => tab.includes('aria-pressed="true"'))).toEqual([false, true, false, false])
    expect(tabsOf(shell(calendarView())).map((tab) => tab.includes('aria-pressed="true"'))).toEqual([
      false,
      true,
      false,
    ])
    expect(shell(clockView())).not.toContain('aria-label="Lists"')
  })

  it('lets no tab be pressed while the rows wait', () => {
    expect(tabsOf(shell(remindersView(), { locked: true })).every((tab) => tab.includes('aria-disabled="true"'))).toBe(
      true,
    )
  })

  it('scrolls only the rows, under the pinned head and tabs', () => {
    const html = shell(remindersView())
    const start = html.indexOf('class="island-scroll')
    expect(rowsOf(html.slice(0, start))).toEqual([])
    expect(tabsOf(html.slice(0, start))).toHaveLength(4)
    expect(rowsOf(html.slice(start))).toHaveLength(3)
  })

  it("says in one line, with the app's name, when the app could not be reached", () => {
    const html = shell(remindersView(), { failure: failureLine('done', 'Reminders') })
    expect(html).toContain('<p role="status"')
    expect(html).toContain('Could not reach Reminders.')
    expect(rowsOf(html)).toHaveLength(3)
  })

  it('says each list is empty in its own words', () => {
    expect(shell(remindersView({ rows: [] }))).toContain('Nothing here.')
    expect(shell(calendarView({ rows: [] }))).toContain('Nothing on.')
    expect(shell(clockView({ rows: [] }))).toContain('Nothing else today.')
    for (const html of [shell(remindersView({ rows: [] })), shell(calendarView({ rows: [] }))]) {
      expect(rowsOf(html)).toEqual([])
    }
  })

  it('shows an app the page does not know as its head and one line, and nothing else', () => {
    const html = shell(notesView)
    expect(words(html)).toEqual(['Notes', 'Nothing to show.'])
    expect(html).toContain('aria-label="Close Notes"')
  })
})

describe('the end of a list', () => {
  /** `count` reminders, numbered from 1. */
  const reminders = (count: number) =>
    Array.from({ length: count }, (_, i) => ({
      n: i + 1,
      text: `Reminder ${i + 1}`,
      when: 'Sunday, December 6',
      done: false,
      overdue: false,
    }))
  /** The markup after the last row: where the list ends. */
  const endOf = (html: string) => html.slice(html.lastIndexOf('</li>'))

  it('marks every row with its number, so the rows on the screen can be told', () => {
    for (const html of [shell(remindersView()), shell(calendarView())]) {
      expect(rowsOf(html).map((row) => /data-row="(\d+)"/.exec(row)?.[1])).toEqual(
        rowsOf(html).map((_, i) => String(i + 1)),
      )
    }
  })

  it('is a quiet "Loading more…" row while the list goes on, in the muted ink, never a spinner', () => {
    const end = endOf(shell(remindersView({ rows: reminders(25), more: true })))
    expect(words(end)).toEqual(['Loading more…'])
    expect(end).toContain('text-ink-muted')
    expect(end).toContain('motion-reduce:animate-none')
    expect(end).not.toContain('role="status"')
  })

  it('offers to try again where the batch did not load, and the line says it failed', () => {
    const html = shell(remindersView({ rows: reminders(25), more: true }), {
      feed: feed({ batch: 'failed' }),
      failure: failureLine('more', 'Reminders'),
    })
    expect(words(endOf(html))).toEqual(['Try again'])
    expect(endOf(html)).toMatch(/<button type="button"[^>]*>Try again<\/button>/)
    expect(html).toContain('Could not reach Reminders.')
  })

  it('closes a list stopped at 200 with one line; a shorter list that is whole, with nothing', () => {
    const said = (html: string) => words(endOf(html)).map((word) => word.replaceAll('&#x27;', "'"))
    const events = reminders(200).map(({ n }) => ({ n, title: `Event ${n}`, when: '9:00 AM', where: null }))
    expect(said(shell(remindersView({ rows: reminders(200) })))).toEqual(["That's the first 200."])
    expect(said(shell(calendarView({ rows: events })))).toEqual(["That's the first 200."])
    expect(said(shell(remindersView({ rows: reminders(30) })))).toEqual([])
  })

  it('says in a polite live region how many came, and nothing before any did', () => {
    const live = (html: string) => /<p aria-live="polite" class="sr-only">([\s\S]*?)<\/p>/.exec(html)?.[1]
    expect(live(shell(remindersView({ more: true })))).toBe('')
    const html = shell(remindersView({ more: true }), { feed: feed({ loaded: { id: 1, line: '25 more reminders loaded' } }) })
    expect(words(live(html) ?? '')).toEqual(['25 more reminders loaded'])
  })
})

describe('a list waiting for a new one', () => {
  /** The element that holds the rows (and the end of the list), up to its first row. */
  const holder = (html: string) => {
    const start = html.indexOf('>', html.indexOf('class="island-scroll')) + '><div>'.length
    return html.slice(start, html.indexOf('>', start) + 1)
  }
  const asking = { run: 1, tab: 'later' }

  it('shows the tab pressed chosen at once, before the new list is in', () => {
    const tabs = tabsOf(shell(remindersView(), { feed: feed({ asking }) }))
    expect(tabs.map((tab) => tab.includes('aria-pressed="true"'))).toEqual([false, false, true, false])
    // The chosen tab's fill is the sliding indicator's, drawn over it: the tab itself carries no fill.
    // A search keeps the tab chosen until its list is in.
    const searching = tabsOf(shell(remindersView(), { feed: feed({ asking: { run: 1, tab: null } }) }))
    expect(searching.map((tab) => tab.includes('aria-pressed="true"'))).toEqual([true, false, false, false])
  })

  it('keeps its rows in place, quiet and out of reach of a press, the list busy; the tabs stay pressable', () => {
    const html = shell(remindersView(), { feed: feed({ asking }) })
    expect(holder(html)).toMatch(/^<div inert="" class="[^"]*\bopacity-45\b/)
    // Busy where a screen reader still reaches it: on the list, outside what is inert.
    expect(html).toContain('<div aria-busy="true" class="island-scroll')
    expect(rowsOf(html)).toHaveLength(3)
    expect(tabsOf(html).some((tab) => tab.includes('aria-disabled'))).toBe(false)
    const calm = shell(remindersView())
    expect(holder(calm)).not.toMatch(/inert|opacity-45/)
    expect(holder(calm)).toContain('transition-opacity')
    expect(calm).not.toContain('aria-busy')
  })

  it('says nothing of the wait at first: a fast answer shows no flash', () => {
    const html = shell(remindersView(), { feed: feed({ asking }) })
    expect(html).not.toContain('Loading…')
    expect(/<p aria-live="polite" class="sr-only">([\s\S]*?)<\/p>/.exec(html)?.[1]).toBe('')
  })

  it('offers a newer list of the same tab with one quiet control under the tabs', () => {
    const html = shell(remindersView(), { feed: feed({ onNewer: noop }) })
    const start = html.indexOf('class="island-scroll')
    expect(html.slice(0, start)).toMatch(/<button type="button"[^>]*>New mail · <span class="font-medium text-ink">Show<\/span><\/button>/)
    expect(shell(remindersView())).not.toContain('New mail')
  })

  it('eases in the rows of a list listed again and taken in place of the one shown', () => {
    expect(holder(shell(remindersView(), { feed: feed({ refreshed: 5 }) }))).toContain('starting:opacity-0')
    expect(holder(shell(remindersView()))).not.toContain('starting:')
  })
})

describe('Reminders in the island', () => {
  it('lists the reminders: number, tick, text and when in each row', () => {
    const rows = rowsOf(shell(remindersView()))
    expect(rows).toHaveLength(3)
    expect(heard(rows[1] ?? '')).toEqual(['2', 'Call the dentist', 'Sunday, December 6'])
    expect(rows[1]).toContain(`id="${reminderTickId(2)}" aria-label="Mark &quot;Call the dentist&quot; as done"`)
    expect(rows[1]).toMatch(/<button type="button"[^>]*class="group flex size-11 /)
  })

  it('says an overdue reminder in words, its time at 600 in the same muted ink', () => {
    const [overdue, due] = rowsOf(shell(remindersView()))
    expect(heard(overdue ?? '')).toEqual(['1', 'Return the library book', 'Overdue · Saturday, December 5'])
    expect(overdue).toMatch(/<span class="min-w-0 text-meta text-ink-muted tabular-nums font-semibold">Overdue · /)
    expect(due).not.toContain('Overdue')
    expect(due).not.toContain('font-semibold')
  })

  it('fills the tick of a done reminder, strikes and quiets its text, and offers to mark it not done', () => {
    const [row] = rowsOf(
      shell(
        remindersView({
          title: 'Done',
          filter: { tab: 'done' },
          rows: [{ n: 1, text: 'Water the plants', when: 'Friday, December 4', done: true, overdue: false }],
        }),
      ),
    )
    // Each part of the tick and the text is always drawn; what shows is a fill's scale and
    // a clip, so ticking and unticking are transitions (RemindersApp.tsx).
    const fill = (html = '') => /<span data-fill="" class="([^"]*)"/.exec(html)?.[1] ?? ''
    const check = (html = '') => /<span data-check="" class="([^"]*)"><svg/.exec(html)?.[1] ?? ''
    const struck = (html = '') => /<span aria-hidden="true" data-struck="([^"]*)" class="([^"]*)"><\/span>/.exec(html)
    const ink = (html = '') => /<span class="([^"]*\btext-ink\b[^"]*)">([^<]*)<\/span><span aria-hidden/.exec(html)
    expect(row).toContain('aria-label="Mark &quot;Water the plants&quot; as not done"')
    expect(fill(row)).toMatch(/\bbg-ink\b/)
    expect(fill(row)).not.toMatch(/scale-50|opacity-0/)
    expect(check(row)).toContain('[clip-path:inset(0)]')
    expect(check(row)).toContain('text-paper')
    expect(struck(row)?.[2]).toMatch(/\btext-ink-muted line-through\b.*\[clip-path:inset\(0\)\]/)
    // The struck copy is drawn from its attribute: the words are in the page once.
    expect(struck(row)?.[1]).toBe('Water the plants')
    expect(struck(row)?.[2]).toContain('before:content-[attr(data-struck)]')
    expect(row?.match(/Water the plants</g)).toHaveLength(1)
    expect(ink(row)?.[1]).toContain('[clip-path:inset(0_0_0_100%)]')
    expect(row).toContain('<span class="sr-only">Done.</span>')
    const [open] = rowsOf(shell(remindersView()))
    expect(fill(open)).toMatch(/\bscale-50 opacity-0\b/)
    expect(check(open)).toContain('[clip-path:inset(0_100%_0_0)]')
    expect(struck(open)?.[2]).toContain('[clip-path:inset(0_100%_0_0)]')
    expect(ink(open)?.[1]).toContain('[clip-path:inset(0)]')
    expect(ink(open)?.[2]).toBe('Return the library book')
    expect(open).not.toContain('Done.')
  })

  it('lets its tick give under a press (to 94%) while it can be pressed', () => {
    const [row] = rowsOf(shell(remindersView()))
    expect(row).toMatch(/<button type="button"[^>]*class="group [^"]*cursor-pointer active:scale-94"/)
    const [locked] = rowsOf(shell(remindersView(), { locked: true }))
    expect(locked).not.toContain('active:scale-94')
  })

  it('puts the time beside the text while both fit, and under it when not: one line that wraps', () => {
    const [row] = rowsOf(shell(remindersView()))
    expect(row).toMatch(/<div class="flex min-w-0 flex-wrap items-baseline [^"]*"><span class="min-w-0 grow /)
  })

  it('marks the row a question is about, and lets no tick be pressed while the rows wait', () => {
    const rows = rowsOf(shell(remindersView({ asking: 2 }), { locked: true }))
    expect(rows[1]).toContain('bg-tint')
    expect(rows[1]).toContain('Splash is asking about this one')
    expect(rows.filter((row) => row.includes('Splash is asking'))).toHaveLength(1)
    expect(rows.every((row) => row.includes('aria-disabled="true"') && row.includes('cursor-default'))).toBe(true)
    expect(rowsOf(shell(remindersView())).some((row) => row.includes('aria-disabled'))).toBe(false)
  })
})

describe('Calendar in the island', () => {
  it('lists the events of one day: number, time, title, and where under it when the event says', () => {
    const [stand, drinks] = rowsOf(shell(calendarView()))
    expect(words(stand ?? '')).toEqual(['1', '9:00–9:30 AM', 'Team stand-up', 'Video call'])
    expect(words(drinks ?? '')).toEqual(['2', '5:30–7:00 PM', 'Happy hour'])
    expect(stand).toContain('<span class="text-meta wrap-break-word text-ink-muted">Video call</span>')
    // The times are one column, as wide as the longest, each on one line.
    expect(stand).toContain('<span class="text-meta whitespace-nowrap text-ink-muted tabular-nums">9:00–9:30 AM</span>')
    expect(stand).toMatch(/^<li class="[^"]*\bcol-span-3 grid-cols-subgrid\b/)
    expect(shell(calendarView())).toMatch(/<ul class="grid grid-cols-\[1\.25rem_max-content_minmax\(0,1fr\)\] /)
  })

  it('puts a time that carries its day under the title, in a list of several days', () => {
    const html = shell(calendarView({ title: 'This week', filter: { tab: 'week', search: null }, rows: weekRows }))
    expect(html).toContain('<ul class="">')
    const [stand, late] = rowsOf(html)
    expect(words(stand ?? '')).toEqual(['1', 'Team stand-up', 'Monday, December 7, 9:00–9:30 AM', 'Video call'])
    expect(words(late ?? '')[1]).toBe('Late show')
    expect(stand).toMatch(/^<li class="[^"]*\bgrid grid-cols-\[1\.25rem_minmax\(0,1fr\)\]/)
    expect(stand).not.toContain('whitespace-nowrap')
  })

  it('tells a time that carries its day from times alone, on a 12- or 24-hour clock', () => {
    for (const when of ['10:00–11:00 AM', '11:30 AM–12:30 PM', '14:00–15:00', '9:00 am–9:30 am']) {
      expect(carriesDay(when), when).toBe(false)
    }
    for (const when of ['Monday, December 7, 2:00–3:30 PM', 'Thursday 10 December, 14:00–15:00', weekRows[1].when]) {
      expect(carriesDay(when), when).toBe(true)
    }
  })

  it('has rows that are not controls, and marks the row a question is about', () => {
    expect(rowsOf(shell(calendarView())).some((row) => row.includes('<button'))).toBe(false)
    const rows = rowsOf(shell(calendarView({ asking: 2 })))
    expect(rows[1]).toContain('bg-tint')
    expect(rows[1]).toContain('Splash is asking about this one')
    expect(rows[0]).not.toContain('bg-tint')
  })
})

describe('the Clock in the island', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it("shows the page's own time large, then its date, then what is still to come today; never the time in the view", () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(2026, 11, 5, 9, 30, 20))
    const face = clockFace(Date.now())
    const html = shell(clockView({ now: 'Thursday, December 3 at 4:47 PM' }))
    expect(html).toMatch(
      new RegExp(`<p class="font-display text-display tabular-nums">${face.time}${face.period === null ? '' : ` <span[^>]*>${face.period}</span>`}</p>`),
    )
    expect(html).toContain(`<p class="text-message text-ink-muted">${face.date}</p>`)
    expect(html).not.toContain('4:47')
    expect(html).not.toContain('Thursday')
    expect(html).toContain('>Still to come today</h3>')
    const start = html.indexOf('class="island-scroll')
    expect(html.slice(0, start)).toContain(face.time)
    expect(words(rowsOf(html)[0] ?? '')).toEqual(['1', 'Lunch with Sarah', '12:30 PM'])
    expect(rowsOf(html).some((row) => row.includes('<button'))).toBe(false)
  })

  it('is never locked: it has no question', () => {
    expect(askingRow(clockView())).toBeNull()
    expect(rowsLocked(clockView(), false)).toBe(false)
    expect(askingRow(notesView)).toBeNull()
    expect(rowsLocked(notesView, false)).toBe(false)
  })
})

describe("the Clock's face", () => {
  // 14:30:40 UTC on Saturday, December 5, 2026.
  const at = Date.UTC(2026, 11, 5, 14, 30, 40)

  it('is the time and date at that moment, its half of the day apart', () => {
    expect(clockFace(at, 'en-US', 'UTC')).toEqual({ time: '2:30', period: 'PM', date: 'Saturday, December 5' })
    expect(clockFace(Date.UTC(2026, 11, 5, 0, 5), 'en-US', 'UTC')).toEqual({
      time: '12:05',
      period: 'AM',
      date: 'Saturday, December 5',
    })
  })

  it("follows the device's time zone, its date included", () => {
    expect(clockFace(at, 'en-US', 'America/Los_Angeles')).toEqual({
      time: '6:30',
      period: 'AM',
      date: 'Saturday, December 5',
    })
    expect(clockFace(at, 'en-US', 'Pacific/Auckland')).toEqual({
      time: '3:30',
      period: 'AM',
      date: 'Sunday, December 6',
    })
  })

  it("follows the device's language: a 24-hour clock has no half of the day", () => {
    expect(clockFace(at, 'en-GB', 'UTC')).toEqual({ time: '14:30', period: null, date: 'Saturday 5 December' })
  })
})

describe('a click on an app', () => {
  function fakeApi(result: ViewResult) {
    const calls: [string, ViewAction, number | null][] = []
    const api = {
      view: async (id: string, click: ViewAction, version: number | null) => {
        calls.push([id, click, version])
        return result
      },
    }
    return { api, calls }
  }

  it('sends a tick with the row and the version it was made on', async () => {
    const answer = remindersView({ version: 5 })
    const { api, calls } = fakeApi({ kind: 'view', view: answer })
    expect(await clickView(api, 't', remindersView(), { action: 'done', row: 2 }, false)).toEqual({
      kind: 'view',
      view: answer,
    })
    await clickView(api, 't', remindersView(), { action: 'undone', row: 1 }, false)
    expect(calls).toEqual([
      ['t', { action: 'done', row: 2 }, 4],
      ['t', { action: 'undone', row: 1 }, 4],
    ])
  })

  it('sends no tick while a question waits or a turn runs', async () => {
    for (const [view, running] of [
      [remindersView({ asking: 2 }), false],
      [remindersView(), true],
    ] as const) {
      const { api, calls } = fakeApi({ kind: 'view', view })
      expect(await clickView(api, 't', view, { action: 'done', row: 1 }, running)).toEqual({ kind: 'none' })
      expect(await clickView(api, 't', view, { action: 'undone', row: 1 }, running)).toEqual({ kind: 'none' })
      expect(calls).toEqual([])
    }
  })

  it('asks for the next batch on the version it was made on, and not while a question waits or a turn runs', async () => {
    const answer = remindersView({ version: 5 })
    const { api, calls } = fakeApi({ kind: 'view', view: answer })
    expect(await clickView(api, 't', remindersView({ more: true }), { action: 'more' }, false)).toEqual({
      kind: 'view',
      view: answer,
    })
    expect(calls).toEqual([['t', { action: 'more' }, 4]])
    for (const [view, running] of [
      [remindersView({ more: true, asking: 2 }), false],
      [remindersView({ more: true }), true],
    ] as const) {
      const idle = fakeApi({ kind: 'view', view })
      expect(await clickView(idle.api, 't', view, { action: 'more' }, running)).toEqual({ kind: 'none' })
      expect(idle.calls).toEqual([])
    }
    expect(failureLine('more', 'Mail')).toBe('Could not reach Mail.')
  })

  it('starts an app by its id, with no version', async () => {
    const view = calendarView()
    const { api, calls } = fakeApi({ kind: 'view', view })
    expect(await startApp(api, 't', 'calendar')).toEqual({ kind: 'view', view })
    expect(calls).toEqual([['t', { action: 'start', app: 'calendar' }, null]])
    // The backend that does not have the app yet answers 422: a failure, said by name.
    expect(await startApp(fakeApi({ kind: 'failed' }).api, 't', 'clock')).toEqual({ kind: 'error' })
    expect(failureLine('start', appName('clock'))).toBe('Could not reach Clock.')
  })
})

describe('the focus after a tick', () => {
  const after = (texts: string[]) =>
    remindersView({
      rows: texts.map((text, index) => ({ n: index + 1, text, when: 'Today', done: false, overdue: false })),
    })

  it('goes to the tick of the row that took its number, else of the last row', () => {
    expect(focusAfterTick(after(['a', 'b', 'c']), 2)).toBe(reminderTickId(2))
    expect(focusAfterTick(after(['a', 'b']), 3)).toBe(reminderTickId(2))
  })

  it('goes to the close button when the list is empty or the app is gone', () => {
    expect(focusAfterTick(after([]), 1)).toBe(APP_CLOSE_ID)
    expect(focusAfterTick(null, 1)).toBe(APP_CLOSE_ID)
    expect(focusAfterTick(calendarView(), 1)).toBe(APP_CLOSE_ID)
  })
})

describe('a ticked row on its way out', () => {
  it('keeps its name while the list is listed again and the numbers change; two alike go by their order', () => {
    const [first] = keyedRows(remindersView().rows.slice(1))
    const [again] = keyedRows([{ ...remindersView().rows[1], n: 1 }])
    expect(first.key).toBe(again.key)
    const twins = keyedRows([remindersView().rows[1], { ...remindersView().rows[1], n: 2 }])
    expect(new Set(twins.map(({ key }) => key)).size).toBe(2)
  })

  it('is found on a newer list by its text, its time and whether it is done, not by its number', () => {
    const dentist = remindersView().rows[1]
    const newer = [{ ...dentist, n: 1 }, remindersView().rows[2]]
    expect(sameRow(newer, dentist)?.n).toBe(1)
    expect(sameRow(newer, { ...dentist, done: true })).toBeUndefined()
  })

  it("is ticked by the assistant's change once its yes was given, when the question changes whether it is done", () => {
    const status = reminder('r1', {
      title: 'Change this reminder?',
      rows: [
        { label: 'Reminder', value: 'Call the dentist', was: null },
        { label: 'Status', value: 'Done', was: 'Not done' },
      ],
    })
    expect(changesDone([text('Sure.'), asked(status, 'doing')])).toBe(true)
    expect(changesDone([asked(status, 'done')])).toBe(true)
    for (const outcome of ['waiting', 'declined', 'failed', 'left'] as const) {
      expect(changesDone([asked(status, outcome)]), outcome).toBe(false)
    }
    // A question with no "Status" row (a delete) does not tick; nor does an older one.
    expect(changesDone([asked(reminder('r2'), 'done')])).toBe(false)
    expect(changesDone([asked(status, 'done'), asked(reminder('r2'), 'done')])).toBe(false)
    expect(changesDone([])).toBe(false)
  })

  it('names a list by its app, title, tab and search, as the island keys its scrolling part', () => {
    expect(listName(remindersView())).toBe('reminders|Today|today|null')
    expect(listName(calendarView())).toBe('calendar|Tomorrow|tomorrow|null')
  })

  it('ticks in 180ms, and Splash cheers for 700ms', () => {
    const css = readFileSync(join(import.meta.dirname, '..', 'src', 'index.css'), 'utf8')
    expect(css).toContain('--motion-tick: 180ms;')
    expect(css).toContain('--motion-cheer: 700ms;')
    expect(TICK_HOLD_MS).toBe(600)
  })
})

describe('the tabs', () => {
  it("draw one indicator over the line, a copy of the tabs in the chosen look, hidden from screen readers", () => {
    const html = shell(remindersView({ filter: { tab: 'week' } }))
    const indicators = html.match(/<div aria-hidden="true" data-tab-indicator=""[^>]*>/g) ?? []
    expect(indicators).toHaveLength(1)
    expect(indicators[0]).toContain('pointer-events-none absolute inset-0')
    // One soft pill of the island's tint, gaps and all, as it slides between tabs.
    expect(indicators[0]).toContain(' bg-tint ')
    expect(indicators[0]).toContain('transition-[clip-path] duration-(--motion-base) ease-out')
    // Until it is placed, it shows none of the tabs.
    expect(indicators[0]).toContain('[clip-path:inset(50%)]')
    // Every tab drawn alike under it, muted words with no outline: the pill is the indicator's.
    for (const tab of tabsOf(html)) expect(tab).toContain('border-transparent px-3 text-meta font-medium whitespace-nowrap text-ink-muted')
    expect(html).toMatch(/aria-label="Lists" role="group" class="island-tabs relative /)
    expect(shell(clockView())).not.toContain('data-tab-indicator')
  })
})
