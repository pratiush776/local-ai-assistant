import { QueryClient, type InfiniteData } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { ApiError, type Api } from '../src/core/api'
import { Looks } from '../src/core/looks'
import type { AppInfo, Items, OpenEmail, Show, Thread } from '../src/core/types'
import {
  addHandLine,
  forgetMail,
  invalidateRefs,
  itemQuery,
  itemsQuery,
  LIST_REFRESH_MS,
  readFailed,
  showLive,
  threadQuery,
} from '../src/services'

const api = {} as Api

const APPS = [
  { app: 'mail', kind: 'mail' },
  { app: 'reminders', kind: 'reminder' },
  { app: 'calendar', kind: 'event' },
  { app: 'clock', kind: 'reminder' },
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

  it('stop asking for the next batch at 200 rows', () => {
    const options = itemsQuery(api, 'mail', { tab: 'all' })
    const batch = (rows: number): Items => ({ rows: Array.from({ length: rows }) as Items['rows'], next: 'more', what: 'all' })
    const next = options.getNextPageParam as (last: Items, pages: Items[]) => string | null
    expect(next(batch(25), [batch(25)])).toBe('more')
    expect(next(batch(25), Array.from({ length: 8 }, () => batch(25)))).toBeNull()
  })

  it('are read again when a change names their items: every list of an app of that kind, and the item itself', async () => {
    const { queryClient, keys, stale } = kept()
    await invalidateRefs(queryClient, APPS, [{ kind: 'reminder', id: '42' }])
    // Reminders and the Clock list reminders; Mail and Calendar are left alone.
    expect([stale(keys.reminders), stale(keys.clock)]).toEqual([true, true])
    expect([stale(keys.mail), stale(keys.calendar), stale(keys.email)]).toEqual([false, false, false])
    await invalidateRefs(queryClient, APPS, [{ kind: 'mail', id: 'm1' }])
    expect([stale(keys.mail), stale(keys.email)]).toEqual([true, true])
  })

  it('are all read again on a change while the apps are not known', async () => {
    const { queryClient, keys, stale } = kept()
    await invalidateRefs(queryClient, undefined, [{ kind: 'event', id: '1' }])
    expect([stale(keys.mail), stale(keys.reminders), stale(keys.calendar), stale(keys.clock)]).toEqual([true, true, true, true])
  })
})

describe("Mail's rows and emails", () => {
  it('leave the page on a Gmail sign-out, and no island keeps an email open or a list of them', async () => {
    const { queryClient, keys } = kept()
    const looks = new Looks()
    looks.set('a', { app: 'mail', list: { tab: 'unread' }, open: { ref: { kind: 'mail', id: 'm1' }, pos: 1 } })
    looks.set('b', {
      app: 'mail',
      list: { shown: { id: 's1', app: 'mail', what: null, rows: [], next: null, open: null } },
      open: null,
    })
    const reminders = { app: 'reminders' as const, list: { tab: 'today' }, open: null }
    looks.set('c', reminders)
    await forgetMail(queryClient, looks)
    expect(queryClient.getQueryData(keys.mail)).toBeUndefined()
    expect(queryClient.getQueryData(keys.email)).toBeUndefined()
    expect(queryClient.getQueryData(keys.reminders)).toEqual(page('kept'))
    expect(looks.get('a')).toEqual({ app: 'mail', list: { tab: 'unread' }, open: null })
    expect(looks.get('b')).toEqual({ app: 'mail', list: { tab: null }, open: null })
    expect(looks.get('c')).toBe(reminders)
  })

  it('leave the page when a mail read answers not_connected, and only then', async () => {
    const { queryClient, keys } = kept()
    const looks = new Looks()
    readFailed(queryClient, looks, new ApiError(502, 'unreachable', 'unreachable'), keys.mail)
    readFailed(queryClient, looks, new ApiError(409, 'refused', 'not_connected'), keys.reminders)
    expect(queryClient.getQueryData(keys.mail)).toEqual(page('kept'))
    readFailed(queryClient, looks, new ApiError(409, 'refused', 'not_connected'), keys.mail)
    await vi.waitFor(() => expect(queryClient.getQueryData(keys.email)).toBeUndefined())
    expect(queryClient.getQueryData(keys.mail)).toBeUndefined()
    expect(queryClient.getQueryData(keys.reminders)).toEqual(page('kept'))
  })
})

describe('a show', () => {
  const open: OpenEmail = { ref: { kind: 'mail', id: 'm2' }, subject: 'Your order has shipped', messages: [] }
  const show: Show = {
    id: 's_9d42',
    app: 'mail',
    what: { tab: 'unread', q: null, label: 'unread emails' },
    rows: [
      { ref: { kind: 'mail', id: 'm1' }, pos: 1, sender: 'Mara', subject: 'Hike', when: '9:27 AM', unread: true, starred: false },
      { ref: { kind: 'mail', id: 'm2' }, pos: 2, sender: 'Northwind', subject: 'Shipped', when: 'Yesterday', unread: true, starred: true },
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
})

describe('a change made by hand', () => {
  it('draws its quiet line in the chat in view at once, as the last part of its latest turn', () => {
    const queryClient = new QueryClient()
    const key = threadQuery(api, 't').queryKey
    const turn = { turn_id: 'u1', user: 'hi', user_attachments: [], parts: [{ type: 'text', text: 'Hello.' }], jobs: [] }
    queryClient.setQueryData(key, { id: 't', turns: [turn] } as unknown as Thread)
    const refs = [{ kind: 'reminder', id: '42' }]
    addHandLine(queryClient, api, 't', 'You marked "Call the bank" done.', refs)
    expect(queryClient.getQueryData<Thread>(key)?.turns[0]?.parts).toEqual([
      { type: 'text', text: 'Hello.' },
      { type: 'hand', line: 'You marked "Call the bank" done.', refs },
    ])
  })
})
