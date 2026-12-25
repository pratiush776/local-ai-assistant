import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { createRef } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { HandLine } from '../src/components/Answer'
import { ASKING } from '../src/components/AppList'
import { AppShell } from '../src/components/AppShell'
import { KindIcon } from '../src/components/Icons'
import { Island } from '../src/components/Island'
import { Splash } from '../src/components/Splash'
import { WorkingLine } from '../src/components/WorkingLine'
import { createApi, type Api } from '../src/core/api'
import { failureLine } from '../src/core/apps'
import { LiveTurns } from '../src/core/live'
import { listName, type Look } from '../src/core/looks'
import { foldingAtOpen, foldOf, placeOf, senderName, toggleFold } from '../src/core/mail'
import { readEvents } from '../src/core/sse'
import { applyEvent, startTurn } from '../src/core/turn'
import type { DecisionKind, MailRow, OpenEmail, Screen, Show, TurnEvent } from '../src/core/types'
import { PILL_HOLD_MS, arrivedIsland, islandAfter, type IslandPhase, type IslandState } from '../src/theme/island'
import { sse, streamOf } from './helpers'

const MAIL_TABS = [
  { id: 'all', label: 'All' },
  { id: 'unread', label: 'Unread' },
  { id: 'starred', label: 'Starred' },
]

const mailRef = (id: string) => ({ kind: 'mail', id })

/** The five latest emails of the prototype's mockups. */
const latest: MailRow[] = [
  { ref: mailRef('m1'), pos: 1, sender: 'Mark Davies', subject: 'Re: Hiking trip Saturday', when: '9:27 AM', count: 1, unread: true, starred: false, draft: false },
  { ref: mailRef('m2'), pos: 2, sender: 'Sarah Chen', subject: 'Dinner next week?', when: 'Yesterday', count: 1, unread: true, starred: true, draft: false },
  { ref: mailRef('m3'), pos: 3, sender: 'Amazon', subject: 'Your order has shipped', when: 'Mon', count: 1, unread: false, starred: false, draft: false },
  { ref: mailRef('m4'), pos: 4, sender: 'Amazon', subject: 'Delivered: your package', when: 'Mon', count: 1, unread: false, starred: false, draft: false },
  { ref: mailRef('m5'), pos: 5, sender: 'Acme Accounting', subject: 'Invoice #4471 for November', when: 'Nov 28', count: 1, unread: true, starred: false, draft: false },
]

const noop = () => {}

interface Drawn {
  rows?: MailRow[]
  list?: Look['list']
  /** The email open, by its position, and as read (`undefined` while it is being read). */
  open?: { pos: number | null; email: OpenEmail | undefined }
  more?: boolean
  failure?: string | null
  tabs?: { id: string; label: string }[]
  waitingOn?: string
}

/** Mail in the island, as ChatApp draws it: on its first tab unless told. */
function mail(options: Drawn = {}) {
  const list = options.list ?? { tab: 'all' }
  const open = options.open
  const look: Look = {
    app: 'mail',
    list,
    open: open ? { ref: open.email?.ref ?? mailRef('m0'), pos: open.pos } : null,
  }
  return renderToStaticMarkup(
    <AppShell
      look={look}
      name={listName(look)}
      rows={options.rows ?? latest}
      rowsIn
      tabs={options.tabs ?? MAIL_TABS}
      chosen={'tab' in list ? list.tab : null}
      more={options.more ?? false}
      back="Latest"
      open={open?.email && { app: 'mail', item: open.email }}
      conversation={null}
      arriving={false}
      failure={options.failure ?? null}
      feed={{ batch: null, ready: true, loaded: null, onMore: noop, onSeen: noop, asking: null }}
      wait={(ref) => (ref.id === options.waitingOn ? { onGoTo: noop } : null)}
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

/** The markup of each row's button, in order. */
const rowsOf = (html: string) => html.match(/<button[^>]*id="mail-row-\d+"[\s\S]*?<\/button>/g) ?? []

const css = readFileSync(join(import.meta.dirname, '..', 'src', 'index.css'), 'utf8')
/** The declarations of the first rule in index.css whose whole selector is `selector`. */
const rule = (selector: string) => {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const start = css.search(new RegExp(`(?:\\}|\\*/)\\n  ${escaped} \\{`))
  return start < 0 ? '' : css.slice(start + 1, css.indexOf('}', start + 1))
}

/** A list of emails the assistant showed, as the `show` event carries it (web/API.md). */
function northwind(changes: Partial<Show> = {}): Show {
  return {
    id: 's_9d41',
    app: 'mail',
    what: { tab: null, q: null, label: 'emails from Northwind Books' },
    rows: [
      { ref: mailRef('n1'), pos: 1, sender: 'Northwind Books', subject: 'Your order has shipped', when: 'Yesterday', count: 1, unread: true, starred: true, draft: false },
      { ref: mailRef('n2'), pos: 2, sender: 'Northwind Books', subject: 'Order confirmation', when: 'Dec 2', count: 1, unread: false, starred: false, draft: false },
    ],
    next: null,
    open: null,
    ...changes,
  }
}

describe('a question about an email', () => {
  it('has the envelope icon, as a draft does', () => {
    const icon = (kind: DecisionKind) => renderToStaticMarkup(<KindIcon kind={kind} />)
    expect(icon('email')).toBe(icon('draft'))
    expect(icon('email')).not.toBe(icon('other'))
  })
})

describe('the show and changed events', () => {
  it('pass the stream reader', async () => {
    const show = northwind()
    const refs = [{ kind: 'reminder', id: 'reminder-42' }]
    const events: TurnEvent[] = []
    for await (const event of readEvents(streamOf([sse(4, 'show', show), sse(5, 'changed', { refs })]))) {
      events.push(event)
    }
    expect(events).toEqual([
      { id: 4, event: 'show', data: show },
      { id: 5, event: 'changed', data: { refs } },
    ])
  })

  it('leave a shown part on the live turn, the open item as its ref only; a replay adds none', () => {
    const open: OpenEmail = { ref: mailRef('n2'), subject: 'Order confirmation', messages: [], drafts: [] }
    let turn = applyEvent(startTurn('Any mail from Northwind?'), { id: 2, event: 'show', data: northwind({ open }) })
    expect(turn.parts).toEqual([{ type: 'shown', show: { ...northwind(), open: mailRef('n2') }, count: 2 }])
    turn = applyEvent(turn, { id: 2, event: 'show', data: northwind({ open }) })
    expect(turn.parts).toHaveLength(1)
    // A change draws nothing on the turn.
    expect(applyEvent(turn, { id: 3, event: 'changed', data: { refs: [] } }).parts).toBe(turn.parts)
  })

  /** A chat whose stream carries a show and a change, then ends. */
  function streaming() {
    const show = northwind()
    const refs = [{ kind: 'reminder', id: 'reminder-42' }]
    const stream = (from: number) =>
      new Response(
        streamOf(
          [
            sse(1, 'turn', { thread_id: 't', client_id: 'c' }),
            sse(2, 'show', show),
            sse(3, 'changed', { refs }),
            sse(4, 'done', { stopped: null }),
          ].slice(from),
        ),
      )
    const api = {
      send: async () => stream(0),
      events: async (_id: string, after: number) => stream(after),
      thread: async () => ({ turns: [] }),
    } as unknown as Api
    const hooks = {
      turnStarted: noop,
      turnEnded: vi.fn(async () => 0),
      unreachable: noop,
      shown: vi.fn(),
      changed: vi.fn(),
      undone: vi.fn(),
    }
    return { live: new LiveTurns(api, hooks), hooks, show, refs }
  }

  it('reach the page as live on a stream it opened, and tell it the changed items', async () => {
    const { live, hooks, show, refs } = streaming()
    await live.send('t', 'Any mail from Northwind?', 0)
    await vi.waitFor(() => expect(hooks.turnEnded).toHaveBeenCalled())
    expect(hooks.shown).toHaveBeenCalledWith('t', show, true)
    expect(hooks.changed).toHaveBeenCalledWith('t', refs, true, expect.objectContaining({ ended: false }))
  })

  it('reach the page as live on a stream it opened that broke and was joined again', async () => {
    const show = northwind()
    const after: number[] = []
    const api = {
      // The stream breaks right after the turn starts; the show comes on the stream joined again.
      send: async () => new Response(streamOf([sse(1, 'turn', { thread_id: 't', client_id: 'c' })], { breakAtEnd: true })),
      events: async (_id: string, from: number) => {
        after.push(from)
        return new Response(streamOf([sse(2, 'show', show), sse(3, 'done', { stopped: null })]))
      },
    } as unknown as Api
    const hooks = { turnStarted: noop, turnEnded: vi.fn(async () => 0), unreachable: noop, shown: vi.fn(), changed: vi.fn(), undone: vi.fn() }
    await new LiveTurns(api, hooks).send('t', 'Any mail from Northwind?', 0)
    await vi.waitFor(() => expect(hooks.turnEnded).toHaveBeenCalled(), { timeout: 3000 })
    expect(after).toEqual([1])
    expect(hooks.shown).toHaveBeenCalledWith('t', show, true)
  })

  it('reach the page as history on a turn joined from its start (after a reload)', async () => {
    const { live, hooks, show } = streaming()
    live.join('t', { user: 'Any mail from Northwind?', user_attachments: [], parts: [], jobs: [], steps: [] }, 0)
    await vi.waitFor(() => expect(hooks.turnEnded).toHaveBeenCalled())
    expect(hooks.shown).toHaveBeenCalledWith('t', show, false)
  })
})

describe('the quiet line in a chat', () => {
  it('draws the quiet line of a change made by hand as one muted line, no bubble', () => {
    expect(renderToStaticMarkup(<HandLine line={'You marked "Call the bank" done.'} />)).toBe(
      '<p class="text-meta text-ink-muted">You marked &quot;Call the bank&quot; done.</p>',
    )
  })
})

describe('the app routes', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  function answering(status: number, body: unknown) {
    const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(body), { status }))
    vi.stubGlobal('fetch', fetch)
    return fetch
  }

  it('read the apps, a tab, a search and the next batch, and an email', async () => {
    const api = createApi('')
    let fetch = answering(200, { apps: [] })
    expect(await api.apps()).toEqual([])
    expect(fetch.mock.calls[0]?.[0]).toBe('/v0/apps')
    const batch = { rows: latest, next: 'bTp1', what: 'unread emails' }
    fetch = answering(200, batch)
    expect(await api.items('mail', { tab: 'unread' })).toEqual(batch)
    await api.items('mail', { q: 'from mark' }, 'bTp1')
    await api.items('clock', { tab: null })
    expect(fetch.mock.calls.map((call) => call[0])).toEqual([
      '/v0/apps/mail/items?tab=unread',
      '/v0/apps/mail/items?q=from+mark&cursor=bTp1',
      '/v0/apps/clock/items',
    ])
    fetch = answering(200, { ref: mailRef('a b'), subject: 'Hike', messages: [], drafts: [] })
    await api.item('mail', 'a b')
    expect(fetch.mock.calls[0]?.[0]).toBe('/v0/apps/mail/items/a%20b')
  })

  it('throw a refusal with its word, so a mail read answered not_connected can be told', async () => {
    answering(409, { error: 'not_connected' })
    await expect(createApi('').items('mail', { tab: 'all' })).rejects.toMatchObject({ status: 409, error: 'not_connected' })
  })

  it('post a hand change with the chat in view, and read the changed items and the quiet line', async () => {
    const fetch = answering(200, { changed: [{ kind: 'reminder', id: 'reminder-42' }], line: 'You marked "Call the bank" done.' })
    const api = createApi('')
    expect(await api.act('reminders', '42', 'done', 'c8a1f0e2')).toEqual({
      kind: 'done',
      changed: [{ kind: 'reminder', id: 'reminder-42' }],
      line: 'You marked "Call the bank" done.',
    })
    await api.act('reminders', '42', 'undone', null)
    expect(fetch.mock.calls.map((call) => [call[0], call[1]?.body])).toEqual([
      ['/v0/apps/reminders/items/42/act', JSON.stringify({ action: 'done', thread_id: 'c8a1f0e2' })],
      ['/v0/apps/reminders/items/42/act', JSON.stringify({ action: 'undone' })],
    ])
    expect(fetch.mock.calls[0]?.[1]?.method).toBe('POST')
  })

  it('name the three refusals of a hand change, and throw on any other', async () => {
    const api = createApi('')
    for (const reason of ['waiting', 'busy', 'away'] as const) {
      answering(409, { error: reason })
      expect(await api.act('reminders', '42', 'done', 't')).toEqual({ kind: 'refused', reason })
    }
    for (const [status, body] of [
      [404, { error: 'not_found' }],
      [422, { error: 'action' }],
      [409, { error: 'other' }],
      [500, null],
    ] as const) {
      answering(status, body)
      await expect(api.act('reminders', '42', 'done', 't'), String(status)).rejects.toThrow()
    }
  })

  it('read the questions waiting, unwrapped', async () => {
    const waiting = [{ thread_id: 'c8', request_id: 'call_3', title: 'Delete this reminder?', thread_title: 'Bank', refs: [] }]
    const fetch = answering(200, { waiting })
    expect(await createApi('').waiting()).toEqual(waiting)
    expect(fetch.mock.calls[0]?.[0]).toBe('/v0/waiting')
  })

  it('send what is on the screen with a message, and null when no app is open', async () => {
    const fetch = vi.fn(async (_url: string, _init?: RequestInit) => new Response(null, { status: 204 }))
    vi.stubGlobal('fetch', fetch)
    const screen: Screen = {
      app: 'mail',
      what: { tab: 'unread' },
      rows: [{ ref: mailRef('m1'), pos: 1 }],
      open: null,
    }
    const api = createApi('')
    await api.send('t', 'open the first one', 'm-7f3c', undefined, [], screen)
    await api.send('t', 'hello', 'm-7f3d')
    const bodies = fetch.mock.calls.map((call) => JSON.parse(String(call[1]?.body)) as Record<string, unknown>)
    expect(bodies[0]?.screen).toEqual(screen)
    expect(bodies[1]).toHaveProperty('screen', null)
  })
})

describe('the island', () => {
  const mailLook: Look = { app: 'mail', list: { tab: 'all' }, open: null }
  const reminders: Look = { app: 'reminders', list: { tab: 'today' }, open: null }
  const state = (phase: IslandPhase, shown: Look | null, more: Partial<IslandState> = {}): IslandState => ({
    phase,
    shown,
    folded: false,
    unfolding: false,
    ...more,
  })

  it('opens from Splash at home, and turns back from where it is on a change of mind', () => {
    expect(islandAfter(state('closed', null), mailLook)).toEqual(state('home', mailLook))
    expect(islandAfter(state('home', mailLook), { ...mailLook, list: { tab: 'unread' } }).phase).toBe('home')
    expect(islandAfter(state('open', mailLook), null)).toEqual(state('closing', mailLook))
    expect(islandAfter(state('closing', mailLook), reminders)).toEqual(state('open', reminders))
    expect(islandAfter(state('home', mailLook), null).phase).toBe('closed')
    expect(islandAfter(state('closed', mailLook), null).phase).toBe('closed')
  })

  it('is drawn as it is on arriving in a place', () => {
    expect(arrivedIsland(mailLook)).toEqual(state('open', mailLook))
    expect(arrivedIsland(null)).toEqual(state('closed', null))
  })

  it('draws another look of the same app in place', () => {
    const unread: Look = { ...mailLook, list: { tab: 'unread' } }
    expect(islandAfter(state('open', mailLook), unread)).toEqual(state('open', unread))
    const unfolding = state('open', mailLook, { unfolding: true })
    expect(islandAfter(unfolding, unread)).toEqual({ ...unfolding, shown: unread })
  })

  it('keeps Today visible until the fold, and reverses a closing panel in place', () => {
    const day = { app: 'today' } as const
    const open = arrivedIsland<Look | typeof day>(day)
    expect(islandAfter(open, mailLook)).toEqual({ ...open, phase: 'pill' })
    expect(islandAfter(islandAfter(open, null), day)).toEqual(open)
  })

  it('folds into the pill for another app, still drawing the one leaving, and draws the newest once folded', () => {
    expect(islandAfter(state('open', mailLook), reminders)).toEqual(state('pill', mailLook))
    // From the middle of opening out of a pill, too.
    expect(islandAfter(state('open', reminders, { unfolding: true }), mailLook).phase).toBe('pill')
    // Folding: the app leaving stays drawn.
    expect(islandAfter(state('pill', mailLook), reminders)).toEqual(state('pill', mailLook))
    // Folded: the newest look is drawn, out of sight.
    const folded = state('pill', mailLook, { folded: true })
    expect(islandAfter(folded, reminders)).toEqual({ ...folded, shown: reminders })
  })

  it('closes from the pill, or from the middle of opening out of it, from where it is', () => {
    expect(islandAfter(state('pill', mailLook, { folded: true }), null)).toEqual(state('closing', mailLook))
    expect(islandAfter(state('open', reminders, { unfolding: true }), null)).toEqual(state('closing', reminders))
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
      '--title-eyes: 0 calc(var(--title-r) - var(--splash-radius));',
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
    expect(rule('.island-wrap')).toContain('--island-inset: 0rem;')
    expect(rule('.island-wrap[data-drawer] .island-face,\n  .island-wrap[data-day] .island-face')).toContain('padding-inline: var(--island-inset);')
    expect(rule('.island-wrap')).toContain('--island-tall: min(80dvh, 100dvh - 9rem);')
    // A Knowledge page (it carries its trail) takes the taller cap, and is laid out at it;
    // every other app is laid out at its own cap, so nothing of it lies under the clip.
    expect(rule('.island-wrap:has([data-island-tall])')).toContain('--island-cap: var(--island-tall);')
    expect(rule('.island')).toContain('height: var(--island-most);')
    // Its cap, unless a question waits in the chat: then what is free above that card.
    expect(rule('.island')).toContain(
      '--island-most: min(var(--island-cap), max(var(--island-least), var(--island-room, 100dvh)));',
    )
    expect(rule('.island-wrap')).toContain('--island-least: 12rem;')
    // Leaving the taller cap, the box drops only once the clip has eased (the clip's own
    // time); reaching it, at once.
    expect(rule(".island-wrap[data-phase='open'][data-grown] .island")).toContain(
      'height 0s linear var(--island-drop, var(--motion-island-fit));',
    )
    expect(rule('.island-wrap:has([data-island-tall])')).toContain('--island-drop: 0s;')
    expect(rule('.island')).toContain('max-width: 50rem;')
    expect(rule('.island-content')).toContain('min-height: min(var(--island-floor), var(--island-most));')
    expect(rule('.island-content')).toContain('max-height: min(100%, var(--island-most));')
    expect(rule(".island-wrap[data-phase='open'] .island")).toContain(
      'clip-path: inset(0 var(--island-inset) calc(100% - var(--island-h, 100%)) round 1.75rem);',
    )
    expect(rule(".island-wrap[data-phase='open'] .island-face")).toContain(
      'clip-path: inset(1px calc(var(--island-inset) + 1px) calc(100% - var(--island-h, 100%) + 1px) round calc(1.75rem - 1px));',
    )
  })

  it('never animates a height: the morph and every change of size move only the clip, the transform and opacity', () => {
    const transitioned = [...css.matchAll(/transition:([^;]*);/g)].map((match) => match[1])
    // A height changes in one step, never over time: only the island's box takes a lower
    // cap, with no duration, once the clip has eased to it.
    const heights = transitioned.flatMap((value) =>
      [...value.matchAll(/\b((?:max-|min-)?height) (\S+)/g)].map((match) => `${match[1]} ${match[2]}`),
    )
    expect(heights).toEqual(['height 0s'])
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
  function splash(options: { away?: boolean; working?: boolean } = {}) {
    return renderToStaticMarkup(
      <Splash
        ref={createRef()}
        away={options.away ?? false}
        working={options.working ?? false}
        fieldId="message"
      />,
    )
  }

  it('opens the app drawer from a labelled, keyboard-accessible button at rest', () => {
    const html = splash()
    expect(html).toMatch(/^<button type="button" aria-label="Open apps"/)
    expect(html).toContain('aria-haspopup="menu" aria-expanded="false"')
    expect(html).toContain('data-state="rest" class="splash"')
    expect(html).not.toContain('aria-hidden="true"')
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

  it('keeps the working dot visible while Splash is home, even before a tool label arrives', () => {
    expect(renderToStaticMarkup(<WorkingLine sentence="Checking your mail…" />)).toContain('working-dot')
    expect(renderToStaticMarkup(<WorkingLine sentence={null} />)).toContain('working-dot')
    expect(css).not.toMatch(/\.working-dot\s*\{\s*display: none;/)
  })

  it('rests at the top centre at the same size on every screen', () => {
    expect(rule('.splash')).toContain('left: 50%;')
    expect(css).toContain('--splash-size: 2.52rem;')
    for (const face of ['.splash-body', '.island-eyes']) {
      expect(rule(face)).toMatch(/width: var\(--splash-size\);\s*height: var\(--splash-size\);/)
    }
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
      /\.island-wrap\[data-phase='pill'\] \.island \{\s*clip-path: inset\(0 var\(--island-inset\) calc\(100% - var\(--island-h, 100%\)\) round 1\.75rem\);/,
    )
    expect(reduced).toMatch(/\.island-wrap\[data-phase='pill'\] \.island-content \{\s*opacity: 0;/)
    expect(reduced).toMatch(/\.island-wrap\[data-phase='pill'\] \.splash-eye,[^{]*\{\s*animation: none;/)
  })
})

describe('Mail in the island', () => {
  /** The markup of each tab's button, in order. */
  const tabsOf = (html: string) => html.match(/<button[^>]*aria-pressed[^>]*>[^<]*<\/button>/g) ?? []
  const dinner: OpenEmail = {
    ref: mailRef('m2'),
    subject: 'Dinner next week?',
    messages: [{ who: 'Sarah Chen', when: 'Yesterday, 6:02 PM', text: 'Are you free Thursday?\n\nSarah', unread: true }],
    drafts: [],
  }

  it('has its head: the name Mail in the centre, which switches app, and a close button at the right, nothing else', () => {
    const html = mail()
    const head = html.slice(0, html.indexOf('</button>', html.indexOf('id="close-app"')) + '</button>'.length)
    expect(head).toContain('grid-cols-[var(--spacing-11)_minmax(0,1fr)_var(--spacing-11)]')
    expect(head).toMatch(
      /<h2 class="col-start-2 [^"]*justify-self-center[^"]*"><button [^>]*aria-label="Switch app, current: Mail".*Mail<svg.*<\/h2>/,
    )
    expect(head).toMatch(/<button type="button" id="close-app" aria-label="Close Mail" class="col-start-3 /)
    expect(head.replace(/<[^>]+>/g, '')).toBe('Mail')
    expect(html).not.toMatch(/emails ·|as of/)
  })

  it("has a search box that shows the list's own search words", () => {
    const html = mail()
    expect(html).toMatch(/<form role="search"/)
    expect(html).toMatch(/<input type="search" aria-label="Search mail" placeholder="Search mail"[^>]*value=""/)
    expect(mail({ list: { q: 'amazon' } })).toMatch(/aria-label="Search mail"[^>]*value="amazon"/)
  })

  it("draws the app's tabs, the list's own selected, none when the list is no tab", () => {
    const tabs = tabsOf(mail({ list: { tab: 'unread' } }))
    expect(tabs.map((tab) => tab.replace(/<[^>]+>/g, ''))).toEqual(['All', 'Unread', 'Starred'])
    expect(tabs.map((tab) => tab.includes('aria-pressed="true"'))).toEqual([false, true, false])
    const none = tabsOf(mail({ list: { q: 'amazon' } }))
    expect(none.some((tab) => tab.includes('aria-pressed="true"'))).toBe(false)
    const other = tabsOf(mail({ tabs: [{ id: 'sent', label: 'Sent' }], list: { tab: 'sent' } }))
    expect(other).toHaveLength(1)
    expect(other[0]).toContain('>Sent<')
  })

  it('keeps the tabs on one line that scrolls sideways where the island is narrow', () => {
    expect(mail()).toMatch(/class="island-tabs [^"]*@max-\[32rem\]:flex-nowrap [^"]*@max-\[32rem\]:overflow-x-auto/)
  })

  it('lists the emails: number, star, sender, subject and date in each row', () => {
    const rows = rowsOf(mail())
    expect(rows).toHaveLength(5)
    expect(rows.every((row) => row.startsWith('<button type="button"'))).toBe(true)
    const text = (rows[0] ?? '').replace(/<[^>]+>/g, '|').split('|').filter(Boolean)
    expect(text).toEqual(['1', 'Mark Davies', 'Re: Hiking trip Saturday', '9:27 AM', 'Unread.'])
    expect(rows[0]).toContain('<svg')
  })

  it('marks a starred row with a star read out, and the others with an outline', () => {
    const rows = rowsOf(mail())
    expect(rows[1]).toContain('aria-label="Starred"')
    expect(rows.filter((row) => row.includes('aria-label="Starred"'))).toHaveLength(1)
    expect(rows[0]).toMatch(/<svg aria-hidden="true"[^>]*fill="none"/)
  })

  /** The classes of the span in `row` whose text is `text`. */
  const cell = (row: string | undefined, text: string) =>
    row?.match(new RegExp(`<span class="([^"]*)">${text}</span>`))?.[1] ?? ''

  it("shows a sender's name, or the address when it has none", () => {
    expect(senderName('Mark Davies <mark.davies@example.com>')).toBe('Mark Davies')
    expect(senderName('"Davies, Mark" <mark.davies@example.com>')).toBe('Davies, Mark')
    expect(senderName('billing@acme.example')).toBe('billing@acme.example')
    expect(senderName('<billing@acme.example>')).toBe('billing@acme.example')
    expect(senderName('  Sarah Chen  ')).toBe('Sarah Chen')
    const rows = rowsOf(
      mail({
        rows: [
          { ref: mailRef('a'), pos: 1, sender: 'Mark Davies <mark@example.com>', subject: 'Hike', when: '9:27 AM', count: 1, unread: false, starred: false, draft: false },
          { ref: mailRef('b'), pos: 2, sender: 'billing@acme.example', subject: 'Invoice', when: 'Nov 28', count: 1, unread: false, starred: false, draft: false },
        ],
      }),
    )
    expect(rows[0]).toContain('>Mark Davies</span>')
    expect(rows[0]).not.toContain('mark@example.com')
    expect(rows[1]).toContain('>billing@acme.example</span>')
  })

  it('gives the number and the star narrow columns, the sender a fixed one and the rest of the line to the subject', () => {
    expect(rowsOf(mail())[0]).toContain('grid-cols-[1.25rem_0.875rem_9rem_minmax(0,1fr)_auto]')
  })

  it('draws an unread row at weight 600, a read one at 400', () => {
    const rows = rowsOf(mail())
    expect(cell(rows[0], 'Mark Davies')).toContain('font-semibold')
    expect(cell(rows[0], 'Re: Hiking trip Saturday')).toContain('font-semibold')
    expect(cell(rows[2], 'Amazon')).toContain('font-normal')
    expect(rows[2]).not.toContain('font-semibold')
    expect(rows[2]).not.toContain('Unread.')
  })

  it('orders each row by emphasis: the sender in ink, the subject in muted ink, the number and date quiet', () => {
    const row = rowsOf(mail())[0]
    const classes = (text: string) => cell(row, text).split(' ')
    expect(classes('Mark Davies')).toContain('text-ink')
    expect(classes('Re: Hiking trip Saturday')).toContain('text-ink-muted')
    for (const quiet of ['1', '9:27 AM']) {
      expect(classes(quiet)).toEqual(expect.arrayContaining(['text-meta', 'text-ink-muted', 'tabular-nums', 'text-end']))
    }
    expect(row).toMatch(/<button[^>]* class="[^"]*\btext-row\b/)
  })

  it('shows unread by weight alone: a read row is the unread one with every 600 at 400', () => {
    const shipped = { sender: 'Amazon', subject: 'Shipped', when: 'Mon', count: 1, starred: false, draft: false }
    const [unread, read] = rowsOf(
      mail({
        rows: [
          { ref: mailRef('a'), pos: 1, ...shipped, unread: true },
          { ref: mailRef('b'), pos: 1, ...shipped, unread: false },
        ],
      }),
    )
    expect(unread).toContain('Unread.')
    expect(read).toBe(unread?.replaceAll('font-semibold', 'font-normal').replace('<span class="sr-only">Unread.</span>', ''))
  })

  it('puts each row on two lines where the island is narrow: sender and date, then subject', () => {
    const row = rowsOf(mail())[0]
    expect(cell(row, 'Mark Davies')).toContain('@max-[32rem]:col-start-2')
    expect(cell(row, '9:27 AM')).toContain('@max-[32rem]:col-start-3')
    expect(cell(row, 'Re: Hiking trip Saturday')).toContain('@max-[32rem]:row-start-2')
  })

  it('takes clicks on its rows and tabs while nothing waits', () => {
    const html = mail()
    expect([...rowsOf(html), ...tabsOf(html)].some((button) => button.includes('aria-disabled'))).toBe(false)
    expect(rowsOf(html).every((row) => row.includes('cursor-pointer'))).toBe(true)
  })

  it('locks only the row a question is about: the other rows and the tabs still take clicks', () => {
    const html = mail({ waitingOn: 'm5' })
    const rows = rowsOf(html)
    expect(rows[4]).toContain('aria-disabled="true"')
    expect(rows[4]).toContain('cursor-default')
    expect(html.match(new RegExp(ASKING, 'g'))).toHaveLength(1)
    expect(rows.slice(0, 4).some((row) => row.includes('aria-disabled'))).toBe(false)
    expect(tabsOf(html).some((tab) => tab.includes('aria-disabled'))).toBe(false)
  })

  it('says when the list is empty', () => {
    const html = mail({ rows: [] })
    expect(html).toContain('No emails here.')
    expect(rowsOf(html)).toEqual([])
  })

  it('says in one line when Mail could not be reached, and keeps the rows it had', () => {
    const html = mail({ failure: failureLine('list', 'mail') })
    expect(html).toContain('<p role="status"')
    expect(html).toContain('Could not reach Mail.')
    expect(rowsOf(html)).toHaveLength(5)
    expect(mail()).not.toContain('role="status"')
    expect(failureLine('open', 'mail')).toBe("Couldn't open that email.")
  })

  it('shows an open email: back to the list, its position, its subject and each message', () => {
    const html = mail({ open: { pos: 2, email: dinner } })
    expect(html).toMatch(/<button type="button" id="mail-back"[^>]*>.*Back to .*Latest<\/span><\/button>/)
    // Its place on the list alone: Mail has no total, and the list may go on past the rows loaded.
    expect(html).toContain('<span class="shrink-0 text-meta text-ink-muted tabular-nums">Email 2</span>')
    expect(mail({ more: true, open: { pos: 2, email: dinner } })).not.toMatch(/\d of \d/)
    expect(html).toContain('Dinner next week?</h3>')
    expect(html).toMatch(/<span class="text-row font-semibold">Sarah Chen<\/span><span class="text-meta text-ink-muted">Yesterday, 6:02 PM<\/span>/)
    expect(html).toMatch(/whitespace-pre-wrap[^>]*>Are you free Thursday\?\n\nSarah<\/p>/)
    expect(rowsOf(html)).toEqual([])
    expect(html).not.toContain('Search mail')
    expect(tabsOf(html)).toEqual([])
    expect(html).not.toMatch(/>(Reply|Archive)</)
  })

  it('shows only the way back while the email is being read, and no position for one opened with no list', () => {
    const reading = mail({ open: { pos: 2, email: undefined } })
    expect(reading).toContain('id="mail-back"')
    expect(reading).not.toContain('</h3>')
    expect(mail({ open: { pos: null, email: dinner } })).not.toContain('Email ')
  })

  it('shows on a conversation row how many messages it has, read out, and no count on a single email', () => {
    const [three, one] = rowsOf(
      mail({
        rows: [
          { ...latest[0]!, count: 3 },
          { ...latest[1]!, count: 1 },
        ],
      }),
    )
    const text = (three ?? '').replace(/<[^>]+>/g, '|').split('|').filter(Boolean)
    expect(text).toEqual(['1', 'Mark Davies', '3', 'Re: Hiking trip Saturday', '9:27 AM', '3 messages.', 'Unread.'])
    // The figure is quiet beside the sender, whose name alone is cut where the column is short.
    expect(three).toMatch(
      /<span class="col-start-3 row-start-1 [^"]*flex min-w-0[^"]*"><span class="truncate">Mark Davies<\/span><span aria-hidden="true" class="[^"]*text-ink-muted[^"]*">3<\/span><\/span>/,
    )
    expect(three).toContain('<span class="sr-only">3 messages.</span>')
    expect(one).not.toContain('messages.')
    expect(cell(one, 'Sarah Chen')).toContain('truncate')
  })

  /** A conversation of four, newest first: the newest read, then read, unread, read. */
  const hike: OpenEmail = {
    ref: mailRef('m1'),
    subject: 'Re: Hiking trip Saturday',
    messages: [
      { who: 'Mark Davies', when: 'Today, 9:27 AM', text: 'Yes! 8:00 at the trailhead?\n\nMark', unread: false },
      { who: 'You', when: 'Yesterday, 8:15 PM', text: '\nStill on for Saturday?\nWhat time should we meet?', unread: false },
      { who: 'Mark <b>Davies</b>', when: 'Mon, 7:48 PM', text: 'Want to do the ridge loop?\n\nMark', unread: true },
      { who: 'Mark Davies', when: 'Mon, 9:02 AM', text: '<i>Hike</i> this weekend?\nI can drive.', unread: false },
    ],
    drafts: [],
  }
  /** Each message of an open email, in order, as drawn: its markup up to the next one. */
  const messagesOf = (html: string) => parts(html).scrolled.split('<div class="').slice(2)

  it('opens a conversation in its order, newest first: the newest open, older read ones folded, unread ones open', () => {
    const drawn = messagesOf(mail({ open: { pos: 1, email: hike } }))
    expect(drawn).toHaveLength(4)
    const whose = drawn.map((message) => message.match(/(Mark Davies|You|Mark &lt;b&gt;Davies&lt;\/b&gt;)/)?.[1])
    expect(whose).toEqual(['Mark Davies', 'You', 'Mark &lt;b&gt;Davies&lt;/b&gt;', 'Mark Davies'])
    const folded = drawn.map((message) => (message.includes('aria-expanded="false"') ? 'folded' : 'open'))
    expect(folded).toEqual(['open', 'folded', 'open', 'folded'])
    // The newest is open even when read, and an open one is never a button.
    expect(drawn[0]).not.toContain('<button')
    expect(drawn[0]).toMatch(/whitespace-pre-wrap[^>]*>Yes! 8:00 at the trailhead\?\n\nMark<\/p>/)
    expect(drawn[2]).not.toContain('<button')
    expect(drawn[2]).toMatch(/whitespace-pre-wrap[^>]*>Want to do the ridge loop\?\n\nMark<\/p>/)
  })

  it('folds an older read message to one line, a button: its sender, when, and its first line only', () => {
    const [, you, , oldest] = messagesOf(mail({ open: { pos: 1, email: hike } }))
    expect(you).toMatch(/^[^"]*"><button type="button" aria-expanded="false" class="[^"]*">/)
    // Its words, after the rest of its own opening tag.
    expect((you ?? '').replace(/<[^>]+>/g, '|').split('|').filter(Boolean).slice(1)).toEqual([
      'You',
      'Yesterday, 8:15 PM',
      'Still on for Saturday?',
    ])
    expect(you).not.toContain('What time should we meet?')
    expect(you).toMatch(/class="[^"]*\btruncate\b[^"]*">Still on for Saturday\?<\/span>/)
    // Someone else's words stay inert folded too.
    expect(oldest).toContain('&lt;i&gt;Hike&lt;/i&gt; this weekend?')
    expect(oldest).not.toMatch(/<i>/)
    expect(oldest).not.toContain('I can drive.')
  })

  it('names a conversation by its people as the backend writes them, with its count', () => {
    const [row] = rowsOf(mail({ rows: [{ ...latest[0]!, sender: 'Mark Davies, me', count: 3 }] }))
    expect(row).toContain('<span class="truncate">Mark Davies, me</span>')
    expect(row).toContain('<span class="sr-only">3 messages.</span>')
  })

  it('keeps what was open and what was folded when the conversation is read again; a new message on top is open', () => {
    // As it opened: the newest read, then read, unread, read (places from the oldest: 3, 2, 1, 0).
    const folding = foldingAtOpen(hike.messages)
    expect([...folding].sort()).toEqual([0, 2])
    // The person opens the second one (place 2).
    const folded = toggleFold(folding, 2)
    const drawn = (messages: OpenEmail['messages']) =>
      messages.map((message, index) => [message.who, foldOf(folding, folded, placeOf(messages.length, index))])
    expect(drawn(hike.messages)).toEqual([
      ['Mark Davies', 'open'],
      ['You', 'opened'],
      ['Mark <b>Davies</b>', 'open'],
      ['Mark Davies', 'folded'],
    ])
    // Read again: every message now read, and one more on top.
    const again = [
      { who: 'Sarah Chen', when: 'Today, 10:02 AM', text: 'Can I come too?', unread: true },
      ...hike.messages.map((message) => ({ ...message, unread: false })),
    ]
    expect(drawn(again)).toEqual([
      ['Sarah Chen', 'open'],
      ['Mark Davies', 'open'],
      ['You', 'opened'],
      ['Mark <b>Davies</b>', 'open'],
      ['Mark Davies', 'folded'],
    ])
    // Folded again by the person, it stays folded when read again.
    expect(foldOf(folding, toggleFold(folded, 2), placeOf(again.length, 2))).toBe('folded')
  })

  it('keeps a single email as it was: one message, open, no button', () => {
    const drawn = messagesOf(mail({ open: { pos: 2, email: dinner } }))
    expect(drawn).toHaveLength(1)
    expect(drawn[0]).not.toContain('<button')
  })

  it("keeps someone else's text inert: no markup, link or image comes alive", () => {
    const html = mail({
      open: {
        pos: 1,
        email: {
          ref: mailRef('x'),
          subject: '<img src=x onerror=alert(1)>',
          messages: [
            {
              who: 'Mark <b>Davies</b>',
              when: 'Today',
              text: '<script>alert(1)</script> <a href="https://x.example">go</a> https://maps.example.com/t ![m](http://x.example/a.png)',
              unread: false,
            },
          ],
          drafts: [],
        },
      },
    })
    expect(html).not.toMatch(/<(script|a|img|b)[\s>]/)
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;')
    expect(html).toContain('&lt;img src=x onerror=alert(1)&gt;')
    expect(html).toContain('https://maps.example.com/t')
  })

  it('draws its rows with the focus ring inside, where the scrolling list cannot cut it', () => {
    expect(rowsOf(mail()).every((row) => row.includes('focus-visible:-outline-offset-2'))).toBe(true)
  })

  /** The markup inside the island's scrolling part, and the markup before it. */
  const parts = (html: string) => {
    const start = html.indexOf('class="island-scroll')
    return { pinned: html.slice(0, start), scrolled: html.slice(start) }
  }

  it('scrolls only the rows: the head, the search box and the tabs stay pinned above them', () => {
    const { pinned, scrolled } = parts(mail())
    expect(pinned).toContain('id="close-app"')
    expect(pinned).toContain('role="search"')
    expect(tabsOf(pinned)).toHaveLength(3)
    expect(rowsOf(pinned)).toEqual([])
    expect(rowsOf(scrolled)).toHaveLength(5)
  })

  it('scrolls only the messages of an open email: the way back and the subject stay pinned', () => {
    const open = { ...dinner, messages: [{ who: 'Sarah Chen', when: 'Yesterday', text: 'Free Thursday?', unread: false }] }
    const { pinned, scrolled } = parts(mail({ open: { pos: 2, email: open } }))
    expect(pinned).toContain('id="mail-back"')
    expect(pinned).toContain('Dinner next week?</h3>')
    expect(scrolled).toContain('Free Thursday?')
    expect(scrolled).not.toContain('</h3>')
  })

  it('keeps one side inset for the search box, the tabs, the rows and the open email', () => {
    const list = mail()
    expect(list).toMatch(/<form role="search" class="mx-5 [^"]*@max-\[32rem\]:mx-3\.5/)
    expect(list).toMatch(/class="island-tabs [^"]* px-5 [^"]*@max-\[32rem\]:px-3\.5/)
    expect(rowsOf(list).every((row) => / px-5 .*@max-\[32rem\]:px-3\.5/.test(row))).toBe(true)
    const open = mail({ open: { pos: 1, email: { ...dinner, messages: [], drafts: [] } } })
    expect(open).toMatch(/<h3 class="[^"]*\bpx-5 [^"]*@max-\[32rem\]:px-3\.5/)
    expect(open).toMatch(/class="island-scroll relative px-5 @max-\[32rem\]:px-3\.5"/)
  })

  it('marks each email of the list with its position, and none of an open email', () => {
    const marks = (html: string) => [...html.matchAll(/data-row="(\d+)"/g)].map((match) => match[1])
    expect(marks(mail())).toEqual(['1', '2', '3', '4', '5'])
    expect(marks(mail({ open: { pos: 1, email: dinner } }))).toEqual([])
  })

  it('closes a list stopped at 200 with one line that says how to find older ones', () => {
    const rows: MailRow[] = Array.from({ length: 200 }, (_, i) => ({
      ref: mailRef(`g${i}`),
      pos: i + 1,
      sender: 'Garden Weekly',
      subject: `What to plant this week, no. ${i + 1}`,
      when: 'Nov 9',
      count: 1,
      unread: false,
      starred: false,
      draft: false,
    }))
    const html = mail({ rows })
    const end = html.slice(html.lastIndexOf('</li>')).replace(/<[^>]+>/g, '')
    expect(end).toBe('That&#x27;s the first 200. Search to find older ones.')
    expect(mail({ rows, more: true })).toContain('Loading more…')
  })
})
