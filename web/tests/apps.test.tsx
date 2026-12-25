import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ASKING, GO_TO_CHAT, type ListFeed } from '../src/components/AppList'
import { AppShell, type RowWait } from '../src/components/AppShell'
import { ROW_CONTROLS_WIDTH } from '../src/components/RowControls'
import { TICK_HOLD_MS } from '../src/components/useTicks'
import { APP_CLOSE_ID, APPS, appName, failureLine, fitsContent, REFUSED_LINE } from '../src/core/apps'
import { listName, sameRef, type ListName, type Look } from '../src/core/looks'
import { doneChanging, reminderTickId } from '../src/core/reminders'
import { focusAfterTick } from '../src/core/rowFocus'
import { carriesDay, clockFace } from '../src/core/time'
import type { AppId, AppTab, CalendarRow, ClockRow, EventRow, ReminderRow, Ref, Row, Status } from '../src/core/types'
import { asked, made, reminder, text } from './helpers'

const REMINDER_TABS: AppTab[] = [
  { id: 'today', label: 'Today' },
  { id: 'week', label: 'This week' },
  { id: 'later', label: 'Later' },
  { id: 'done', label: 'Done' },
]
const CALENDAR_TABS: AppTab[] = [
  { id: 'today', label: 'Today' },
  { id: 'tomorrow', label: 'Tomorrow' },
  { id: 'week', label: 'This week' },
]

/** Today's reminders of the prototype's mockups. */
const reminderRows: ReminderRow[] = [
  { ref: { kind: 'reminder', id: 'reminder-11' }, pos: 1, text: 'Return the library book', when: 'Saturday, December 5', date: '2026-12-06', time: null, done: false, overdue: true, note: null },
  { ref: { kind: 'reminder', id: 'reminder-12' }, pos: 2, text: 'Call the dentist', when: 'Sunday, December 6', date: '2026-12-06', time: null, done: false, overdue: false, note: null },
  { ref: { kind: 'reminder', id: 'reminder-13' }, pos: 3, text: 'Submit the receipt', when: 'Sunday, December 6 at 5:00 PM', date: '2026-12-06', time: '17:00', done: false, overdue: false, note: null },
]

const calendarRows: EventRow[] = [
  {
    ref: { kind: 'event', id: 'event-e1' },
    pos: 1,
    title: 'Team stand-up',
    when: '9:00–9:30 AM',
    date: '2026-12-07',
    start: '09:00',
    end: '09:30',
    where: 'Video call',
    invited_by: null,
  },
  {
    ref: { kind: 'event', id: 'event-e2' },
    pos: 2,
    title: 'Happy hour',
    when: '5:30–7:00 PM',
    date: '2026-12-07',
    start: '17:30',
    end: '19:00',
    where: null,
    invited_by: null,
  },
]

/** The week's events, each time with its day, as the backend writes a list of several days. */
const weekRows: EventRow[] = [
  {
    ref: { kind: 'event', id: 'event-e1' },
    pos: 1,
    title: 'Team stand-up',
    when: 'Monday, December 7, 9:00–9:30 AM',
    date: '2026-12-07',
    start: '09:00',
    end: '09:30',
    where: 'Video call',
    invited_by: null,
  },
  {
    ref: { kind: 'event', id: 'event-e3' },
    pos: 2,
    title: 'Late show',
    when: 'Monday, December 7 at 11:00 PM – Tuesday, December 8 at 1:00 AM',
    date: '2026-12-07',
    start: '23:00',
    end: '01:00',
    where: null,
    invited_by: null,
  },
]

const clockRows: ClockRow[] = [
  { ref: { kind: 'reminder', id: 'reminder-21' }, pos: 1, text: 'Lunch with Sarah', when: '12:30 PM' },
  { ref: { kind: 'event', id: 'event-e9' }, pos: 2, text: 'Submit the receipt', when: '5:00 PM' },
]

const noop = () => {}

/** A list's feed that has nothing on its way and has said nothing, with any field changed. */
const feed = (changes: Partial<ListFeed> = {}): ListFeed => ({
  batch: null,
  ready: true,
  loaded: null,
  onMore: noop,
  onSeen: noop,
  asking: null,
  ...changes,
})

/** No question waits on any row. */
const free: RowWait = () => null

interface Drawn {
  status?: Status
  rows?: readonly Row[]
  tabs?: AppTab[]
  chosen?: string | null
  list?: ListName
  more?: boolean
  failure?: string | null
  feed?: ListFeed
  wait?: RowWait
}

/** The island with `app` open on a list, as ChatApp draws it. */
function shell(app: string, options: Drawn = {}) {
  const chosen = options.chosen ?? null
  const look: Look = { app: app as AppId, list: options.list ?? { tab: chosen }, open: null }
  return renderToStaticMarkup(
    <AppShell
      look={look}
      status={options.status}
      name={listName(look)}
      rows={options.rows ?? []}
      rowsIn
      tabs={options.tabs ?? []}
      chosen={chosen}
      more={options.more ?? false}
      back="Today"
      open={undefined}
      conversation={null}
      arriving={false}
      failure={options.failure ?? null}
      feed={options.feed ?? feed()}
      wait={options.wait ?? free}
      changing={[]}
      onOpen={noop}
      onFollow={noop}
      onOpenChat={noop}
      onTick={async () => true}
      onChange={async () => ({ done: true })}
      onReminder={async () => ({ done: true })}
      onEvent={async () => ({ done: true })}
      onDraft={async () => ({ done: true })}
      leavingRef={{ current: null }}
      adding={false}
      onAddFile={noop}
      heard=""
      onBack={noop}
      onTab={noop}
      onSearch={noop}
      onSwitch={noop}
      onClose={noop}
    />,
  )
}

const reminders = (options: Drawn = {}) =>
  shell('reminders', { rows: reminderRows, tabs: REMINDER_TABS, chosen: 'today', ...options })
const calendar = (options: Drawn = {}) =>
  shell('calendar', { rows: calendarRows, tabs: CALENDAR_TABS, chosen: 'tomorrow', ...options })
const clock = (options: Drawn = {}) => shell('clock', { rows: clockRows, ...options })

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
  it('are Mail, Reminders, Calendar, Clock and Knowledge, in that order', () => {
    expect(APPS.map((app) => app.name)).toEqual(['Mail', 'Reminders', 'Calendar', 'Clock', 'Knowledge'])
    expect(APPS.map((app) => app.id)).toEqual(['mail', 'reminders', 'calendar', 'clock', 'knowledge'])
  })

  it("are named by their own name, an app the page does not know by its id", () => {
    expect(appName('reminders')).toBe('Reminders')
    expect(appName('notes')).toBe('Notes')
  })
})

describe('the shell', () => {
  it("has each app's head: its name in the centre, a button that switches app, and a close button named after it", () => {
    for (const [app, html] of [
      ['reminders', reminders()],
      ['calendar', calendar()],
      ['clock', clock()],
      ['notes', shell('notes')],
    ]) {
      const name = appName(app)
      const head = headOf(html)
      expect(head).toContain('grid-cols-[var(--spacing-11)_minmax(0,1fr)_var(--spacing-11)]')
      expect(head).toMatch(
        new RegExp(
          `<h2 class="col-start-2 [^"]*justify-self-center[^"]*"><button type="button"[^>]*aria-haspopup="menu"[^>]*aria-label="Switch app, current: ${name}".*${name}<svg.*</button></h2>`,
        ),
      )
      expect(head).toContain(`id="${APP_CLOSE_ID}" aria-label="Close ${name}"`)
      expect(head.replace(/<[^>]+>/g, '')).toBe(name)
    }
  })

  it("switches app from a 2.75rem target with a chevron after the name, the pill's look kept, never off", () => {
    const html = reminders()
    const switcher = switcherOf(html)
    expect(switcher).toMatch(/class="group flex min-h-11 /)
    expect(switcher).not.toContain('aria-disabled')
    expect(switcher).toContain('cursor-pointer')
    const pill = html.slice(html.indexOf(switcher) + switcher.length, html.indexOf('</button>', html.indexOf(switcher)))
    // Marked as the title the island folds into when it switches app.
    expect(pill).toMatch(/^<span data-island-title="" class="flex min-h-8 items-center gap-2 rounded-full bg-ink [^"]*text-paper [^"]*group-focus-visible:outline-2/)
    expect(pill).toMatch(/Reminders<svg aria-hidden="true" class="size-3 shrink-0" viewBox="0 0 12 12"[^>]*><path d="M3 4.5 6 7.5l3-3"><\/path><\/svg><\/span>$/)
  })

  it("draws the app's tabs, the list's own selected; none for an app without tabs; none is ever off", () => {
    const tabs = tabsOf(reminders({ chosen: 'week' }))
    expect(tabs.map((tab) => tab.replace(/<[^>]+>/g, ''))).toEqual(['Today', 'This week', 'Later', 'Done'])
    expect(tabs.map((tab) => tab.includes('aria-pressed="true"'))).toEqual([false, true, false, false])
    expect(tabs.some((tab) => tab.includes('aria-disabled'))).toBe(false)
    expect(tabsOf(calendar()).map((tab) => tab.includes('aria-pressed="true"'))).toEqual([false, true, false])
    expect(clock()).not.toContain('aria-label="Lists"')
  })

  it('scrolls only the rows, under the pinned head and tabs', () => {
    const html = reminders()
    const start = html.indexOf('class="island-scroll')
    expect(rowsOf(html.slice(0, start))).toEqual([])
    expect(tabsOf(html.slice(0, start))).toHaveLength(4)
    expect(rowsOf(html.slice(start))).toHaveLength(3)
  })

  it("says in one line, with the app's name, when the app could not be reached; the rows kept stay", () => {
    const html = reminders({ failure: failureLine('list', 'reminders') })
    expect(html).toContain('<p role="status"')
    expect(html).toContain('Could not reach Reminders.')
    expect(rowsOf(html)).toHaveLength(3)
  })

  it('says each list is empty in its own words', () => {
    expect(reminders({ rows: [] })).toContain('Nothing here.')
    expect(calendar({ rows: [] })).toContain('Nothing on.')
    expect(shell('mail', { rows: [], tabs: [{ id: 'all', label: 'Latest' }], chosen: 'all' })).toContain('No emails here.')
    for (const html of [reminders({ rows: [] }), calendar({ rows: [] })]) {
      expect(rowsOf(html)).toEqual([])
    }
  })

  it('shows an app the page does not know as its head and one line, and nothing else', () => {
    const html = shell('notes')
    expect(words(html)).toEqual(['Notes', 'Nothing to show.'])
    expect(html).toContain('aria-label="Close Notes"')
  })
})

describe('the end of a list', () => {
  /** `count` reminders, at positions from 1. */
  const many = (count: number): ReminderRow[] =>
    Array.from({ length: count }, (_, i) => ({
      ref: { kind: 'reminder', id: String(100 + i) },
      pos: i + 1,
      text: `Reminder ${i + 1}`,
      when: 'Sunday, December 6',
      date: '2026-12-06',
      time: null,
      done: false,
      overdue: false,
      note: null,
    }))
  /** The markup after the last row: where the list ends. */
  const endOf = (html: string) => html.slice(html.lastIndexOf('</li>'))

  it('marks every row with its position on the list, everywhere, and numbers it where the list draws numbers', () => {
    // Rows from further down a list: their marks are their positions, not their places here.
    const later = (rows: readonly { pos: number }[]) => rows.map((row) => ({ ...row, pos: row.pos + 25 }))
    const numbered = [
      reminders({ rows: later(reminderRows) as ReminderRow[] }),
    ]
    const events = calendar({ rows: later(calendarRows) as CalendarRow[] })
    for (const html of [...numbered, events]) {
      const rows = rowsOf(html)
      expect(rows.map((row) => /data-row="(\d+)"/.exec(row)?.[1])).toEqual(rows.map((_, i) => String(i + 26)))
    }
    for (const html of numbered) {
      const rows = rowsOf(html)
      expect(rows.map((row) => words(row)[0])).toEqual(rows.map((_, i) => String(i + 26)))
    }
    // Calendar's order is its times: its rows lead with the time.
    expect(rowsOf(events).map((row) => words(row)[0])).toEqual(calendarRows.map((row) => row.when))
  })

  it('is a quiet "Loading more…" row while the list goes on, in the muted ink, never a spinner', () => {
    const end = endOf(reminders({ rows: many(25), more: true }))
    expect(words(end)).toEqual(['Loading more…'])
    expect(end).toContain('text-ink-muted')
    expect(end).toContain('motion-reduce:animate-none')
    expect(end).not.toContain('role="status"')
  })

  it('offers to try again where the batch did not load, and the line says it failed', () => {
    const html = reminders({
      rows: many(25),
      more: true,
      feed: feed({ batch: 'failed' }),
      failure: failureLine('list', 'reminders'),
    })
    expect(words(endOf(html))).toEqual(['Try again'])
    expect(endOf(html)).toMatch(/<button type="button"[^>]*>Try again<\/button>/)
    expect(html).toContain('Could not reach Reminders.')
  })

  it('closes a list stopped at 200 with one line; a shorter list that is whole, with nothing', () => {
    const said = (html: string) => words(endOf(html)).map((word) => word.replaceAll('&#x27;', "'"))
    const events: CalendarRow[] = many(200).map(({ ref, pos }) => ({
      ref: { kind: 'event', id: ref.id },
      pos,
      title: `Event ${pos}`,
      when: '9:00 AM',
      date: '2026-12-07',
      start: '09:00',
      end: '09:30',
      where: null,
      invited_by: null,
    }))
    expect(said(reminders({ rows: many(200) }))).toEqual(["That's the first 200."])
    expect(said(calendar({ rows: events }))).toEqual(["That's the first 200."])
    expect(said(reminders({ rows: many(30) }))).toEqual([])
  })

  it('says in a polite live region how many came, and nothing before any did', () => {
    const live = (html: string) => /<p aria-live="polite" class="sr-only">([\s\S]*?)<\/p>/.exec(html)?.[1]
    expect(live(reminders({ more: true }))).toBe('')
    const html = reminders({ more: true, feed: feed({ loaded: { id: 1, line: '25 more reminders loaded' } }) })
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
    const tabs = tabsOf(reminders({ feed: feed({ asking }) }))
    expect(tabs.map((tab) => tab.includes('aria-pressed="true"'))).toEqual([false, false, true, false])
    // A search keeps the tab chosen until its list is in.
    const searching = tabsOf(reminders({ feed: feed({ asking: { run: 1, tab: null } }) }))
    expect(searching.map((tab) => tab.includes('aria-pressed="true"'))).toEqual([true, false, false, false])
  })

  it('keeps its rows in place, quiet and out of reach of a press, the list busy; the tabs stay pressable', () => {
    const html = reminders({ feed: feed({ asking }) })
    expect(holder(html)).toMatch(/^<div inert="" class="[^"]*\bopacity-45\b/)
    // Busy where a screen reader still reaches it: on the list, outside what is inert.
    expect(html).toContain('<div aria-busy="true" class="island-scroll')
    expect(rowsOf(html)).toHaveLength(3)
    expect(tabsOf(html).some((tab) => tab.includes('aria-disabled'))).toBe(false)
    const calm = reminders()
    expect(holder(calm)).not.toMatch(/inert|opacity-45/)
    expect(holder(calm)).toContain('transition-opacity')
    expect(calm).not.toContain('aria-busy')
  })

  it('says nothing of the wait at first: a fast answer shows no flash', () => {
    const html = reminders({ feed: feed({ asking }) })
    expect(html).not.toContain('Loading…')
    expect(/<p aria-live="polite" class="sr-only">([\s\S]*?)<\/p>/.exec(html)?.[1]).toBe('')
  })
})

describe('Reminders in the island', () => {
  it('lists the reminders: number, tick, text and when in each row', () => {
    const rows = rowsOf(reminders())
    expect(rows).toHaveLength(3)
    expect(heard(rows[1] ?? '')).toEqual(['2', 'Call the dentist', 'Sunday, December 6'])
    expect(rows[1]).toContain(`id="${reminderTickId(2)}" aria-label="Mark &quot;Call the dentist&quot; as done"`)
    expect(rows[1]).toMatch(/<button type="button"[^>]*class="group flex size-11 /)
  })

  it('says an overdue reminder in words, its time at 600 in the same muted ink', () => {
    const [overdue, due] = rowsOf(reminders())
    expect(heard(overdue ?? '')).toEqual(['1', 'Return the library book', 'Overdue · Saturday, December 5'])
    expect(overdue).toMatch(/<span class="min-w-0 text-meta text-ink-muted tabular-nums font-semibold">Overdue · /)
    expect(due).not.toContain('Overdue')
    expect(due).not.toContain('font-semibold')
  })

  it('fills the tick of a done reminder, strikes and quiets its text, and offers to mark it not done', () => {
    const [row] = rowsOf(
      reminders({
        chosen: 'done',
        rows: [{ ref: { kind: 'reminder', id: 'reminder-9' }, pos: 1, text: 'Water the plants', when: 'Friday, December 4', date: '2026-12-06', time: null, done: true, overdue: false, note: null }],
      }),
    )
    // Each part of the tick and the text is always drawn; what shows is a fill's scale and
    // a clip, so ticking and unticking are transitions (RowTick).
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
    const [open] = rowsOf(reminders())
    expect(fill(open)).toMatch(/\bscale-50 opacity-0\b/)
    expect(check(open)).toContain('[clip-path:inset(0_100%_0_0)]')
    expect(struck(open)?.[2]).toContain('[clip-path:inset(0_100%_0_0)]')
    expect(ink(open)?.[1]).toContain('[clip-path:inset(0)]')
    expect(ink(open)?.[2]).toBe('Return the library book')
    expect(open).not.toContain('Done.')
  })

  it('puts the time beside the text while both fit, and under it when not: one line that wraps', () => {
    const [row] = rowsOf(reminders())
    expect(row).toMatch(/<div class="flex min-w-0 flex-wrap items-baseline [^"]*"><span class="min-w-0 grow /)
  })
})

describe('a row a waiting question is about', () => {
  /** A question waits on the item `ref`, in another chat (`elsewhere`) or in this one. */
  const waitOn =
    (ref: Ref, elsewhere: boolean): RowWait =>
    (each) =>
      sameRef(each, ref) ? { onGoTo: elsewhere ? noop : null } : null

  it('is locked in Reminders: tinted, its tick off and still in the focus order, a line saying so; the others are not', () => {
    const rows = rowsOf(reminders({ wait: waitOn(reminderRows[1].ref, true) }))
    expect(rows[1]).toContain('bg-tint')
    expect(rows[1]).toContain(ASKING)
    expect(rows[1]).toMatch(/aria-disabled="true"[^>]*class="group [^"]*cursor-default/)
    expect(rows[1]).not.toContain('active:scale-94')
    expect(rows[1]).not.toContain('tabindex="-1"')
    for (const row of [rows[0], rows[2]]) {
      expect(row).not.toContain('bg-tint')
      expect(row).not.toContain(ASKING)
      expect(row).not.toContain('aria-disabled')
      expect(row).toContain('active:scale-94')
    }
  })

  it('offers a way to the chat the question waits in, a 2.75rem target, and none when it is this chat', () => {
    const elsewhere = rowsOf(reminders({ wait: waitOn(reminderRows[1].ref, true) }))[1]
    expect(elsewhere).toMatch(new RegExp(`<button type="button" class="min-h-11 cursor-pointer [^"]*">${GO_TO_CHAT}</button>`))
    const here = rowsOf(reminders({ wait: waitOn(reminderRows[1].ref, false) }))[1]
    expect(here).toContain(ASKING)
    expect(here).not.toContain(GO_TO_CHAT)
  })

  it('is marked the same way wherever it shows: in Calendar and Mail', () => {
    const event = rowsOf(calendar({ wait: waitOn(calendarRows[1].ref, true) }))
    expect(event[1]).toContain('bg-tint')
    expect(event[1]).toContain(ASKING)
    expect(event[0]).not.toContain('bg-tint')
    const mail = rowsOf(
      shell('mail', {
        rows: [
          { ref: { kind: 'mail', id: 'm1' }, pos: 1, sender: 'Ana <ana@example.com>', subject: 'Lunch', when: '9:00 AM', count: 1, unread: false, starred: false, draft: false },
        ],
        wait: waitOn({ kind: 'mail', id: 'm1' }, true),
      }),
    )
    expect(mail[0]).toContain('bg-tint')
    expect(mail[0]).toContain(ASKING)
    expect(mail[0]).toMatch(/aria-disabled="true"[^>]*cursor-default/)
  })

  it('says why a tick was refused, in a plain sentence for each refusal', () => {
    expect(REFUSED_LINE).toEqual({
      waiting: 'Splash is asking about this one. Answer its question first.',
      busy: 'Splash is busy. Try again in a moment.',
      away: "Splash is away making a video. Try again once it's done.",
    })
    // Where a failed tick is said: the island's one line.
    const html = reminders({ failure: REFUSED_LINE.busy })
    expect(html).toMatch(/<p role="status"[^>]*>Splash is busy\. Try again in a moment\.<\/p>/)
  })
})

describe('Calendar in the island', () => {
  it('lists the events of one day: time, title, and where under it when the event says; no number', () => {
    const [stand, drinks] = rowsOf(calendar())
    expect(words(stand ?? '')).toEqual(['9:00–9:30 AM', 'Team stand-up', 'Video call'])
    expect(words(drinks ?? '')).toEqual(['5:30–7:00 PM', 'Happy hour'])
    expect(stand).toContain('<span class="text-meta wrap-break-word text-ink-muted">Video call</span>')
    // The times are one column, as wide as the longest, each on one line.
    expect(stand).toContain('<span class="text-meta whitespace-nowrap text-ink-muted tabular-nums">9:00–9:30 AM</span>')
    // The time leads: there is no column before it.
    expect(stand).toMatch(/^<li class="[^"]*\bcol-span-3 grid-cols-subgrid\b/)
    // The controls keep a column of their own width in every row (ROW_CONTROLS_WIDTH), with
    // the row's end padding.
    expect(calendar()).toContain(
      `<ul class="${ROW_CONTROLS_WIDTH} grid grid-cols-[max-content_minmax(0,1fr)_calc(var(--row-controls)+0.75rem)] `,
    )
  })

  it("says who invited under an invitation, as quiet as where, and nothing for the person's own event", () => {
    const invitation = { ...calendarRows[0], invited_by: 'dana@northwind.example' }
    const [stand, drinks] = rowsOf(calendar({ rows: [invitation, calendarRows[1]] }))
    expect(words(stand ?? '')).toEqual(['9:00–9:30 AM', 'Team stand-up', 'Video call', 'Invited by dana@northwind.example'])
    expect(stand).toContain('<span class="text-meta wrap-break-word text-ink-muted">Invited by dana@northwind.example</span>')
    expect(drinks).not.toContain('Invited by')
    expect(rowsOf(calendar()).some((row) => row.includes('Invited by'))).toBe(false)
    // In a list of several days too.
    const [week] = rowsOf(calendar({ chosen: 'week', rows: [{ ...weekRows[0], invited_by: 'dana@northwind.example' }] }))
    expect(words(week ?? '').at(-1)).toBe('Invited by dana@northwind.example')
  })

  it('puts a time that carries its day under the title, in a list of several days', () => {
    const html = calendar({ chosen: 'week', rows: weekRows })
    expect(html).toContain(`<ul class="${ROW_CONTROLS_WIDTH} ">`)
    const [stand, late] = rowsOf(html)
    expect(words(stand ?? '')).toEqual(['Team stand-up', 'Monday, December 7, 9:00–9:30 AM', 'Video call'])
    expect(words(late ?? '')[0]).toBe('Late show')
    // The title leads: there is no column before it.
    expect(stand).toMatch(/^<li class="[^"]*\bgrid grid-cols-\[minmax\(0,1fr\)_var\(--row-controls\)\]/)
    expect(stand).not.toContain('whitespace-nowrap')
  })

  it('tells a time that carries its day from times alone, on a 12- or 24-hour clock', () => {
    for (const when of ['10:00–11:00 AM', '11:30 AM–12:30 PM', '14:00–15:00', '9:00 am–9:30 am', '2:00 PM', 'Any time']) {
      expect(carriesDay(when), when).toBe(false)
    }
    for (const when of ['Monday, December 7, 2:00–3:30 PM', 'Thursday 10 December, 14:00–15:00', weekRows[1].when]) {
      expect(carriesDay(when), when).toBe(true)
    }
  })

  it('has an Edit and a Delete at the right of each row, named for the event, and none on a row a question waits on', () => {
    const rows = rowsOf(calendar())
    calendarRows.forEach((event, index) => {
      const buttons = [...rows[index].matchAll(/<button [^>]*aria-label="([^"]*)"/g)].map((m) => m[1])
      expect(buttons).toEqual([`Edit &quot;${event.title}&quot;`, `Delete &quot;${event.title}&quot;`])
    })
    const held = rowsOf(calendar({ wait: (ref) => (sameRef(ref, calendarRows[1].ref) ? { onGoTo: noop } : null) }))
    expect(held[0]).toContain('aria-label="Delete &quot;Team stand-up&quot;"')
    expect(held[1]).not.toContain('aria-label="Edit')
    expect(held[1]).not.toContain('aria-label="Delete')
  })

  it('keeps each row’s position as its mark for the assistant, and draws no number, in a day or a week', () => {
    for (const html of [calendar(), calendar({ chosen: 'week', rows: weekRows })]) {
      const rows = rowsOf(html)
      expect(rows.map((row) => /^<li [^>]*data-row="(\d+)"/.exec(row)?.[1])).toEqual(['1', '2'])
      for (const row of rows) expect(words(row).some((word) => /^\d+$/.test(word))).toBe(false)
    }
  })
})

describe('the Clock in the island', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('follows the demo clock, including a step on the same morning', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(2026, 11, 18, 21, 30))
    for (const demo_at of ['2026-12-16T08:48:00', '2026-12-16T09:18:00']) {
      const face = clockFace(Date.parse(demo_at))
      const html = clock({ status: { model: 'ready', model_label: 'Qwen 4', away: null, version: 'test', demo_at } })
      expect(html).toContain(face.date)
      expect(html).toContain(face.time)
    }
  })

  it("shows the page's own time large, then its date, and nothing else: none of its list", () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(2026, 11, 5, 9, 30, 20))
    const face = clockFace(Date.now())
    const html = clock()
    expect(html).toMatch(
      new RegExp(
        `<p class="font-display text-clock whitespace-nowrap tabular-nums">${face.time}${face.period === null ? '' : ` <span[^>]*>${face.period}</span>`}</p>`,
      ),
    )
    expect(html).toContain(`<p class="text-message text-ink-muted">${face.date}</p>`)
    // Its list is there (the shell is given rows), but nothing of it is drawn.
    expect(html).not.toContain('Still to come today')
    expect(html).not.toContain('Lunch with Sarah')
    expect(html).not.toContain('data-row')
    expect(html).not.toContain('island-scroll')
    expect(clock({ rows: [] })).not.toContain('Nothing else today.')
  })

  it('is the one app the island fits with no floor', () => {
    expect(APPS.filter((app) => fitsContent(app.id)).map((app) => app.id)).toEqual(['clock'])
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

describe('the focus after a tick', () => {
  const after = (texts: string[]): ReminderRow[] =>
    texts.map((text, index) => ({
      ref: { kind: 'reminder', id: text },
      pos: index + 1,
      text,
      when: 'Today',
      date: '2026-12-06',
      time: null,
      done: false,
      overdue: false,
      note: null,
    }))

  it('goes to the tick of the row that took its position, else of the last row', () => {
    expect(focusAfterTick(after(['a', 'b', 'c']), 2)).toBe(reminderTickId(2))
    expect(focusAfterTick(after(['a', 'b']), 3)).toBe(reminderTickId(2))
  })

  it('goes to the close button when the list is empty or not there', () => {
    expect(focusAfterTick(after([]), 1)).toBe(APP_CLOSE_ID)
    expect(focusAfterTick(null, 1)).toBe(APP_CLOSE_ID)
  })
})

describe('a ticked row on its way out', () => {
  it("is ticked by the assistant's change once its yes was given, when the question changes whether it is done", () => {
    const dentist: Ref = { kind: 'reminder', id: 'reminder-12' }
    const status = reminder('r1', {
      title: 'Change this reminder?',
      rows: [
        { label: 'Reminder', value: 'Call the dentist', was: null },
        { label: 'Status', value: 'Done', was: 'Not done' },
      ],
      refs: [dentist],
    })
    expect(doneChanging([text('Sure.'), asked(status, 'doing')])).toEqual([dentist])
    expect(doneChanging([asked(status, 'done')])).toEqual([dentist])
    for (const outcome of ['waiting', 'declined', 'failed', 'left'] as const) {
      expect(doneChanging([asked(status, outcome)]), outcome).toEqual([])
    }
    // A question with no "Status" row (a delete) does not tick; nor does an older one.
    expect(doneChanging([asked(reminder('r2', { refs: [dentist] }), 'done')])).toEqual([])
    expect(doneChanging([asked(status, 'done'), asked(reminder('r2'), 'done')])).toEqual([])
    expect(doneChanging([])).toEqual([])
  })

  it('is ticked by every change made at once that marks a reminder done, by its button or its "Status" row', () => {
    const [dentist, bank] = ['reminder-12', 'reminder-7'].map((id): Ref => ({ kind: 'reminder', id }))
    const done = reminder('r1', { action: 'Mark done', refs: [dentist] })
    const status = reminder('r2', { rows: [{ label: 'Status', value: 'Done', was: 'Not done' }], refs: [bank] })
    expect(doneChanging([made(done), text('And the bank.'), made(status)])).toEqual([dentist, bank])
    expect(doneChanging([made(reminder('r3', { action: 'Delete reminder', refs: [dentist] }))])).toEqual([])
    expect(doneChanging([made(done, null, 'uncertain')])).toEqual([])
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
    const html = reminders({ chosen: 'week' })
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
    expect(clock()).not.toContain('data-tab-indicator')
  })
})
