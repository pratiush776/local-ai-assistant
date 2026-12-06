import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { AppShell } from '../src/components/AppShell'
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
import { focusAfterTick, reminderTickId } from '../src/core/reminders'
import { clockFace } from '../src/core/time'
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
    ...changes,
  }
}

function calendarView(changes: Partial<CalendarView> = {}): CalendarView {
  return {
    app: 'calendar',
    version: 5,
    title: 'Tomorrow',
    tabs: [
      { id: 'today', label: 'Today' },
      { id: 'tomorrow', label: 'Tomorrow' },
      { id: 'week', label: 'This week' },
    ],
    filter: { tab: 'tomorrow' },
    rows: [
      { n: 1, title: 'Team stand-up', when: '9:00 AM', where: 'Video call' },
      { n: 2, title: 'Happy hour', when: '5:30 PM', where: null },
    ],
    asking: null,
    ...changes,
  }
}

function clockView(changes: Partial<ClockView> = {}): ClockView {
  return {
    app: 'clock',
    version: 6,
    title: 'Clock',
    tabs: [],
    filter: { tab: null },
    now: '9:30 AM · Friday, December 5',
    rows: [
      { n: 1, text: 'Lunch with Sarah', when: '12:30 PM' },
      { n: 2, text: 'Submit the receipt', when: '5:00 PM' },
    ],
    ...changes,
  }
}

/** A view of an app the page does not know, as it could arrive: only what every view has. */
const notesView = { app: 'notes', version: 2, title: 'Recent' } as unknown as View

const noop = () => {}

function shell(view: View, options: { locked?: boolean; failure?: string | null } = {}) {
  return renderToStaticMarkup(
    <AppShell
      view={view}
      locked={options.locked ?? false}
      failure={options.failure ?? null}
      onRow={noop}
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
    expect(pill).toMatch(/^<span class="flex min-h-8 items-center gap-2 rounded-full bg-ink [^"]*text-paper [^"]*group-focus-visible:outline-2/)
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

describe('Reminders in the island', () => {
  it('lists the reminders: number, tick, text and when in each row', () => {
    const rows = rowsOf(shell(remindersView()))
    expect(rows).toHaveLength(3)
    expect(words(rows[1] ?? '')).toEqual(['2', 'Call the dentist', 'Sunday, December 6'])
    expect(rows[1]).toContain(`id="${reminderTickId(2)}" aria-label="Mark &quot;Call the dentist&quot; as done"`)
    expect(rows[1]).toMatch(/<button type="button"[^>]*class="group flex size-11 /)
  })

  it('says an overdue reminder in words, its time at 600 in the same muted ink', () => {
    const [overdue, due] = rowsOf(shell(remindersView()))
    expect(words(overdue ?? '')).toEqual(['1', 'Return the library book', 'Overdue · Saturday, December 5'])
    expect(overdue).toMatch(/<span class="min-w-0 text-meta text-ink-muted tabular-nums font-semibold">Overdue · /)
    expect(due).not.toContain('Overdue')
    expect(due).not.toContain('font-semibold')
  })

  it('fills the tick of a done reminder, quiets its text, and offers to mark it not done', () => {
    const [row] = rowsOf(
      shell(
        remindersView({
          title: 'Done',
          filter: { tab: 'done' },
          rows: [{ n: 1, text: 'Water the plants', when: 'Friday, December 4', done: true, overdue: false }],
        }),
      ),
    )
    expect(row).toContain('aria-label="Mark &quot;Water the plants&quot; as not done"')
    expect(row).toContain('border-ink bg-ink text-paper')
    expect(row).toContain('<svg')
    expect(row).toContain('text-ink-muted">Water the plants</span>')
    expect(row).toContain('<span class="sr-only">Done.</span>')
    const [open] = rowsOf(shell(remindersView()))
    expect(open).not.toContain('bg-ink')
    expect(open).not.toContain('<svg')
    expect(open).toContain('text-ink">Return the library book</span>')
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
  it('lists the events: number, time, title, and where under it when the event says', () => {
    const [stand, drinks] = rowsOf(shell(calendarView()))
    expect(words(stand ?? '')).toEqual(['1', '9:00 AM', 'Team stand-up', 'Video call'])
    expect(words(drinks ?? '')).toEqual(['2', '5:30 PM', 'Happy hour'])
    expect(stand).toContain('<span class="text-meta wrap-break-word text-ink-muted">Video call</span>')
    expect(stand).toContain('<span class="text-meta text-ink-muted tabular-nums">9:00 AM</span>')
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
  it('shows the time large, then the date, then what is still to come today', () => {
    const html = shell(clockView())
    expect(html).toMatch(/<p class="font-display text-display tabular-nums">9:30 <span[^>]*>AM<\/span><\/p>/)
    expect(html).toContain('<p class="text-message text-ink-muted">Friday, December 5</p>')
    expect(html).toContain('>Still to come today</h3>')
    const start = html.indexOf('class="island-scroll')
    expect(html.slice(0, start)).toContain('9:30')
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
  const at = (hours: number, minutes: number, seconds = 0) => new Date(2026, 11, 5, hours, minutes, seconds).getTime()

  it('is the time the backend wrote, within the minute it was received', () => {
    expect(clockFace('9:30 AM · Saturday, December 5', at(9, 30, 40), at(9, 30, 59))).toEqual({
      time: '9:30',
      period: 'AM',
      date: 'Saturday, December 5',
    })
  })

  it("moves on as each minute of the page's own clock turns", () => {
    expect(clockFace('9:30 AM · Saturday, December 5', at(9, 30, 40), at(9, 31, 0)).time).toBe('9:31')
    expect(clockFace('11:59 AM · Saturday, December 5', at(11, 59), at(12, 0))).toMatchObject({
      time: '12:00',
      period: 'PM',
    })
    expect(clockFace('12:05 PM · Saturday, December 5', at(12, 5), at(13, 0)).time).toBe('1:00')
  })

  it('keeps a 24-hour clock, and writes the next day past midnight', () => {
    expect(clockFace('09:30 · Saturday, December 5', at(9, 30), at(9, 45))).toEqual({
      time: '09:45',
      period: null,
      date: 'Saturday, December 5',
    })
    expect(clockFace('11:59 PM · Saturday, December 5', at(23, 59), at(23, 59) + 2 * 60_000)).toEqual({
      time: '12:01',
      period: 'AM',
      date: 'Sunday, December 6',
    })
  })

  it('shows a time it can not read as written, and does not move it', () => {
    expect(clockFace('half past nine · Saturday, December 5', at(9, 30), at(10, 0))).toEqual({
      time: 'half past nine',
      period: null,
      date: 'Saturday, December 5',
    })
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
