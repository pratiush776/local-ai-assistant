import { QueryClient, type InfiniteData } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { ApiError, type Api } from '../src/core/api'
import { LiveTurns } from '../src/core/live'
import { Looks } from '../src/core/looks'
import type { AppInfo, Items, OpenEmail, Part, Ref, Row, Show, ShowClosed, ShownPart, Thread } from '../src/core/types'
import {
  addHandLine,
  assistantChanged,
  chatDeleted,
  gmailSignedOut,
  invalidateRefs,
  itemQuery,
  itemsQuery,
  LIST_REFRESH_MS,
  readFailed,
  rowsOf,
  showLive,
  threadQuery,
  waitingQuery,
} from '../src/services'
import { asked, reminder, text } from './helpers'

const api = {} as Api

const APPS = [
  { app: 'mail', kind: 'mail', kinds: ['mail'] },
  { app: 'reminders', kind: 'reminder', kinds: ['reminder'] },
  { app: 'calendar', kind: 'event', kinds: ['event'] },
  { app: 'clock', kind: 'reminder', kinds: ['reminder'] },
  { app: 'knowledge', kind: 'memory', kinds: ['memory', 'person', 'file'] },
] as AppInfo[]

const page = (what: string): InfiniteData<Items> => ({ pages: [{ rows: [], next: null, what }], pageParams: [null] })

/** A page's store holding a list of each app and one email. */
function kept() {
  const queryClient = new QueryClient()
  const keys = {
    mail: itemsQuery(api, 'mail', { tab: 'all' }).queryKey,
    reminders: itemsQuery(api, 'reminders', { tab: 'today' }).queryKey,
    calendar: itemsQuery(api, 'calendar', { tab: 'today' }).queryKey,
    clock: itemsQuery(api, 'clock', { tab: null }).queryKey,
    email: itemQuery(api, 'mail', 'm1').queryKey,
  }
  for (const key of Object.values(keys)) queryClient.setQueryData(key, page('kept'))
  const stale = (key: readonly unknown[]) => queryClient.getQueryState(key)?.isInvalidated
  return { queryClient, keys, stale }
}

describe('the lists the page keeps', () => {
  it('are read again every 5 minutes and when the window takes the focus; a refusal is not asked again', () => {
    const options = itemsQuery(api, 'mail', { tab: 'unread' })
    expect(LIST_REFRESH_MS).toBe(300_000)
    expect(options.refetchInterval).toBe(LIST_REFRESH_MS)
    expect(options.refetchOnWindowFocus).toBe(true)
    expect(options.queryKey).toEqual(['items', 'mail', { tab: 'unread' }])
    const retry = options.retry as (count: number, error: Error) => boolean
    expect(retry(0, new ApiError(409, 'refused', 'not_connected'))).toBe(false)
    expect(retry(0, new ApiError(502, 'unreachable', 'unreachable'))).toBe(true)
  })

  it('are, for a search, not read again on focus nor every 5 minutes: each read goes to Gmail', () => {
    const options = itemsQuery(api, 'mail', { q: 'invoice' })
    expect(options.refetchInterval).toBe(false)
    expect(options.refetchOnWindowFocus).toBe(false)
  })

  it('hold an item once, where it came first, when two batches overlap', () => {
    const row = (id: string, pos: number) => ({ ref: { kind: 'mail', id }, pos }) as Items['rows'][number]
    const data: InfiniteData<Items> = {
      pages: [
        { rows: [row('a', 1), row('b', 2)], next: 'more', what: 'all' },
        { rows: [row('b', 3), row('c', 4)], next: null, what: 'all' },
      ],
      pageParams: [null, 'more'],
    }
    expect(rowsOf(data).map((each) => [each.ref.id, each.pos])).toEqual([['a', 1], ['b', 2], ['c', 4]])
  })

  it('stop asking for the next batch at 200 rows', () => {
    const options = itemsQuery(api, 'mail', { tab: 'all' })
    const batch = (rows: number): Items => ({ rows: Array.from({ length: rows }) as Items['rows'], next: 'more', what: 'all' })
    const next = options.getNextPageParam as (last: Items, pages: Items[]) => string | null
    expect(next(batch(25), [batch(25)])).toBe('more')
    expect(next(batch(25), Array.from({ length: 8 }, () => batch(25)))).toBeNull()
  })

  it('are read again when a change names their items: every list of an app of that kind, and the item itself', async () => {
    const { queryClient, keys, stale } = kept()
    await invalidateRefs(queryClient, APPS, [{ kind: 'reminder', id: 'reminder-42' }])
    // Reminders and the Clock list reminders; Mail and Calendar are left alone.
    expect([stale(keys.reminders), stale(keys.clock)]).toEqual([true, true])
    expect([stale(keys.mail), stale(keys.calendar), stale(keys.email)]).toEqual([false, false, false])
    await invalidateRefs(queryClient, APPS, [{ kind: 'mail', id: 'm1' }])
    expect([stale(keys.mail), stale(keys.email)]).toEqual([true, true])
  })

  it("let go of the rows the assistant changed from a list it showed, the others keeping the assistant's numbers", async () => {
    const { queryClient, keys, stale } = kept()
    const looks = new Looks()
    const listener = vi.fn()
    const email = (id: string, pos: number) => ({ ref: { kind: 'mail', id }, pos }) as Row
    const rows = [email('m1', 1), email('m2', 2), email('m3', 3)]
    const list = { id: 's1', app: 'mail' as const, what: null, rows, next: null, open: null }
    const tab = { app: 'mail' as const, list: { tab: 'all' }, open: null }
    looks.set('a', { app: 'mail', list: { shown: list }, open: null })
    looks.set('b', tab)
    looks.subscribe(listener)
    await assistantChanged(queryClient, APPS, looks, [{ kind: 'mail', id: 'm2' }])
    const left = looks.get('a')?.list as { shown: { rows: Row[] } }
    expect(left.shown.rows.map((row) => [row.ref.id, row.pos])).toEqual([['m1', 1], ['m3', 3]])
    expect(looks.get('b')).toBe(tab)
    expect(listener).toHaveBeenCalledTimes(1)
    expect(stale(keys.mail)).toBe(true)
    // A change to none of its rows leaves the list as it is.
    await assistantChanged(queryClient, APPS, looks, [{ kind: 'reminder', id: 'reminder-m1' }])
    expect(listener).toHaveBeenCalledTimes(1)
  })

  it('are all read again on a change while the apps are not known', async () => {
    const { queryClient, keys, stale } = kept()
    await invalidateRefs(queryClient, undefined, [{ kind: 'event', id: 'event-1' }])
    expect([stale(keys.mail), stale(keys.reminders), stale(keys.calendar), stale(keys.clock)]).toEqual([true, true, true, true])
  })
})

describe("Mail's rows and emails", () => {
  const mailRow = {
    ref: { kind: 'mail' as const, id: 'm1' },
    pos: 1,
    sender: 'Mara',
    subject: 'Hike',
    when: '9:27 AM',
    count: 1,
    unread: true,
    starred: false,
    draft: false,
  }
  const reminderRow = {
    ref: { kind: 'reminder' as const, id: '42' },
    pos: 1,
    text: 'Call the bank',
    when: 'Today',
    done: false,
    overdue: false,
    note: null,
  }
  /** A list the assistant showed, as a chat records it. */
  const shown = (app: 'mail' | 'reminders', rows: Row[], open: Ref | null = null): ShownPart => ({
    type: 'shown',
    show: { id: `s-${app}`, app, what: { tab: null, q: null, label: `${app} shown` }, rows, next: null, open },
    count: rows.length,
  })
  const question = asked(reminder('r1'))

  /** A live turn, waiting on its question, holding `parts` before it. */
  function liveWith(parts: Part[]): LiveTurns {
    const api = { answer: async () => new Response(new ReadableStream()) } as unknown as Api
    const live = new LiveTurns(api, {
      turnStarted() {},
      turnEnded: async () => 0,
      unreachable() {},
      shown() {},
      changed() {}, undone() {},
    })
    void live.answer('t2', 'r1', 'no', 0, { user: 'hi', user_attachments: [], parts: [...parts, question], jobs: [], steps: [] })
    return live
  }

  it('leave the page on a Gmail sign-out: kept lists and emails, every Mail island, and the lists Splash showed', async () => {
    const { queryClient, keys } = kept()
    const looks = new Looks()
    looks.set('a', { app: 'mail', list: { tab: 'unread' }, open: { ref: { kind: 'mail', id: 'm1' }, pos: 1 } })
    looks.set('b', {
      app: 'mail',
      list: { shown: { id: 's1', app: 'mail', what: null, rows: [mailRow], next: null, open: null } },
      open: null,
    })
    const reminders = { app: 'reminders' as const, list: { tab: 'today' }, open: null }
    looks.set('c', reminders)
    const starred = { app: 'mail' as const, list: { tab: 'starred' }, open: null }
    looks.set('d', starred)
    const chatKey = threadQuery(api, 't1').queryKey
    const recorded = [text('Here.'), shown('mail', [mailRow], mailRow.ref), shown('reminders', [reminderRow])]
    queryClient.setQueryData(chatKey, { thread_id: 't1', turns: [{ turn_id: 'u1', parts: recorded }] } as unknown as Thread)
    const live = liveWith([shown('mail', [mailRow])])

    await gmailSignedOut(queryClient, looks, live)
    expect(queryClient.getQueryData(keys.mail)).toBeUndefined()
    expect(queryClient.getQueryData(keys.email)).toBeUndefined()
    expect(queryClient.getQueryData(keys.reminders)).toEqual(page('kept'))
    // Every island showing Mail is closed; the others stay as they were.
    expect([looks.get('a'), looks.get('b'), looks.get('d')]).toEqual([null, null, null])
    expect(looks.get('c')).toBe(reminders)
    // A list of emails shown keeps its words and holds no email; one of reminders is kept.
    const parts = queryClient.getQueryData<Thread>(chatKey)?.turns[0]?.parts
    expect(parts).toEqual([text('Here.'), { ...shown('mail', [], null), count: 1 }, recorded[2]])
    expect(live.get('t2')?.turn.parts).toEqual([{ ...shown('mail', []), count: 1 }, question])
  })

  it('leave the page when a mail read answers not_connected, and only then; a Mail island on a tab stays to say so', async () => {
    const { queryClient, keys } = kept()
    const looks = new Looks()
    const starred = { app: 'mail' as const, list: { tab: 'starred' }, open: null }
    looks.set('a', { app: 'mail', list: { tab: 'unread' }, open: { ref: { kind: 'mail', id: 'm1' }, pos: 1 } })
    looks.set('d', starred)
    const chatKey = threadQuery(api, 't1').queryKey
    const turns = [{ turn_id: 'u1', parts: [shown('mail', [mailRow])] }]
    queryClient.setQueryData(chatKey, { thread_id: 't1', turns } as unknown as Thread)
    const live = liveWith([shown('mail', [mailRow])])
    readFailed(queryClient, looks, live, new ApiError(502, 'unreachable', 'unreachable'), keys.mail)
    readFailed(queryClient, looks, live, new ApiError(409, 'refused', 'not_connected'), keys.reminders)
    expect(queryClient.getQueryData(keys.mail)).toEqual(page('kept'))
    expect(looks.get('a')).not.toBeNull()
    readFailed(queryClient, looks, live, new ApiError(409, 'refused', 'not_connected'), keys.mail)
    await vi.waitFor(() => expect(queryClient.getQueryData(keys.email)).toBeUndefined())
    expect(queryClient.getQueryData(keys.mail)).toBeUndefined()
    expect(queryClient.getQueryData(keys.reminders)).toEqual(page('kept'))
    // The island with an email open closes; the one on a tab stays, its rows gone with the store's.
    expect(looks.get('a')).toBeNull()
    expect(looks.get('d')).toBe(starred)
    expect(queryClient.getQueryData<Thread>(chatKey)?.turns[0]?.parts).toEqual([{ ...shown('mail', []), count: 1 }])
    expect(live.get('t2')?.turn.parts).toEqual([{ ...shown('mail', []), count: 1 }, question])
  })
})

describe('a show', () => {
  const open: OpenEmail = { ref: { kind: 'mail', id: 'm2' }, subject: 'Your order has shipped', messages: [], drafts: [] }
  const show: Show = {
    id: 's_9d42',
    app: 'mail',
    what: { tab: 'unread', q: null, label: 'unread emails' },
    rows: [
      { ref: { kind: 'mail', id: 'm1' }, pos: 1, sender: 'Mara', subject: 'Hike', when: '9:27 AM', count: 1, unread: true, starred: false, draft: false },
      { ref: { kind: 'mail', id: 'm2' }, pos: 2, sender: 'Northwind', subject: 'Shipped', when: 'Yesterday', count: 1, unread: true, starred: true, draft: false },
    ],
    next: null,
    open,
  }

  it('is drawn in the island when it arrives live for the chat in view, its list and email kept', () => {
    const queryClient = new QueryClient()
    const looks = new Looks()
    looks.enter('t')
    expect(showLive(queryClient, api, looks, 't', show, true)).toBe(true)
    expect(looks.get('t')).toEqual({ app: 'mail', list: { tab: 'unread' }, open: { ref: open.ref, pos: 2 } })
    expect(queryClient.getQueryData(itemQuery(api, 'mail', 'm2').queryKey)).toEqual(open)
    const list = queryClient.getQueryData(itemsQuery(api, 'mail', { tab: 'unread' }).queryKey)
    expect(list?.pages[0]?.rows).toEqual(show.rows)
  })

  it('takes the place of the rows the page kept of its tab, so the island holds the rows the answer numbers', () => {
    const queryClient = new QueryClient()
    const looks = new Looks()
    looks.enter('t')
    const key = itemsQuery(api, 'mail', { tab: 'unread' }).queryKey
    queryClient.setQueryData(key, {
      pages: [page('old'), page('old')].map((each) => each.pages[0]),
      pageParams: [null, 'more'],
    })
    showLive(queryClient, api, looks, 't', show, true)
    expect(queryClient.getQueryData(key)).toEqual({
      pages: [{ rows: show.rows, next: null, what: 'unread emails' }],
      pageParams: [null],
    })
  })

  it('is not drawn for a chat not in view, nor when it is history (a joined turn): only offered', () => {
    const queryClient = new QueryClient()
    const looks = new Looks()
    looks.enter('other')
    expect(showLive(queryClient, api, looks, 't', show, true)).toBe(false)
    looks.enter('t')
    expect(showLive(queryClient, api, looks, 't', show, false)).toBe(false)
    expect(looks.get('t')).toBeNull()
    expect(queryClient.getQueryData(itemQuery(api, 'mail', 'm2').queryKey)).toBeUndefined()
  })

  const closed: ShowClosed = { app: null, open: null }

  it('closes the island when the assistant closed the app, live for the chat in view only', () => {
    const queryClient = new QueryClient()
    const looks = new Looks()
    const onMail = { app: 'mail' as const, list: { tab: 'unread' }, open: null }
    looks.set('t', onMail)
    looks.enter('other')
    expect(showLive(queryClient, api, looks, 't', closed, true)).toBe(false)
    looks.enter('t')
    expect(showLive(queryClient, api, looks, 't', closed, false)).toBe(false)
    expect(looks.get('t')).toBe(onMail)
    expect(showLive(queryClient, api, looks, 't', closed, true)).toBe(true)
    expect(looks.get('t')).toBeNull()
  })

  /** An island on the Unread tab with the email at position 2 open, the page holding `held` of that tab. */
  function emailOpen(held: Row[]) {
    const queryClient = new QueryClient()
    const looks = new Looks()
    looks.enter('t')
    const key = itemsQuery(api, 'mail', { tab: 'unread' }).queryKey
    const kept = { pages: [{ rows: held, next: 'more', what: 'unread emails' }], pageParams: [null] }
    queryClient.setQueryData(key, kept)
    looks.set('t', { app: 'mail', list: { tab: 'unread' }, open: { ref: open.ref, pos: 2 } })
    return { queryClient, looks, key, kept }
  }

  it('goes back to the list the email is on, keeping the rows the page holds', () => {
    // the page sends no rows while an email is open: a back may carry none
    for (const rows of [[], show.rows]) {
      const { queryClient, looks, key, kept } = emailOpen([...show.rows, { ...show.rows[0], ref: { kind: 'mail', id: 'm3' }, pos: 3 }])
      expect(showLive(queryClient, api, looks, 't', { ...show, rows, open: null }, true)).toBe(true)
      expect(looks.get('t')).toEqual({ app: 'mail', list: { tab: 'unread' }, open: null })
      expect(queryClient.getQueryData(key)).toBe(kept)
    }
  })

  it('reads the rows of a back again when they differ from the ones the page holds', () => {
    const { queryClient, looks, key } = emailOpen([show.rows[1], { ...show.rows[0], pos: 2 }])
    showLive(queryClient, api, looks, 't', { ...show, open: null }, true)
    expect(looks.get('t')).toEqual({ app: 'mail', list: { tab: 'unread' }, open: null })
    expect(queryClient.getQueryData(key)).toEqual({
      pages: [{ rows: show.rows, next: null, what: 'unread emails' }],
      pageParams: [null],
    })
  })

  it('goes back on a list the assistant showed, keeping that list whole', () => {
    const queryClient = new QueryClient()
    const looks = new Looks()
    looks.enter('t')
    const made = { ...show, id: 's_1', what: { tab: null, q: null, label: 'emails from Mara' }, open: null }
    looks.set('t', { app: 'mail', list: { shown: made }, open: { ref: open.ref, pos: 2 } })
    // each show of it has an id of its own
    showLive(queryClient, api, looks, 't', { ...made, id: 's_2', rows: [] }, true)
    expect(looks.get('t')).toEqual({ app: 'mail', list: { shown: made }, open: null })
  })
})

describe('a chat deleted', () => {
  it('leaves nothing of it on the page, its island closed, and the waiting questions are read again', () => {
    const queryClient = new QueryClient()
    const looks = new Looks()
    const chatKey = threadQuery(api, 't').queryKey
    queryClient.setQueryData(chatKey, { thread_id: 't', turns: [] } as unknown as Thread)
    queryClient.setQueryData(waitingQuery(api).queryKey, [])
    const other = { app: 'reminders' as const, list: { tab: 'today' }, open: null }
    looks.set('t', { app: 'mail', list: { tab: 'all' }, open: null })
    looks.set('u', other)
    chatDeleted(queryClient, api, looks, 't')
    expect(queryClient.getQueryData(chatKey)).toBeUndefined()
    expect(looks.get('t')).toBeNull()
    expect(looks.get('u')).toBe(other)
    expect(queryClient.getQueryState(waitingQuery(api).queryKey)?.isInvalidated).toBe(true)
  })
})

describe('a change made by hand', () => {
  it('draws its quiet line in the chat in view at once, as the last part of its latest turn', () => {
    const queryClient = new QueryClient()
    const key = threadQuery(api, 't').queryKey
    const turn = { turn_id: 'u1', user: 'hi', user_attachments: [], parts: [{ type: 'text', text: 'Hello.' }], jobs: [] }
    queryClient.setQueryData(key, { id: 't', turns: [turn] } as unknown as Thread)
    const refs = [{ kind: 'reminder', id: 'reminder-42' }]
    addHandLine(queryClient, api, 't', 'You marked "Call the bank" done.', refs)
    expect(queryClient.getQueryData<Thread>(key)?.turns[0]?.parts).toEqual([
      { type: 'text', text: 'Hello.' },
      { type: 'hand', line: 'You marked "Call the bank" done.', refs },
    ])
  })
})
