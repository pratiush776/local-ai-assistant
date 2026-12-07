import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { createRef } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AppShell } from '../src/components/AppShell'
import { KindIcon } from '../src/components/Icons'
import { Island } from '../src/components/Island'
import { Splash } from '../src/components/Splash'
import { WorkingLine } from '../src/components/WorkingLine'
import { createApi, type Api } from '../src/core/api'
import {
  clickView,
  closeLeftApp,
  failureLine,
  newestView,
  rowsLocked,
  startApp,
} from '../src/core/apps'
import { LiveTurns } from '../src/core/live'
import { fromKeptPage, KEPT_REREAD_MS, senderName } from '../src/core/mail'
import { readEvents } from '../src/core/sse'
import { applyEvent, startTurn } from '../src/core/turn'
import type { DecisionKind, MailView, TurnEvent, View, ViewAction, ViewResult } from '../src/core/types'
import { PILL_HOLD_MS, arrivedIsland, islandAfter, type IslandPhase, type IslandState } from '../src/theme/island'
import { sse, streamOf } from './helpers'

/** The five latest emails of the prototype's mockups, with any field changed. */
function mailView(changes: Partial<MailView> = {}): MailView {
  return {
    app: 'mail',
    version: 3,
    title: 'Latest',
    as_of: '2026-12-05T14:00:00Z',
    fetched_at: '2026-12-05T14:00:00Z',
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
    more: false,
    window: { first: 1, last: 5 },
    ...changes,
  }
}

const noop = () => {}

function mail(view: View, options: { locked?: boolean; failure?: string | null } = {}) {
  return renderToStaticMarkup(
    <AppShell
      view={view}
      locked={options.locked ?? false}
      failure={options.failure ?? null}
      feed={{
        batch: null,
        ready: true,
        loaded: null,
        onMore: noop,
        onWindow: noop,
        asking: null,
        onNewer: null,
        refreshed: null,
      }}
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

/** The markup of each row's button, in order. */
const rowsOf = (html: string) => html.match(/<button[^>]*id="mail-row-\d+"[\s\S]*?<\/button>/g) ?? []

const css = readFileSync(join(import.meta.dirname, '..', 'src', 'index.css'), 'utf8')
/** The declarations of the first rule in index.css whose whole selector is `selector`. */
const rule = (selector: string) => {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const start = css.search(new RegExp(`(?:\\}|\\*/)\\n  ${escaped} \\{`))
  return start < 0 ? '' : css.slice(start + 1, css.indexOf('}', start + 1))
}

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

  it('passes the stream reader with no view: the assistant closed Mail', async () => {
    const events: TurnEvent[] = []
    for await (const event of readEvents(streamOf([sse(5, 'view', { view: null })]))) events.push(event)
    expect(events).toEqual([{ id: 5, event: 'view', data: { view: null } }])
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

  it('holds no view on the live turn once the assistant closed Mail, until it sends another', () => {
    let turn = applyEvent(startTurn('Show my emails'), { id: 2, event: 'view', data: { view: mailView() } })
    turn = applyEvent(turn, { id: 3, event: 'view', data: { view: null } })
    expect(turn.view).toBeNull()
    const again = mailView({ version: 7 })
    turn = applyEvent(turn, { id: 4, event: 'view', data: { view: again } })
    expect(turn.view).toBe(again)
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

  it('is none once the live turn closed Mail, though the chat as read still has a view', () => {
    expect(newestView(read, null)).toBeNull()
    expect(newestView(null, null)).toBeNull()
    expect(newestView(undefined, null)).toBeNull()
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

  it('closes Mail with the version it was made on, even while a question waits or a turn runs', async () => {
    const { api, calls } = fakeApi({ kind: 'view', view: null })
    expect(await clickView(api, 't', mailView(), { action: 'close' }, false)).toEqual({ kind: 'view', view: null })
    expect(await clickView(api, 't', mailView({ asking: 5 }), { action: 'close' }, true)).toEqual({
      kind: 'view',
      view: null,
    })
    expect(calls).toEqual([
      ['t', { action: 'close' }, 3],
      ['t', { action: 'close' }, 3],
    ])
    expect(await clickView(fakeApi({ kind: 'busy' }).api, 't', mailView(), { action: 'close' }, true)).toEqual({
      kind: 'none',
    })
  })

  it('starts Mail in a chat with no view: start, naming Mail, with no version', async () => {
    const view = mailView({ version: 1 })
    const { api, calls } = fakeApi({ kind: 'view', view })
    expect(await startApp(api, 't', 'mail')).toEqual({ kind: 'view', view })
    expect(calls).toEqual([['t', { action: 'start', app: 'mail' }, null]])
    expect(await startApp(fakeApi({ kind: 'stale' }).api, 't', 'mail')).toEqual({ kind: 'reread' })
    expect(await startApp(fakeApi({ kind: 'busy' }).api, 't', 'mail')).toEqual({ kind: 'none' })
    expect(await startApp(fakeApi({ kind: 'failed' }).api, 't', 'mail')).toEqual({ kind: 'error' })
  })

  it('says which failed: an email that did not open, or Mail for a list', () => {
    expect(failureLine('open', 'Mail')).toBe("Couldn't open that email.")
    for (const action of ['tab', 'search', 'start', 'back', 'close'] as const) {
      expect(failureLine(action, 'Mail')).toBe('Could not reach Mail.')
    }
  })
})

describe('leaving a chat', () => {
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

  it('closes Mail there with the version the page shows', async () => {
    const { api, calls } = fakeApi({ kind: 'view', view: null })
    expect(await closeLeftApp(api, 'left', mailView({ version: 6 }))).toEqual({ kind: 'view', view: null })
    expect(calls).toEqual([['left', { action: 'close' }, 6]])
  })

  it('sends nothing for a chat with no view', async () => {
    const { api, calls } = fakeApi({ kind: 'view', view: null })
    expect(await closeLeftApp(api, 'left', null)).toBeNull()
    expect(calls).toEqual([])
  })

  it('leaves the view as it is when the close is refused or fails', async () => {
    const view = mailView()
    expect(await closeLeftApp(fakeApi({ kind: 'busy' }).api, 'left', view)).toEqual({ kind: 'none' })
    expect(await closeLeftApp(fakeApi({ kind: 'stale' }).api, 'left', view)).toEqual({ kind: 'reread' })
    expect(await closeLeftApp(fakeApi({ kind: 'failed' }).api, 'left', view)).toEqual({ kind: 'error' })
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

  it('posts a tab and a search with their version, and start with the app and no version', async () => {
    const view = mailView({ version: 4 })
    const fetch = answering(200, { view })
    const api = createApi('')
    await api.view('t', { action: 'tab', tab: 'starred' }, 3)
    await api.view('t', { action: 'search', query: 'invoice' }, 3)
    await api.view('t', { action: 'start', app: 'mail' }, null)
    expect(fetch.mock.calls.map((call: unknown[]) => call.at(1))).toEqual([
      posted({ action: 'tab', tab: 'starred', version: 3 }),
      posted({ action: 'search', query: 'invoice', version: 3 }),
      posted({ action: 'start', app: 'mail' }),
    ])
  })

  it('posts more, and the rows on the screen, with the version they were seen on', async () => {
    const view = mailView({ version: 4 })
    const fetch = answering(200, { view })
    const api = createApi('')
    expect(await api.view('t', { action: 'more' }, 3)).toEqual({ kind: 'view', view })
    expect(await api.view('t', { action: 'window', first: 26, last: 34 }, 4)).toEqual({ kind: 'view', view })
    expect(fetch.mock.calls.map((call: unknown[]) => call.at(1))).toEqual([
      posted({ action: 'more', version: 3 }),
      posted({ action: 'window', first: 26, last: 34, version: 4 }),
    ])
  })

  it('posts close with its version, and reads that there is no view', async () => {
    const fetch = answering(200, { view: null })
    expect(await createApi('').view('t', { action: 'close' }, 3)).toEqual({ kind: 'view', view: null })
    expect(fetch).toHaveBeenCalledWith('/v0/threads/t/view', posted({ action: 'close', version: 3 }))
  })

  it('takes no view as a failure for any click but close', async () => {
    const api = createApi('')
    for (const click of [{ action: 'open', row: 2 }, { action: 'back' }, { action: 'start', app: 'mail' }] as const) {
      answering(200, { view: null })
      expect(await api.view('t', click, click.action === 'start' ? null : 3)).toEqual({ kind: 'failed' })
    }
    answering(200, {})
    expect(await api.view('t', { action: 'close' }, 3)).toEqual({ kind: 'failed' })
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

describe('the island', () => {
  const reminders = { ...mailView(), app: 'reminders', version: 4 } as unknown as View
  const state = (phase: IslandPhase, shown: View | null, more: Partial<IslandState> = {}): IslandState => ({
    phase,
    shown,
    folded: false,
    unfolding: false,
    ...more,
  })

  it('opens from Splash at home, and turns back from where it is on a change of mind', () => {
    const mail = mailView()
    expect(islandAfter(state('closed', null), mail, false, true)).toEqual(state('home', mail))
    expect(islandAfter(state('home', mail), mailView({ version: 4 }), false, true).phase).toBe('home')
    expect(islandAfter(state('open', mail), null, false, true)).toEqual(state('closing', mail))
    expect(islandAfter(state('closing', mail), reminders, false, true)).toEqual(state('open', reminders))
    expect(islandAfter(state('home', mail), null, false, true).phase).toBe('closed')
    expect(islandAfter(state('closed', mail), null, false, true).phase).toBe('closed')
  })

  it('never moves on arriving in a chat: as it was, and on the first read, it is drawn as it is', () => {
    const mail = mailView()
    expect(islandAfter(state('closed', null), mail, false, false)).toEqual(state('open', mail))
    expect(islandAfter(state('open', mail), null, false, false)).toEqual(state('closed', mail))
    expect(islandAfter(state('open', mail), reminders, true, false)).toEqual(state('open', reminders))
    expect(arrivedIsland(mail)).toEqual(state('open', mail))
    expect(arrivedIsland(null)).toEqual(state('closed', null))
  })

  it('draws a newer view of the same app in place', () => {
    const mail = mailView()
    const newer = mailView({ version: 4, filter: { tab: 'unread', search: null } })
    expect(islandAfter(state('open', mail), newer, false, true)).toEqual(state('open', newer))
    const unfolding = state('open', mail, { unfolding: true })
    expect(islandAfter(unfolding, newer, false, true)).toEqual({ ...unfolding, shown: newer })
  })

  it('folds into the pill for another app, still drawing the one leaving, and draws the newest once folded', () => {
    const mail = mailView()
    // Asked for here: it folds before the answer is in.
    expect(islandAfter(state('open', mail), mail, true, true)).toEqual(state('pill', mail))
    // Opened by the assistant: the view is the next app's already.
    expect(islandAfter(state('open', mail), reminders, false, true)).toEqual(state('pill', mail))
    // From the middle of opening out of a pill, too.
    expect(islandAfter(state('open', reminders, { unfolding: true }), mail, false, true).phase).toBe('pill')
    // Folding: the app leaving stays drawn.
    expect(islandAfter(state('pill', mail), reminders, true, true)).toEqual(state('pill', mail))
    expect(islandAfter(state('pill', mail), reminders, false, true)).toEqual(state('pill', mail))
    // Folded: the newest view is drawn, out of sight.
    const folded = state('pill', mail, { folded: true })
    expect(islandAfter(folded, reminders, true, true)).toEqual({ ...folded, shown: reminders })
    expect(islandAfter(folded, mail, false, true)).toEqual(folded)
  })

  it('closes from the pill, or from the middle of opening out of it, from where it is', () => {
    const mail = mailView()
    expect(islandAfter(state('pill', mail, { folded: true }), null, true, true)).toEqual(state('closing', mail))
    expect(islandAfter(state('open', reminders, { unfolding: true }), null, false, true)).toEqual(
      state('closing', reminders),
    )
  })

  function island(phase: IslandPhase, unfolding = false, folded = false) {
    return renderToStaticMarkup(
      <Island ref={createRef()} phase={phase} unfolding={unfolding} folded={folded} label="Mail">
        <p>inside</p>
      </Island>,
    )
  }

  it("is a region named Splash island and its app, off unless open, carrying Splash's eyes", () => {
    const home = island('home')
    expect(home).toMatch(/^<div class="island-wrap" data-phase="home" inert="">/)
    expect(home).toContain(
      '<section aria-label="Splash island: Mail" class="island"><div class="island-face @container"><div class="island-content"><p>inside</p></div></div>',
    )
    expect(home).toContain('<span aria-hidden="true" class="island-eyes"><span class="splash-eye"></span><span class="splash-eye"></span></span>')
    expect(island('closing')).toContain('inert=""')
    expect(island('pill')).toMatch(/^<div class="island-wrap" data-phase="pill" inert="">/)
    expect(island('open')).not.toContain('inert')
    expect(island('open')).not.toContain('drops')
    expect(island('open', true)).toMatch(/^<div class="island-wrap" data-phase="open" data-unfolding="" /)
    expect(island('open')).not.toContain('data-unfolding')
    expect(island('pill', false, true)).toMatch(/^<div class="island-wrap" data-phase="pill" data-folded="" inert="">/)
    expect(island('pill')).not.toContain('data-folded')
  })

  it('folds into its own title in 400ms, eases to the next title as it holds, and opens out of it in 560ms, on easeInOutExpo', () => {
    expect(css).toContain('--ease-in-out-expo: cubic-bezier(0.87, 0, 0.13, 1);')
    expect(css).toContain('--motion-island-fold: 400ms;')
    expect(css).toContain('--motion-island-unfold: 560ms;')
    // The ease to the next title is the pill's beat.
    expect(css).toContain(`--motion-island-hold: ${PILL_HOLD_MS}ms;`)
    // With no title drawn, the pill is 7.5rem by 2.25rem at the top centre.
    const island = rule('.island')
    for (const fallback of [
      '--title-x: calc(50% - 3.75rem);',
      '--title-y: 0rem;',
      '--title-w: 7.5rem;',
      '--title-h: 2.25rem;',
      '--title-r: 1.125rem;',
      '--title-eyes: 0 0.075rem;',
    ]) {
      expect(island).toContain(fallback)
    }
    const pill = rule(".island-wrap[data-phase='pill'] .island")
    expect(pill).toMatch(
      /clip-path: inset\(\s*var\(--title-y\) calc\(100% - var\(--title-x\) - var\(--title-w\)\)\s*calc\(100% - var\(--title-y\) - var\(--title-h\)\) var\(--title-x\) round var\(--title-r\)\s*\);/,
    )
    expect(pill).toMatch(
      /clip-path var\(--motion-island-fold\) var\(--ease-in-out-expo\),\s*transform var\(--motion-island-open\) var\(--ease-drawer\)/,
    )
    // The paper, a hairline inside it.
    expect(rule(".island-wrap[data-phase='pill'] .island-face")).toMatch(
      /clip-path: inset\(\s*calc\(var\(--title-y\) \+ 1px\) calc\(100% - var\(--title-x\) - var\(--title-w\) \+ 1px\)\s*calc\(100% - var\(--title-y\) - var\(--title-h\) \+ 1px\) calc\(var\(--title-x\) \+ 1px\) round\s*calc\(var\(--title-r\) - 1px\)\s*\);/,
    )
    const eyes = rule(".island-wrap[data-phase='pill'] .island-eyes")
    expect(eyes).toContain('translate: var(--title-eyes);')
    expect(eyes).toContain('opacity var(--motion-fast) var(--ease-out) calc(var(--motion-island-fold) * 0.6)')
    expect(rule(".island-wrap[data-phase='pill'] .island-content")).toContain(
      'transition: opacity calc(var(--motion-island-fold) / 2) var(--ease-in-out);',
    )
    expect(rule(".island-wrap[data-phase='pill'][data-folded] :is(.island, .island-face)")).toContain(
      'transition: clip-path var(--motion-island-hold) var(--ease-in-out-expo);',
    )
    expect(rule(".island-wrap[data-phase='pill'] .splash-eye")).toContain(
      'animation: island-wait 2.4s var(--ease-in-out) var(--motion-island-fold) infinite;',
    )
    expect(rule(".island-wrap[data-phase='open'][data-unfolding] .island")).toMatch(
      /clip-path var\(--motion-island-unfold\) var\(--ease-in-out-expo\),\s*transform var\(--motion-island-open\) var\(--ease-drawer\)/,
    )
    expect(rule(".island-wrap[data-phase='open'][data-unfolding] .island-face")).toContain(
      'transition: clip-path var(--motion-island-unfold) var(--ease-in-out-expo);',
    )
    expect(rule(".island-wrap[data-phase='open'][data-unfolding] .island-content")).toMatch(
      /opacity calc\(var\(--motion-island-unfold\) \/ 3\) var\(--ease-out\)\s*calc\(var\(--motion-island-unfold\) \* 2 \/ 3\)/,
    )
    // A grown island's rules come after, so they take over once it has opened out.
    expect(css.indexOf(".island-wrap[data-phase='open'][data-unfolding] .island {")).toBeLessThan(
      css.indexOf(".island-wrap[data-phase='open'][data-grown] .island {"),
    )
  })

  it('has one size rule: laid out at the cap, shown as high as its content, held between a floor and the cap', () => {
    expect(rule('.island-wrap')).toContain('--island-cap: min(62dvh, 100dvh - 14rem);')
    expect(rule('.island-wrap')).toContain('--island-floor: 20rem;')
    expect(rule('.island')).toContain('height: var(--island-cap);')
    expect(rule('.island')).toContain('max-width: 50rem;')
    expect(rule('.island-content')).toContain('min-height: min(var(--island-floor), 100%);')
    expect(rule('.island-content')).toContain('max-height: 100%;')
    expect(rule(".island-wrap[data-phase='open'] .island")).toContain(
      'clip-path: inset(0 0 calc(100% - var(--island-h, 100%)) round 1.75rem);',
    )
    expect(rule(".island-wrap[data-phase='open'] .island-face")).toContain(
      'clip-path: inset(1px 1px calc(100% - var(--island-h, 100%) + 1px) round calc(1.75rem - 1px));',
    )
  })

  it('never animates a height: the morph and every change of size move only the clip, the transform and opacity', () => {
    const transitioned = [...css.matchAll(/transition:([^;]*);/g)].map((match) => match[1])
    expect(transitioned.some((value) => /\b(?:max-|min-)?height\b/.test(value))).toBe(false)
    for (const selector of [
      '.island',
      ".island-wrap[data-phase='open'] .island",
      ".island-wrap[data-phase='open'][data-unfolding] .island",
      ".island-wrap[data-phase='open'][data-grown] .island",
      ".island-wrap[data-phase='pill'] .island",
    ]) {
      const names = [...rule(selector).matchAll(/(clip-path|transform|opacity|[a-z-]+) var\(--motion/g)].map((m) => m[1])
      expect(names.length, selector).toBeGreaterThan(0)
      expect(names.every((name) => name === 'clip-path' || name === 'transform'), selector).toBe(true)
    }
  })

  it('opens in 680ms and closes in 520ms on the strong curves, the app fading in over the last third', () => {
    expect(css).toContain('--motion-island-open: 680ms;')
    expect(css).toContain('--motion-island-close: 520ms;')
    expect(css).toContain('--motion-island-fit: 400ms;')
    expect(rule(".island-wrap[data-phase='open'] .island")).toMatch(
      /clip-path var\(--motion-island-open\) var\(--ease-in-out-expo\),\s*transform var\(--motion-island-open\) var\(--ease-drawer\)/,
    )
    expect(rule('.island')).toMatch(
      /clip-path var\(--motion-island-close\) var\(--ease-in-out-expo\),\s*transform var\(--motion-island-close\) var\(--ease-in-out\)/,
    )
    expect(rule(".island-wrap[data-phase='open'] .island-content")).toMatch(
      /opacity calc\(var\(--motion-island-open\) \/ 3\) var\(--ease-out\)\s*calc\(var\(--motion-island-open\) \* 2 \/ 3\)/,
    )
    expect(rule(".island-wrap[data-phase='open'][data-grown] .island")).toContain(
      'clip-path var(--motion-island-fit) var(--ease-drawer)',
    )
  })
})

describe('Splash', () => {
  function splash(options: { place?: 'home' | 'greeting'; away?: boolean; working?: boolean } = {}) {
    return renderToStaticMarkup(
      <Splash
        ref={createRef()}
        place={options.place ?? 'home'}
        away={options.away ?? false}
        working={options.working ?? false}
        fieldId="message"
      />,
    )
  }

  it('is decorative and no launcher: no button, nothing read out, nothing it opens', () => {
    const html = splash()
    expect(html).toMatch(/^<div aria-hidden="true" data-state="rest" class="splash">/)
    expect(html).not.toContain('<button')
    expect(html).not.toMatch(/aria-label|role=|tabindex|Open Mail/i)
  })

  it('answers a press only with a squish and a blink', () => {
    expect(rule(".splash[data-pressed] .splash-body")).toContain('scale: 1.12 0.86;')
    expect(rule(".splash[data-pressed] .splash-eyes")).toContain('scale: 1 0.15;')
  })

  it("is made of the page's material, paper inside a hairline edge with ink eyes, and the island grows out of it in those colours", () => {
    expect(splash()).toContain(
      '<span class="splash-edge"></span><span class="splash-edge"></span><span class="splash-fill"></span><span class="splash-fill"></span>',
    )
    expect(rule('.splash-edge,\n  .splash-fill')).toContain('background: var(--color-rule);')
    expect(rule('.splash-fill')).toContain('background: var(--color-paper);')
    expect(rule('.splash-eye')).toContain('background: var(--color-ink);')
    // The island leaves home in Splash's colours, the page's, and takes its own open.
    expect(rule('.island-wrap')).toContain('--home-paper: var(--color-paper);')
    expect(rule('.island-wrap')).toContain('--home-rule: var(--color-rule);')
    expect(rule('.island-wrap')).toContain('--home-ink: var(--color-ink);')
    expect(rule('.island')).toContain('background: var(--home-rule);')
    expect(rule('.island-face')).toContain('background: var(--home-paper);')
    expect(rule('.island-eyes .splash-eye')).toContain('background: var(--home-ink);')
    const open = ".island-wrap:is([data-phase='open'], [data-phase='pill'])"
    expect(rule(`${open} .island`)).toContain('background: var(--color-rule);')
    expect(rule(`${open} .island-face`)).toContain('background: var(--color-paper);')
    expect(rule(`${open} .island-eyes .splash-eye`)).toContain('background: var(--color-ink);')
    expect(css).not.toContain('splash-ink')
  })

  it('rests, hops while a turn runs, and is not drawn at home while it is the island', () => {
    expect(splash()).toContain('data-state="rest"')
    expect(splash({ working: true })).toContain('data-state="working"')
    expect(splash()).not.toContain('data-away')
    expect(splash({ away: true })).toContain('data-away=""')
    expect(rule('.splash[data-away]')).toContain('opacity: 0;')
  })

  it('shows the work at home in place of the working dot', () => {
    expect(renderToStaticMarkup(<WorkingLine sentence="Checking your mail…" />)).toContain('working-dot')
    expect(css).toMatch(/\.splash-home \.working-dot \{\s*display: none;/)
  })

  it('greets on the new-chat screen at twice its size, drawn larger (not scaled), with the same material', () => {
    expect(splash({ place: 'greeting' })).toMatch(/^<div aria-hidden="true" data-state="rest" data-place="greeting" class="splash">/)
    expect(splash()).not.toContain('data-place')
    expect(rule(".splash[data-place='greeting'] .splash-body")).toMatch(/width: 4\.2rem;\s*height: 4\.2rem;/)
    expect(rule('.splash-body')).toMatch(/width: 2\.1rem;\s*height: 2\.1rem;/)
    expect(css).not.toMatch(/\.splash\[data-place='greeting'\][^{]*\{[^}]*scale/)
  })

  it('and the island and its app only fade where motion is reduced, in the layer that stills every transition', () => {
    const base = css.slice(css.indexOf('@layer base {'), css.indexOf('@layer components {'))
    expect(base).toMatch(
      /transition: none !important;\s*\}[\s\S]*?\.splash,\s*\.island,\s*\.island-content \{\s*transition: opacity 150ms linear !important;/,
    )
    const reduced = css.slice(css.lastIndexOf('@media (prefers-reduced-motion: reduce)'))
    expect(reduced).toMatch(/\.island \{\s*transform: none !important;/)
    // Switching app it keeps its size, and the app fades out while Splash's eyes show, still.
    expect(reduced).toMatch(
      /\.island-wrap\[data-phase='pill'\] \.island \{\s*clip-path: inset\(0 0 calc\(100% - var\(--island-h, 100%\)\) round 1\.75rem\);/,
    )
    expect(reduced).toMatch(/\.island-wrap\[data-phase='pill'\] \.island-content \{\s*opacity: 0;/)
    expect(reduced).toMatch(/\.island-wrap\[data-phase='pill'\] \.splash-eye,[^{]*\{\s*animation: none;/)
  })
})

describe('Mail in the island', () => {
  /** The markup of each tab's button, in order. */
  const tabsOf = (html: string) => html.match(/<button[^>]*aria-pressed[^>]*>[^<]*<\/button>/g) ?? []

  it('has its head: the name Mail in the centre, which switches app, and a close button at the right, nothing else', () => {
    const html = mail(mailView())
    const head = html.slice(0, html.indexOf('</button>', html.indexOf('id="close-app"')) + '</button>'.length)
    expect(head).toMatch(/^<div class="grid [^"]*grid-cols-\[2\.75rem_minmax\(0,1fr\)_2\.75rem\]/)
    expect(head).toMatch(
      /<h2 class="col-start-2 [^"]*justify-self-center[^"]*"><button [^>]*aria-label="Switch app, current: Mail".*Mail<svg.*<\/h2>/,
    )
    expect(head).toMatch(/<button type="button" id="close-app" aria-label="Close Mail" class="col-start-3 /)
    expect(head.replace(/<[^>]+>/g, '')).toBe('Mail')
    expect(html).not.toMatch(/emails ·|as of/)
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

  it('tells a list shown from a page Gmail gave earlier, which the chat is read again for 1.5 s after', () => {
    expect(fromKeptPage(mailView({ fetched_at: '2026-12-05T13:59:00Z' }))).toBe(true)
    expect(fromKeptPage(mailView({ fetched_at: '2026-12-05T14:00:00Z' }))).toBe(false)
    expect(fromKeptPage(mailView({ fetched_at: null }))).toBe(false)
    // Read as times, not as text: the backend writes whole seconds, a time can carry its milliseconds.
    expect(fromKeptPage(mailView({ as_of: '2026-12-05T14:00:00.500Z', fetched_at: '2026-12-05T14:00:00Z' }))).toBe(true)
    expect(KEPT_REREAD_MS).toBe(1500)
  })

  it("shows a sender's name, or the address when it has none", () => {
    expect(senderName('Mark Davies <mark.davies@example.com>')).toBe('Mark Davies')
    expect(senderName('"Davies, Mark" <mark.davies@example.com>')).toBe('Davies, Mark')
    expect(senderName('billing@acme.example')).toBe('billing@acme.example')
    expect(senderName('<billing@acme.example>')).toBe('billing@acme.example')
    expect(senderName('  Sarah Chen  ')).toBe('Sarah Chen')
    const rows = rowsOf(
      mail(
        mailView({
          rows: [
            { n: 1, sender: 'Mark Davies <mark@example.com>', subject: 'Hike', when: '9:27 AM', unread: false, starred: false },
            { n: 2, sender: 'billing@acme.example', subject: 'Invoice', when: 'Nov 28', unread: false, starred: false },
          ],
        }),
      ),
    )
    expect(rows[0]).toContain('>Mark Davies</span>')
    expect(rows[0]).not.toContain('mark@example.com')
    expect(rows[1]).toContain('>billing@acme.example</span>')
  })

  it('gives the number and the star narrow columns, the sender a fixed one and the rest of the line to the subject', () => {
    expect(rowsOf(mail(mailView()))[0]).toContain('grid-cols-[1.25rem_0.875rem_9rem_minmax(0,1fr)_auto]')
  })

  it('draws an unread row at weight 600, a read one at 400', () => {
    const rows = rowsOf(mail(mailView()))
    expect(cell(rows[0], 'Mark Davies')).toContain('font-semibold')
    expect(cell(rows[0], 'Re: Hiking trip Saturday')).toContain('font-semibold')
    expect(cell(rows[2], 'Amazon')).toContain('font-normal')
    expect(rows[2]).not.toContain('font-semibold')
    expect(rows[2]).not.toContain('Unread.')
  })

  it('orders each row by emphasis: the sender in ink, the subject in muted ink, the number and date quiet', () => {
    const row = rowsOf(mail(mailView()))[0]
    const classes = (text: string) => cell(row, text).split(' ')
    expect(classes('Mark Davies')).toContain('text-ink')
    expect(classes('Re: Hiking trip Saturday')).toContain('text-ink-muted')
    for (const quiet of ['1', '9:27 AM']) {
      expect(classes(quiet)).toEqual(expect.arrayContaining(['text-meta', 'text-ink-muted', 'tabular-nums', 'text-end']))
    }
    expect(row).toMatch(/<button[^>]* class="[^"]*\btext-row\b/)
  })

  it('shows unread by weight alone: a read row is the unread one with every 600 at 400', () => {
    const [unread, , read] = rowsOf(
      mail(
        mailView({
          rows: [
            { n: 1, sender: 'Amazon', subject: 'Shipped', when: 'Mon', unread: true, starred: false },
            { n: 2, sender: 'Mark', subject: 'Hike', when: 'Tue', unread: false, starred: false },
            { n: 1, sender: 'Amazon', subject: 'Shipped', when: 'Mon', unread: false, starred: false },
          ],
        }),
      ),
    )
    expect(unread).toContain('Unread.')
    expect(read).toBe(unread?.replaceAll('font-semibold', 'font-normal').replace('<span class="sr-only">Unread.</span>', ''))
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
    expect(rowsOf(html)).toEqual([])
  })

  it('says in one line when Mail could not be reached, and keeps the list as it was', () => {
    const html = mail(mailView(), { failure: 'Could not reach Mail.' })
    expect(html).toContain('<p role="status"')
    expect(html).toContain('Could not reach Mail.')
    expect(rowsOf(html)).toHaveLength(5)
    expect(mail(mailView())).not.toContain('role="status"')
  })

  it('shows an open email: back to the list, its number, its subject and each message', () => {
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
    // Its place on the list alone: Mail has no total, and the list may go on past the rows loaded.
    expect(html).toContain('<span class="shrink-0 text-meta text-ink-muted tabular-nums">Email 2</span>')
    expect(mail(mailView({ more: true, open: { n: 2, subject: 'Hike', messages: [] } }))).not.toMatch(/\d of \d/)
    expect(html).toContain('Dinner next week?</h3>')
    expect(html).toMatch(/<span class="text-row font-semibold">Sarah Chen<\/span><span class="text-meta text-ink-muted">Yesterday, 6:02 PM<\/span>/)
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

  /** The markup inside the island's scrolling part, and the markup before it. */
  const parts = (html: string) => {
    const start = html.indexOf('class="island-scroll')
    return { pinned: html.slice(0, start), scrolled: html.slice(start) }
  }

  it('scrolls only the rows: the head, the search box and the tabs stay pinned above them', () => {
    const { pinned, scrolled } = parts(mail(mailView()))
    expect(pinned).toContain('id="close-app"')
    expect(pinned).toContain('role="search"')
    expect(tabsOf(pinned)).toHaveLength(3)
    expect(rowsOf(pinned)).toEqual([])
    expect(rowsOf(scrolled)).toHaveLength(5)
  })

  it('scrolls only the messages of an open email: the way back and the subject stay pinned', () => {
    const open = { n: 2, subject: 'Dinner next week?', messages: [{ who: 'Sarah Chen', when: 'Yesterday', text: 'Free Thursday?' }] }
    const { pinned, scrolled } = parts(mail(mailView({ open })))
    expect(pinned).toContain('id="mail-back"')
    expect(pinned).toContain('Dinner next week?</h3>')
    expect(scrolled).toContain('Free Thursday?')
    expect(scrolled).not.toContain('</h3>')
  })

  it('keeps one side inset for the search box, the tabs, the rows and the open email', () => {
    const list = mail(mailView())
    expect(list).toMatch(/<form role="search" class="mx-5 [^"]*@max-\[32rem\]:mx-3\.5/)
    expect(list).toMatch(/class="island-tabs [^"]* px-5 [^"]*@max-\[32rem\]:px-3\.5/)
    expect(rowsOf(list).every((row) => / px-5 .*@max-\[32rem\]:px-3\.5/.test(row))).toBe(true)
    const open = mail(mailView({ open: { n: 1, subject: 'Hike', messages: [] } }))
    expect(open).toMatch(/<h3 class="[^"]*\bpx-5 [^"]*@max-\[32rem\]:px-3\.5/)
    expect(open).toMatch(/class="island-scroll relative px-5 @max-\[32rem\]:px-3\.5"/)
  })

  it('marks each email of the list with its number, and none of an open email', () => {
    const marks = (html: string) => [...html.matchAll(/data-row="(\d+)"/g)].map((match) => match[1])
    expect(marks(mail(mailView()))).toEqual(['1', '2', '3', '4', '5'])
    expect(marks(mail(mailView({ open: { n: 1, subject: 'Hike', messages: [] } })))).toEqual([])
  })

  it('closes a list stopped at 200 with one line that says how to find older ones', () => {
    const rows = Array.from({ length: 200 }, (_, i) => ({
      n: i + 1,
      sender: 'Garden Weekly',
      subject: `What to plant this week, no. ${i + 1}`,
      when: 'Nov 9',
      unread: false,
      starred: false,
    }))
    const html = mail(mailView({ rows }))
    const end = html.slice(html.lastIndexOf('</li>')).replace(/<[^>]+>/g, '')
    expect(end).toBe('That&#x27;s the first 200. Search to find older ones.')
    expect(mail(mailView({ rows, more: true }))).toContain('Loading more…')
  })
})

