import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { createRef } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { KindIcon } from '../src/components/Icons'
import { Island } from '../src/components/Island'
import { MailApp } from '../src/components/MailApp'
import { Splash } from '../src/components/Splash'
import { WorkingLine } from '../src/components/WorkingLine'
import { createApi, type Api } from '../src/core/api'
import { LiveTurns } from '../src/core/live'
import {
  clickView,
  failureLine,
  islandKey,
  newestView,
  rowsLocked,
  startMail,
} from '../src/core/mail'
import { readEvents } from '../src/core/sse'
import { applyEvent, startTurn } from '../src/core/turn'
import type { DecisionKind, TurnEvent, View, ViewAction, ViewResult } from '../src/core/types'
import { phaseAfter, phaseFor, type IslandPhase } from '../src/theme/island'
import { sse, streamOf } from './helpers'

/** The five latest emails of the prototype's mockups, with any field changed. */
function mailView(changes: Partial<View> = {}): View {
  return {
    app: 'mail',
    version: 3,
    title: 'Latest',
    as_of: '2026-12-05T14:00:00Z',
    filter: { tab: 'all', search: null },
    tabs: [
      { id: 'all', label: 'All' },
      { id: 'unread', label: 'Unread' },
      { id: 'starred', label: 'Starred' },
    ],
    rows: [
      { n: 1, sender: 'Mark Davies', subject: 'Re: Hiking trip Saturday', when: '9:27 AM', unread: true, starred: false },
      { n: 2, sender: 'Sarah Chen', subject: 'Dinner next week?', when: 'Yesterday', unread: true, starred: true },
      { n: 3, sender: 'Amazon', subject: 'Your order has shipped', when: 'Mon', unread: false, starred: false },
      { n: 4, sender: 'Amazon', subject: 'Delivered: your package', when: 'Mon', unread: false, starred: false },
      { n: 5, sender: 'Acme Accounting', subject: 'Invoice #4471 for November', when: 'Nov 28', unread: true, starred: false },
    ],
    open: null,
    asking: null,
    ...changes,
  }
}

const noop = () => {}

function mail(view: View, options: { locked?: boolean; failure?: string | null } = {}) {
  return renderToStaticMarkup(
    <MailApp
      view={view}
      locked={options.locked ?? false}
      failure={options.failure ?? null}
      onOpen={noop}
      onBack={noop}
      onTab={noop}
      onSearch={noop}
      onClose={noop}
    />,
  )
}

/** The markup of each row's button, in order. */
const rowsOf = (html: string) => html.match(/<button[^>]*id="mail-row-\d+"[\s\S]*?<\/button>/g) ?? []

describe('a question about an email', () => {
  it('has the envelope icon, as a draft does', () => {
    const icon = (kind: DecisionKind) => renderToStaticMarkup(<KindIcon kind={kind} />)
    expect(icon('email')).toBe(icon('draft'))
    expect(icon('email')).not.toBe(icon('other'))
  })
})

describe('the view event', () => {
  it('passes the stream reader', async () => {
    const view = mailView()
    const events: TurnEvent[] = []
    for await (const event of readEvents(streamOf([sse(4, 'view', { view })]))) events.push(event)
    expect(events).toEqual([{ id: 4, event: 'view', data: { view } }])
  })

  it('holds the newest view on the live turn, and a replay does not take it back', () => {
    const first = mailView({ version: 1 })
    const second = mailView({ version: 2 })
    let turn = applyEvent(startTurn('Show my emails'), { id: 2, event: 'view', data: { view: first } })
    expect(turn.view).toBe(first)
    turn = applyEvent(turn, { id: 3, event: 'view', data: { view: second } })
    expect(turn.view).toBe(second)
    turn = applyEvent(turn, { id: 2, event: 'view', data: { view: first } })
    expect(turn.view).toBe(second)
  })

  it('reaches the live entry of the chat it was sent in', async () => {
    const view = mailView()
    let release: () => void = noop
    const held = new Promise<void>((resolve) => {
      release = resolve
    })
    const api = {
      send: async () =>
        new Response(
          new ReadableStream<Uint8Array>({
            async start(controller) {
              const encoder = new TextEncoder()
              controller.enqueue(encoder.encode(sse(1, 'turn', { thread_id: 't', client_id: 'c' })))
              controller.enqueue(encoder.encode(sse(2, 'view', { view })))
              await held
              controller.enqueue(encoder.encode(sse(3, 'done', { stopped: null })))
              controller.close()
            },
          }),
        ),
    } as unknown as Api
    const live = new LiveTurns(api, { turnStarted: noop, turnEnded: async () => {}, unreachable: noop })
    const seen = new Promise<View | undefined>((resolve) => {
      live.subscribe(() => {
        const shown = live.get('t')?.turn.view
        if (shown) resolve(shown)
      })
    })
    await live.send('t', 'Show my emails', 0)
    expect(await seen).toEqual(view)
    release()
  })
})

describe('the newest view', () => {
  const read = mailView({ version: 4 })

  it('is the chat as read when the live turn sent none, and none when neither has one', () => {
    expect(newestView(read, undefined)).toBe(read)
    expect(newestView(null, undefined)).toBeNull()
    expect(newestView(undefined, undefined)).toBeNull()
  })

  it('is the higher version of the two; on a tie the live turn', () => {
    const older = mailView({ version: 3 })
    const newer = mailView({ version: 5 })
    const same = mailView({ version: 4, asking: 5 })
    expect(newestView(read, older)).toBe(read)
    expect(newestView(read, newer)).toBe(newer)
    expect(newestView(read, same)).toBe(same)
    expect(newestView(null, older)).toBe(older)
  })
})

describe('a click in the Mail island', () => {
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

  it('sends the row and the version it was made on, and draws the view that answers', async () => {
    const answer = mailView({ version: 4, open: { n: 2, subject: 'Dinner next week?', messages: [] } })
    const { api, calls } = fakeApi({ kind: 'view', view: answer })
    expect(await clickView(api, 't', mailView(), { action: 'open', row: 2 }, false)).toEqual({
      kind: 'view',
      view: answer,
    })
    expect(calls).toEqual([['t', { action: 'open', row: 2 }, 3]])
  })

  it('sends a tab and a search with the version they were made on', async () => {
    const answer = mailView({ version: 4, filter: { tab: 'unread', search: null } })
    const { api, calls } = fakeApi({ kind: 'view', view: answer })
    expect(await clickView(api, 't', mailView(), { action: 'tab', tab: 'unread' }, false)).toEqual({
      kind: 'view',
      view: answer,
    })
    await clickView(api, 't', mailView(), { action: 'search', query: 'amazon' }, false)
    expect(calls).toEqual([
      ['t', { action: 'tab', tab: 'unread' }, 3],
      ['t', { action: 'search', query: 'amazon' }, 3],
    ])
  })

  it('reads the chat again on a stale view, does nothing when busy, and fails otherwise', async () => {
    const view = mailView()
    const open: ViewAction = { action: 'open', row: 1 }
    expect(await clickView(fakeApi({ kind: 'stale' }).api, 't', view, open, false)).toEqual({ kind: 'reread' })
    expect(await clickView(fakeApi({ kind: 'busy' }).api, 't', view, open, false)).toEqual({ kind: 'none' })
    expect(await clickView(fakeApi({ kind: 'failed' }).api, 't', view, open, false)).toEqual({ kind: 'error' })
  })

  it('opens no row and switches no tab while a question waits or a turn runs', async () => {
    for (const [view, running] of [
      [mailView({ asking: 5 }), false],
      [mailView(), true],
    ] as const) {
      const { api, calls } = fakeApi({ kind: 'view', view })
      expect(rowsLocked(view, running)).toBe(true)
      expect(await clickView(api, 't', view, { action: 'open', row: 1 }, running)).toEqual({ kind: 'none' })
      expect(await clickView(api, 't', view, { action: 'tab', tab: 'unread' }, running)).toEqual({ kind: 'none' })
      expect(calls).toEqual([])
    }
    expect(rowsLocked(mailView(), false)).toBe(false)
  })

  it('still sends back and a search: the backend answers busy if it must', async () => {
    const { api, calls } = fakeApi({ kind: 'busy' })
    const open = mailView({ open: { n: 1, subject: 'Re: Hiking trip Saturday', messages: [] } })
    expect(await clickView(api, 't', open, { action: 'back' }, true)).toEqual({ kind: 'none' })
    expect(await clickView(api, 't', mailView(), { action: 'search', query: 'mark' }, true)).toEqual({
      kind: 'none',
    })
    expect(calls).toEqual([
      ['t', { action: 'back' }, 3],
      ['t', { action: 'search', query: 'mark' }, 3],
    ])
  })

  it('starts Mail in a chat with no view: start, with no version', async () => {
    const view = mailView({ version: 1 })
    const { api, calls } = fakeApi({ kind: 'view', view })
    expect(await startMail(api, 't')).toEqual({ kind: 'view', view })
    expect(calls).toEqual([['t', { action: 'start' }, null]])
    expect(await startMail(fakeApi({ kind: 'stale' }).api, 't')).toEqual({ kind: 'reread' })
    expect(await startMail(fakeApi({ kind: 'busy' }).api, 't')).toEqual({ kind: 'none' })
    expect(await startMail(fakeApi({ kind: 'failed' }).api, 't')).toEqual({ kind: 'error' })
  })

  it('says which failed: an email that did not open, or Mail for a list', () => {
    expect(failureLine('open')).toBe("Couldn't open that email.")
    for (const action of ['tab', 'search', 'start', 'back'] as const) {
      expect(failureLine(action)).toBe('Could not reach Mail.')
    }
  })
})

describe('the click route', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  function answering(status: number, body: unknown) {
    const fetch = vi.fn(async () => new Response(JSON.stringify(body), { status }))
    vi.stubGlobal('fetch', fetch)
    return fetch
  }

  const posted = (body: unknown) => ({
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  })

  it('posts the click with its version and reads the view', async () => {
    const view = mailView({ version: 4 })
    const fetch = answering(200, { view })
    expect(await createApi('').view('a b', { action: 'open', row: 2 }, 3)).toEqual({ kind: 'view', view })
    expect(fetch).toHaveBeenCalledWith(
      '/v0/threads/a%20b/view',
      posted({ action: 'open', row: 2, version: 3 }),
    )
  })

  it('posts a tab and a search with their version, and start with none', async () => {
    const view = mailView({ version: 4 })
    const fetch = answering(200, { view })
    const api = createApi('')
    await api.view('t', { action: 'tab', tab: 'starred' }, 3)
    await api.view('t', { action: 'search', query: 'invoice' }, 3)
    await api.view('t', { action: 'start' }, null)
    expect(fetch.mock.calls.map((call: unknown[]) => call.at(1))).toEqual([
      posted({ action: 'tab', tab: 'starred', version: 3 }),
      posted({ action: 'search', query: 'invoice', version: 3 }),
      posted({ action: 'start' }),
    ])
  })

  it('names the two refusals, and takes any other answer as a failure', async () => {
    const api = createApi('')
    answering(409, { error: 'stale' })
    expect(await api.view('t', { action: 'back' }, 3)).toEqual({ kind: 'stale' })
    answering(409, { error: 'busy' })
    expect(await api.view('t', { action: 'back' }, 3)).toEqual({ kind: 'busy' })
    for (const [status, body] of [
      [404, { error: 'not_found' }],
      [422, { error: 'row' }],
      [422, { error: 'tab' }],
      [502, { error: 'not_opened' }],
      [500, null],
      [409, { error: 'other' }],
      [200, {}],
    ] as const) {
      answering(status, body)
      expect(await api.view('t', { action: 'open', row: 9 }, 3), String(status)).toEqual({ kind: 'failed' })
    }
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('offline'))))
    expect(await api.view('t', { action: 'back' }, 3)).toEqual({ kind: 'failed' })
  })
})

describe('a closed island coming back', () => {
  it('is asked for by a new list, or another email open, and not by the same view', () => {
    const view = mailView()
    expect(islandKey(null)).toBe('')
    expect(islandKey(mailView())).toBe(islandKey(view))
    expect(islandKey(mailView({ asking: 2 }))).toBe(islandKey(view))
    const opened = mailView({ open: { n: 2, subject: 'Dinner next week?', messages: [] } })
    for (const other of [mailView({ version: 4 }), opened]) {
      expect(islandKey(other)).not.toBe(islandKey(view))
    }
    const another = mailView({ open: { n: 3, subject: 'Your order has shipped', messages: [] } })
    expect(islandKey(another)).not.toBe(islandKey(opened))
  })
})

describe('the island', () => {
  it('opens: Splash travels, then the island grows; closes: it folds, then Splash comes home', () => {
    expect(phaseFor('closed', true)).toBe('travel')
    expect(phaseAfter('travel')).toBe('open')
    expect(phaseFor('open', false)).toBe('closing')
    expect(phaseAfter('closing')).toBe('closed')
    for (const still of ['closed', 'open'] as const) expect(phaseAfter(still)).toBe(still)
  })

  it('turns back from where it is on a change of mind', () => {
    expect(phaseFor('closing', true)).toBe('open')
    expect(phaseFor('travel', false)).toBe('closed')
  })

  function island(phase: IslandPhase, open: boolean, burst = 0) {
    return renderToStaticMarkup(
      <Island ref={createRef()} phase={phase} open={open} burst={burst} label="Mail">
        <p>inside</p>
      </Island>,
    )
  }

  it('is a region named after its app, off while closed, with droplets only once it opened', () => {
    const closed = island('closed', false)
    expect(closed).toMatch(/^<div class="island-wrap" data-phase="closed" inert="">/)
    expect(closed).toContain('<section aria-label="Mail" class="island @container"><p>inside</p></section>')
    expect(closed).not.toContain('island-drops')
    expect(island('travel', true)).not.toContain('inert')
    expect(island('open', true, 1)).toContain('class="island-drops"')
  })
})

describe('Splash', () => {
  function splash(phase: IslandPhase, options: { working?: boolean; onOpen?: () => void } = {}) {
    return renderToStaticMarkup(
      <Splash
        ref={createRef()}
        phase={phase}
        working={options.working ?? false}
        onOpen={options.onOpen}
        island={createRef()}
        fieldId="message"
      />,
    )
  }

  it('is decorative, except as the button that opens a closed island again', () => {
    const still = splash('closed')
    expect(still).toContain('aria-hidden="true"')
    expect(still).toContain('disabled=""')
    const reopens = splash('closed', { onOpen: noop })
    expect(reopens).toMatch(/^<button id="splash" type="button" aria-label="Open Mail" data-state="rest"/)
    expect(reopens).not.toContain('aria-hidden')
    expect(reopens).not.toContain('disabled')
  })

  it('rests, hops while a turn runs, and is away (hidden once open) while it is the island', () => {
    expect(splash('closed')).toContain('data-state="rest"')
    expect(splash('closed', { working: true })).toContain('data-state="working"')
    expect(splash('travel', { working: true })).toContain('data-state="away"')
    expect(splash('travel')).not.toContain('data-hidden')
    for (const phase of ['open', 'closing'] as const) expect(splash(phase)).toContain('data-hidden=""')
  })

  it('shows the work at home in place of the working dot', () => {
    expect(renderToStaticMarkup(<WorkingLine sentence="Checking your mail…" />)).toContain('working-dot')
    const css = readFileSync(join(import.meta.dirname, '..', 'src', 'index.css'), 'utf8')
    expect(css).toMatch(/\.splash-home \.working-dot \{\s*display: none;/)
  })

  it('only fades where motion is reduced, in the layer that stills every transition', () => {
    const css = readFileSync(join(import.meta.dirname, '..', 'src', 'index.css'), 'utf8')
    const base = css.slice(css.indexOf('@layer base {'), css.indexOf('@layer components {'))
    expect(base).toMatch(
      /transition: none !important;\s*\}[\s\S]*?\.splash \{\s*transition: opacity 150ms linear !important;/,
    )
  })
})

describe('Mail in the island', () => {
  /** The markup of each tab's button, in order. */
  const tabsOf = (html: string) => html.match(/<button[^>]*aria-pressed[^>]*>[^<]*<\/button>/g) ?? []

  it('has its head: the name Mail, what the list is and how many, and a close button', () => {
    const html = mail(mailView())
    expect(html).toMatch(/<h2[^>]*>.*Mail<\/h2>/)
    expect(html).toMatch(/Latest · 5 emails · as of \d{1,2}:\d{2}/)
    expect(html).toMatch(/<button type="button" id="close-mail" aria-label="Close Mail"/)
  })

  it("has a search box that shows the list's own search words", () => {
    const html = mail(mailView())
    expect(html).toMatch(/<form role="search"/)
    expect(html).toMatch(/<input type="search" aria-label="Search mail" placeholder="Search mail"[^>]*value=""/)
    const searched = mail(mailView({ title: 'With "amazon"', filter: { tab: null, search: 'amazon' } }))
    expect(searched).toMatch(/aria-label="Search mail"[^>]*value="amazon"/)
  })

  it("draws the tabs it is sent, the list's own selected, none when the list is no tab", () => {
    const tabs = tabsOf(mail(mailView({ filter: { tab: 'unread', search: null } })))
    expect(tabs.map((tab) => tab.replace(/<[^>]+>/g, ''))).toEqual(['All', 'Unread', 'Starred'])
    expect(tabs.map((tab) => tab.includes('aria-pressed="true"'))).toEqual([false, true, false])
    const none = tabsOf(mail(mailView({ filter: { tab: null, search: 'amazon' } })))
    expect(none.some((tab) => tab.includes('aria-pressed="true"'))).toBe(false)
    const other = tabsOf(mail(mailView({ tabs: [{ id: 'sent', label: 'Sent' }] })))
    expect(other).toHaveLength(1)
    expect(other[0]).toContain('>Sent<')
  })

  it('keeps the tabs on one line that scrolls sideways where the island is narrow', () => {
    expect(mail(mailView())).toMatch(
      /class="island-tabs [^"]*@max-\[32rem\]:flex-nowrap [^"]*@max-\[32rem\]:overflow-x-auto/,
    )
  })

  it('lists the emails: number, star, sender, subject and date in each row', () => {
    const rows = rowsOf(mail(mailView()))
    expect(rows).toHaveLength(5)
    expect(rows.every((row) => row.startsWith('<button type="button"'))).toBe(true)
    const text = (rows[0] ?? '').replace(/<[^>]+>/g, '|').split('|').filter(Boolean)
    expect(text).toEqual(['1', 'Mark Davies', 'Re: Hiking trip Saturday', '9:27 AM', 'Unread.'])
    expect(rows[0]).toContain('<svg')
  })

  it('marks a starred row with a star read out, and the others with an outline', () => {
    const rows = rowsOf(mail(mailView()))
    expect(rows[1]).toContain('aria-label="Starred"')
    expect(rows.filter((row) => row.includes('aria-label="Starred"'))).toHaveLength(1)
    expect(rows[0]).toMatch(/<svg aria-hidden="true"[^>]*fill="none"/)
  })

  /** The classes of the span in `row` whose text is `text`. */
  const cell = (row: string | undefined, text: string) =>
    row?.match(new RegExp(`<span class="([^"]*)">${text}</span>`))?.[1] ?? ''

  it('draws an unread row at weight 600, a read one at 400', () => {
    const rows = rowsOf(mail(mailView()))
    expect(cell(rows[0], 'Mark Davies')).toContain('font-semibold')
    expect(cell(rows[0], 'Re: Hiking trip Saturday')).toContain('font-semibold')
    expect(cell(rows[2], 'Amazon')).toContain('font-normal')
    expect(rows[2]).not.toContain('font-semibold')
    expect(rows[2]).not.toContain('Unread.')
  })

  it('puts each row on two lines where the island is narrow: sender and date, then subject', () => {
    const row = rowsOf(mail(mailView()))[0]
    expect(cell(row, 'Mark Davies')).toContain('@max-[32rem]:col-start-2')
    expect(cell(row, '9:27 AM')).toContain('@max-[32rem]:col-start-3')
    expect(cell(row, 'Re: Hiking trip Saturday')).toContain('@max-[32rem]:row-start-2')
  })

  it('takes clicks on its rows and tabs while nothing waits', () => {
    const html = mail(mailView())
    expect([...rowsOf(html), ...tabsOf(html)].some((button) => button.includes('aria-disabled'))).toBe(false)
    expect(rowsOf(html).every((row) => row.includes('cursor-pointer'))).toBe(true)
  })

  it('marks the row a question is about, and lets no row or tab be clicked', () => {
    const html = mail(mailView({ asking: 5 }), { locked: true })
    const rows = rowsOf(html)
    expect(rows[4]).toContain('bg-tint')
    expect(rows[4]).toContain('Splash is asking about this one')
    expect(rows.filter((row) => row.includes('Splash is asking'))).toHaveLength(1)
    expect(rows.every((row) => row.includes('aria-disabled="true"') && row.includes('cursor-default'))).toBe(true)
    expect(tabsOf(html).every((tab) => tab.includes('aria-disabled="true"'))).toBe(true)
  })

  it('lets no row be clicked while a turn runs', () => {
    const rows = rowsOf(mail(mailView(), { locked: true }))
    expect(rows.every((row) => row.includes('aria-disabled="true"'))).toBe(true)
    expect(rows.some((row) => / bg-tint /.test(row))).toBe(false)
  })

  it('says when the list is empty', () => {
    const html = mail(mailView({ rows: [] }))
    expect(html).toContain('No emails here.')
    expect(html).toContain('Latest · 0 emails')
    expect(rowsOf(html)).toEqual([])
  })

  it('says in one line when Mail could not be reached, and keeps the list as it was', () => {
    const html = mail(mailView(), { failure: 'Could not reach Mail.' })
    expect(html).toContain('<p role="status"')
    expect(html).toContain('Could not reach Mail.')
    expect(rowsOf(html)).toHaveLength(5)
    expect(mail(mailView())).not.toContain('role="status"')
  })

  it('shows an open email: back to the list, where it is, its subject and each message', () => {
    const html = mail(
      mailView({
        open: {
          n: 2,
          subject: 'Dinner next week?',
          messages: [
            { who: 'Sarah Chen', when: 'Yesterday, 6:02 PM', text: 'Are you free Thursday?\n\nSarah' },
          ],
        },
      }),
    )
    expect(html).toMatch(/<button type="button" id="mail-back"[^>]*>.*Back to .*Latest<\/span><\/button>/)
    expect(html).toContain('2 of 5')
    expect(html).toContain('Dinner next week?</h3>')
    expect(html).toContain('Sarah Chen · Yesterday, 6:02 PM')
    expect(html).toMatch(/whitespace-pre-wrap[^>]*>Are you free Thursday\?\n\nSarah<\/p>/)
    expect(rowsOf(html)).toEqual([])
    expect(html).not.toContain('Search mail')
    expect(tabsOf(html)).toEqual([])
    expect(html).not.toMatch(/>(Reply|Archive)</)
  })

  it("keeps someone else's text inert: no markup, link or image comes alive", () => {
    const html = mail(
      mailView({
        open: {
          n: 1,
          subject: '<img src=x onerror=alert(1)>',
          messages: [
            {
              who: 'Mark <b>Davies</b>',
              when: 'Today',
              text: '<script>alert(1)</script> <a href="https://x.example">go</a> https://maps.example.com/t ![m](http://x.example/a.png)',
            },
          ],
        },
      }),
    )
    expect(html).not.toMatch(/<(script|a|img|b)[\s>]/)
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
    expect(html).toContain('&lt;img src=x onerror=alert(1)&gt;')
    expect(html).toContain('https://maps.example.com/t')
  })

  it('draws its rows with the focus ring inside, where the scrolling list cannot cut it', () => {
    expect(rowsOf(mail(mailView())).every((row) => row.includes('focus-visible:-outline-offset-2'))).toBe(true)
  })
})

