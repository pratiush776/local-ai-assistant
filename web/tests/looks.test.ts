import { describe, expect, it, vi } from 'vitest'
import {
  listName,
  listQuery,
  lookOfShow,
  Looks,
  MOST_ROWS,
  NEW_CHAT,
  openLook,
  screenOf,
  type Look,
} from '../src/core/looks'
import type { AppInfo, MailRow, ShownList } from '../src/core/types'

const MAIL: AppInfo = {
  app: 'mail',
  title: 'Mail',
  kind: 'mail',
  kinds: ['mail'],
  search: true,
  open: true,
  actions: [],
  tabs: [
    { id: 'all', label: 'All' },
    { id: 'unread', label: 'Unread' },
  ],
}
const CLOCK: AppInfo = { app: 'clock', title: 'Clock', kind: 'reminder', kinds: ['reminder'], search: false, open: false, actions: [], tabs: [] }

/** `count` emails, at positions from `from`. */
const emails = (count: number, from = 1): MailRow[] =>
  Array.from({ length: count }, (_, i) => ({
    ref: { kind: 'mail', id: `m${from + i}` },
    pos: from + i,
    sender: 'Mara Quinn',
    subject: `Note ${from + i}`,
    when: '9:27 AM',
    count: 1,
    unread: false,
    starred: false,
    draft: false,
  }))

const northwind: ShownList = {
  id: 's_9d41',
  app: 'mail',
  what: { tab: null, q: null, label: 'emails from Northwind Books' },
  rows: emails(2),
  next: null,
  open: null,
}

describe("the island's state, the page's own", () => {
  it('opens an app with no chat: the new-chat screen has an island of its own, at the first tab', () => {
    const looks = new Looks()
    const listener = vi.fn()
    looks.subscribe(listener)
    const look = openLook('mail', MAIL)
    looks.set(NEW_CHAT, look)
    expect(look).toEqual({ app: 'mail', list: { tab: 'all' }, open: null })
    expect(looks.get(NEW_CHAT)).toBe(look)
    expect(listener).toHaveBeenCalledTimes(1)
    // Before the apps are read, its first tab is the backend's to say.
    expect(openLook('mail', undefined).list).toEqual({ tab: null })
    expect(listQuery(openLook('mail', undefined), MAIL)).toEqual({ tab: 'all' })
    expect(listQuery(openLook('clock', CLOCK), CLOCK)).toEqual({ tab: null })
  })

  it('keeps each chat its own last look, so coming back restores it; closing forgets it', () => {
    const looks = new Looks()
    const there: Look = { app: 'mail', list: { q: 'hike' }, open: { ref: { kind: 'mail', id: 'm2' }, pos: 2 } }
    looks.set('a', there)
    looks.set('b', openLook('reminders', undefined))
    looks.enter('b')
    looks.leave('b')
    looks.enter('a')
    expect(looks.get('a')).toBe(there)
    expect(looks.inView()).toBe('a')
    looks.set('a', null)
    expect(looks.get('a')).toBeNull()
    expect(looks.get('b')?.app).toBe('reminders')
  })

  it("moves the new-chat screen's island into the chat its first message made", () => {
    const looks = new Looks()
    const look = openLook('calendar', undefined)
    looks.set(NEW_CHAT, look)
    looks.move(NEW_CHAT, 'c1')
    expect(looks.get(NEW_CHAT)).toBeNull()
    expect(looks.get('c1')).toBe(look)
  })

  it('names a list by its app and its tab, search words or shown list; an email opened is the same list', () => {
    const all: Look = { app: 'mail', list: { tab: 'all' }, open: null }
    expect(listName(all)).toBe('mail|tab:all')
    expect(listName({ ...all, open: { ref: { kind: 'mail', id: 'm1' }, pos: 1 } })).toBe(listName(all))
    expect(listName({ ...all, list: { q: 'hike' } })).toBe('mail|q:hike')
    expect(listName({ ...all, list: { shown: northwind } })).toBe('mail|shown:s_9d41')
    expect(listName({ ...all, app: 'reminders' })).not.toBe(listName(all))
  })

  it('draws what the assistant showed as its tab or search when it is one, else as the list itself', () => {
    const unread = lookOfShow({ ...northwind, what: { tab: 'unread', q: null, label: 'unread emails' }, open: { kind: 'mail', id: 'm2' } })
    expect(unread).toEqual({ app: 'mail', list: { tab: 'unread' }, open: { ref: { kind: 'mail', id: 'm2' }, pos: 2 } })
    expect(lookOfShow({ ...northwind, what: { tab: null, q: 'hike', label: 'hike' } }).list).toEqual({ q: 'hike' })
    expect(lookOfShow(northwind).list).toEqual({ shown: northwind })
    // An item opened with no list: no position.
    const alone = lookOfShow({ ...northwind, what: null, rows: [], open: { kind: 'mail', id: 'm9' } })
    expect(alone.open).toEqual({ ref: { kind: 'mail', id: 'm9' }, pos: null })
  })
})

describe('what is on the screen, said with a message', () => {
  const unread: Look = { app: 'mail', list: { tab: 'unread' }, open: null }

  it('is the app, its list, and the rows in sight by ref and list position, in order', () => {
    const rows = emails(40)
    expect(screenOf(unread, MAIL, rows, [28, 26, 27])).toEqual({
      app: 'mail',
      what: { tab: 'unread' },
      rows: [26, 27, 28].map((pos) => ({ ref: { kind: 'mail', id: `m${pos}` }, pos })),
      open: null,
    })
  })

  it(`says at most ${MOST_ROWS} rows`, () => {
    const seen = Array.from({ length: 30 }, (_, i) => i + 1)
    const said = screenOf(unread, MAIL, emails(30), seen)
    expect(said.rows).toHaveLength(20)
    expect(said.rows.at(-1)?.pos).toBe(20)
  })

  it('names a search by its words, a shown list by its id, the Clock by no tab, and the item open by its ref', () => {
    expect(screenOf({ ...unread, list: { q: 'hike' } }, MAIL, [], []).what).toEqual({ q: 'hike' })
    const shown = screenOf({ ...unread, list: { shown: northwind } }, MAIL, northwind.rows, [1, 2])
    expect(shown.what).toEqual({ shown: 's_9d41' })
    expect(shown.rows.map((row) => row.pos)).toEqual([1, 2])
    expect(screenOf(openLook('clock', CLOCK), CLOCK, [], []).what).toEqual({ tab: null })
    // A tab not chosen yet is the app's first.
    expect(screenOf({ ...unread, list: { tab: null } }, MAIL, [], []).what).toEqual({ tab: 'all' })
    const open = screenOf({ ...unread, open: { ref: { kind: 'mail', id: 'm2' }, pos: 2 } }, MAIL, [], [])
    expect(open.open).toEqual({ kind: 'mail', id: 'm2' })
    expect(open.rows).toEqual([])
  })
})
