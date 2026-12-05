import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { KindIcon } from '../src/components/Icons'
import { MailPanel } from '../src/components/MailPanel'
import { createApi, type Api } from '../src/core/api'
import { LiveTurns } from '../src/core/live'
import { clickView, newestView, rowsLocked } from '../src/core/mail'
import { readEvents } from '../src/core/sse'
import { applyEvent, startTurn } from '../src/core/turn'
import type { DecisionKind, TurnEvent, View, ViewAction, ViewResult } from '../src/core/types'
import { sse, streamOf } from './helpers'

/** The five latest emails of the prototype's mockups, with any field changed. */
function mailView(changes: Partial<View> = {}): View {
  return {
    app: 'mail',
    version: 3,
    title: 'Latest',
    as_of: '2026-12-05T14:00:00Z',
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

function panel(view: View, options: { locked?: boolean; failed?: boolean } = {}) {
  return renderToStaticMarkup(
    <MailPanel
      view={view}
      locked={options.locked ?? false}
      failed={options.failed ?? false}
      onOpen={noop}
      onBack={noop}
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

describe('a click in the Mail panel', () => {
  function fakeApi(result: ViewResult) {
    const calls: [string, ViewAction, number][] = []
    const api = {
      view: async (id: string, click: ViewAction, version: number) => {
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

  it('reads the chat again on a stale view, does nothing when busy, and fails otherwise', async () => {
    const view = mailView()
    const open: ViewAction = { action: 'open', row: 1 }
    expect(await clickView(fakeApi({ kind: 'stale' }).api, 't', view, open, false)).toEqual({ kind: 'reread' })
    expect(await clickView(fakeApi({ kind: 'busy' }).api, 't', view, open, false)).toEqual({ kind: 'none' })
    expect(await clickView(fakeApi({ kind: 'failed' }).api, 't', view, open, false)).toEqual({ kind: 'error' })
  })

  it('opens no row while a question waits or a turn runs', async () => {
    for (const [view, running] of [
      [mailView({ asking: 5 }), false],
      [mailView(), true],
    ] as const) {
      const { api, calls } = fakeApi({ kind: 'view', view })
      expect(rowsLocked(view, running)).toBe(true)
      expect(await clickView(api, 't', view, { action: 'open', row: 1 }, running)).toEqual({ kind: 'none' })
      expect(calls).toEqual([])
    }
    expect(rowsLocked(mailView(), false)).toBe(false)
  })

  it('still sends back: the backend answers busy if it must', async () => {
    const { api, calls } = fakeApi({ kind: 'busy' })
    const open = mailView({ open: { n: 1, subject: 'Re: Hiking trip Saturday', messages: [] } })
    expect(await clickView(api, 't', open, { action: 'back' }, true)).toEqual({ kind: 'none' })
    expect(calls).toEqual([['t', { action: 'back' }, 3]])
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

  it('posts the click with its version and reads the view', async () => {
    const view = mailView({ version: 4 })
    const fetch = answering(200, { view })
    expect(await createApi('').view('a b', { action: 'open', row: 2 }, 3)).toEqual({ kind: 'view', view })
    expect(fetch).toHaveBeenCalledWith('/v0/threads/a%20b/view', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ action: 'open', row: 2, version: 3 }),
    })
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

describe('the Mail panel', () => {
  it('is a region named Mail', () => {
    expect(panel(mailView())).toMatch(/^<section aria-label="Mail"/)
  })

  it('lists the emails: head, what the list is, numbered rows, and the foot', () => {
    const html = panel(mailView())
    expect(html).toContain('>Mail</h2>')
    expect(html).toMatch(/Latest · 5 emails · as of \d{1,2}:\d{2}/)
    const rows = rowsOf(html)
    expect(rows).toHaveLength(5)
    expect(rows[0]).toContain('>1</span>')
    expect(rows[0]).toContain('Mark Davies')
    expect(rows[0]).toContain('9:27 AM')
    expect(rows.every((row) => row.startsWith('<button type="button"'))).toBe(true)
    expect(html).toContain('Say &quot;open 2&quot;, say a name, or tap a row. Bold means unread.')
  })

  it('draws an unread row at weight 600, a read one with its subject muted, and a star', () => {
    const rows = rowsOf(panel(mailView()))
    expect(rows[0]).toContain('<span class="block font-semibold">Mark Davies</span>')
    expect(rows[0]).toContain('<span class="block font-semibold">Re: Hiking trip Saturday</span>')
    expect(rows[0]).toContain('Unread.')
    expect(rows[2]).toContain('<span class="block ">Amazon</span>')
    expect(rows[2]).toContain('<span class="block text-ink-muted">Your order has shipped</span>')
    expect(rows[2]).not.toContain('Unread.')
    expect(rows[1]).toContain('aria-label="Starred"')
    expect(rows.filter((row) => row.includes('aria-label="Starred"'))).toHaveLength(1)
  })

  it('takes clicks on its rows while nothing waits', () => {
    const rows = rowsOf(panel(mailView()))
    expect(rows.some((row) => row.includes('aria-disabled'))).toBe(false)
    expect(rows.every((row) => row.includes('cursor-pointer'))).toBe(true)
  })

  it('marks the row a question is about, and lets no row be clicked', () => {
    const rows = rowsOf(panel(mailView({ asking: 5 }), { locked: true }))
    expect(rows[4]).toContain('bg-tint')
    expect(rows[4]).toContain('Splash is asking about this one')
    expect(rows.filter((row) => row.includes('Splash is asking'))).toHaveLength(1)
    expect(rows.every((row) => row.includes('aria-disabled="true"') && row.includes('cursor-default'))).toBe(true)
  })

  it('lets no row be clicked while a turn runs', () => {
    const rows = rowsOf(panel(mailView(), { locked: true }))
    expect(rows.every((row) => row.includes('aria-disabled="true"'))).toBe(true)
    expect(rows.some((row) => row.includes('bg-tint') && !row.includes('hover:bg-tint'))).toBe(false)
  })

  it('says when no email matches', () => {
    const html = panel(mailView({ rows: [] }))
    expect(html).toContain('No emails match.')
    expect(html).toContain('Latest · 0 emails')
    expect(rowsOf(html)).toEqual([])
  })

  it('shows an open email: back to the list, where it is, its subject and each message', () => {
    const html = panel(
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
    expect(html).toContain('Dinner next week?</h2>')
    expect(html).toContain('Sarah Chen · Yesterday, 6:02 PM')
    expect(html).toMatch(/whitespace-pre-wrap[^>]*>Are you free Thursday\?\n\nSarah<\/p>/)
    expect(html).toContain('Say &quot;reply&quot;, &quot;archive this&quot; or &quot;back&quot;.')
    expect(rowsOf(html)).toEqual([])
  })

  it("keeps someone else's text inert: no markup, link or image comes alive", () => {
    const html = panel(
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
    expect(rowsOf(panel(mailView())).every((row) => row.includes('focus-visible:-outline-offset-2'))).toBe(true)
  })

  it('says in one line when a click failed', () => {
    expect(panel(mailView(), { failed: true })).toContain("Couldn&#x27;t open that email.")
    expect(panel(mailView())).not.toContain('open that email')
  })
})
