import { QueryClient } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import type { Api, ListQuery } from '../src/core/api'
import type { Free } from '../src/core/handsfree'
import { LiveTurns } from '../src/core/live'
import { Looks, type Look } from '../src/core/looks'
import { PROFILE } from '../src/core/meeting'
import type { AppId, AppInfo, Part, Ref, Row } from '../src/core/types'
import { closesWithTalk, savedLive } from '../src/services'
import type { LiveTurn } from '../src/core/turn'
import { asked, made, reminder, sse, streamOf, text } from './helpers'

/** What each tab of each app lists, after the change. */
const LISTS: Record<string, Ref[]> = {
  'calendar/today': [{ kind: 'event', id: 'event-e1' }],
  'calendar/tomorrow': [{ kind: 'event', id: 'event-e2' }, { kind: 'event', id: 'event-e3' }],
  'calendar/week': [{ kind: 'event', id: 'event-e2' }, { kind: 'event', id: 'event-e4' }],
  'reminders/today': [],
  'reminders/later': [{ kind: 'reminder', id: 'reminder-42' }],
  'knowledge/people': [{ kind: 'person', id: 'p1' }],
  'knowledge/memories': [{ kind: 'memory', id: 'n1' }],
  'mail/drafts': [{ kind: 'draft', id: 'd1' }, { kind: 'draft', id: 'd2' }],
}
const APPS = ['calendar', 'reminders', 'knowledge', 'mail'].map((app) => ({
  app,
  tabs: Object.keys(LISTS).filter((key) => key.startsWith(app)).map((key) => ({ id: key.split('/')[1], label: '' })),
})) as unknown as AppInfo[]

/**
 * The chat `t` in view, its spoken question answered yes (or as the arguments say) and the
 * change made; `changed` tells the page of it.
 */
async function answered({ voice = true, answer = 'yes', outcome = 'done' }: { voice?: boolean; answer?: 'yes' | 'no'; outcome?: string } = {}) {
  let read: () => void = () => {}
  const reading = { gate: Promise.resolve() }
  const api = {
    apps: async () => APPS,
    items: async (app: AppId, ask: ListQuery) => {
      await reading.gate
      const rows = (LISTS[`${app}/${(ask as { tab: string }).tab}`] ?? []).map((ref, at) => ({ ref, pos: at + 1 }) as Row)
      return { rows, next: null, what: '' }
    },
    answer: async () =>
      new Response(streamOf([sse(1, 'turn', { thread_id: 't' }), sse(2, 'outcome', { request_id: 'r1', outcome })], { breakAtEnd: true })),
    events: () => new Promise<Response>(() => {}),
  } as unknown as Api
  const looks = new Looks()
  looks.enter('t')
  const live = new LiveTurns(api, {
    turnStarted() {}, turnEnded: async () => 0, unreachable() {}, shown() {}, changed() {}, undone() {},
  })
  const turn = { user: 'hi', voice_input: voice, user_attachments: [], parts: [asked(reminder('r1'))], jobs: [], steps: [] }
  await live.answer('t', 'r1', answer, 0, turn)
  await vi.waitFor(() => expect(live.get('t')?.turn.parts[0]).toMatchObject({ outcome }))
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const changed = (ref: Ref, { threadId = 't', isLive = true, parts }: { threadId?: string; isLive?: boolean; parts?: Part[] } = {}) => {
    const left: LiveTurn = live.get('t')!.turn
    return savedLive(queryClient, api, looks, threadId, [ref], isLive, parts ? { ...left, parts } : left)
  }
  /** Holds the lists' reading until the returned function is called. */
  const hold = () => {
    reading.gate = new Promise<void>((resolve) => { read = resolve })
    return () => read()
  }
  return { looks, changed, hold, queryClient }
}

const REMINDER: Ref = { kind: 'reminder', id: 'reminder-42' }

describe('what a spoken turn saved', () => {
  it.each<[Ref, Look]>([
    [{ kind: 'event', id: 'event-e2' }, { app: 'calendar', list: { tab: 'tomorrow' }, open: null, lit: { kind: 'event', id: 'event-e2' } }],
    [{ kind: 'event', id: 'event-e4' }, { app: 'calendar', list: { tab: 'week' }, open: null, lit: { kind: 'event', id: 'event-e4' } }],
    [REMINDER, { app: 'reminders', list: { tab: 'later' }, open: null, lit: REMINDER }],
    [{ kind: 'person', id: 'p1' }, { app: 'knowledge', list: { tab: 'people' }, open: null, lit: { kind: 'person', id: 'p1' } }],
    [{ kind: 'memory', id: 'n1' }, { app: 'knowledge', list: { tab: 'memories' }, open: null, lit: { kind: 'memory', id: 'n1' } }],
    [{ kind: 'draft', id: 'd2' }, { app: 'mail', list: { tab: 'drafts' }, open: { ref: { kind: 'draft', id: 'd2' }, pos: 2 } }],
  ])('opens where it lives: %o', async (ref, look) => {
    const { looks, changed } = await answered()
    expect(await changed(ref)).toBe(true)
    expect(looks.get('t')).toEqual(look)
  })

  it.each([['talking', 't', true], ['done', 't', false], ['talking', 'other', false]])(
    'after a typed yes opens only in the open first meeting: %s in %s', async (state, thread_id, opens) => {
      const { changed, queryClient } = await answered({ voice: false })
      queryClient.setQueryData(PROFILE, { name: '', meeting: { state, thread_id } })
      expect(await changed(REMINDER)).toBe(opens)
    },
  )

  it('opens on its app when that is the one open, and never over another', async () => {
    const { looks, changed } = await answered()
    const calendar: Look = { app: 'calendar', list: { tab: 'today' }, open: null }
    looks.set('t', calendar)
    expect(await changed(REMINDER)).toBe(false)
    expect(looks.get('t')).toBe(calendar)
    expect(await changed({ kind: 'event', id: 'event-e3' })).toBe(true)
    expect(looks.get('t')?.list).toEqual({ tab: 'tomorrow' })
  })

  it('opens in place of an app that opened by itself, until that one is touched', async () => {
    const { looks, changed } = await answered()
    await changed(REMINDER)
    expect(await changed({ kind: 'event', id: 'event-e3' })).toBe(true)
    expect(looks.get('t')?.app).toBe('calendar')
    looks.keep('t')
    expect(await changed(REMINDER)).toBe(false)
    expect(looks.get('t')?.app).toBe('calendar')
  })

  it('opens over no app opened while its list was read, and not while one is chosen', async () => {
    const { looks, changed, hold } = await answered()
    const read = hold()
    const opening = changed(REMINDER)
    const mail: Look = { app: 'mail', list: { tab: 'all' }, open: null }
    looks.set('t', mail)
    read()
    expect(await opening).toBe(false)
    expect(looks.get('t')).toBe(mail)
    looks.set('t', null)
    looks.choose(true)
    expect(await changed(REMINDER)).toBe(false)
  })

  it('leaves a draft the assistant opened as it is', async () => {
    const { looks, changed } = await answered()
    const shown: Look = { app: 'mail', list: { tab: 'drafts' }, open: { ref: { kind: 'draft', id: 'd1' }, pos: null } }
    looks.set('t', shown)
    expect(await changed({ kind: 'draft', id: 'd1' })).toBe(false)
    expect(looks.get('t')).toBe(shown)
  })

  it.each([
    ['a typed turn', { voice: false }, REMINDER, {}],
    ['a no', { answer: 'no', outcome: 'declined' }, REMINDER, {}],
    ['a change that failed', { outcome: 'failed' }, REMINDER, {}],
    ['a deletion: no list holds it', {}, { kind: 'reminder', id: 'reminder-7' }, {}],
    ['a kind with no app of its own', {}, { kind: 'mail', id: 'm1' }, {}],
    ['a chat not in view', {}, REMINDER, { threadId: 'other' }],
    ['a turn joined after a reload', {}, REMINDER, { isLive: false }],
  ] as const)('opens nothing after %s', async (_name, how, ref, told) => {
    const { looks, changed } = await answered(how)
    expect(await changed(ref as Ref, told)).toBe(false)
    expect(looks.get('t')).toBeNull()
  })

  it('opens for a change made at once, and nothing while the turn has only put one back', async () => {
    const { looks, changed } = await answered({ answer: 'no', outcome: 'declined' })
    expect(await changed(REMINDER, { parts: [text('Sure.')] })).toBe(false)
    expect(await changed(REMINDER, { parts: [made(reminder('r2'), null, 'uncertain')] })).toBe(false)
    expect(looks.get('t')).toBeNull()
    expect(await changed(REMINDER, { parts: [made(reminder('r2'))] })).toBe(true)
    expect(looks.get('t')?.lit).toEqual(REMINDER)
  })
})

describe('an app that opened by itself', () => {
  const SELF: Look = { app: 'reminders', list: { tab: 'later' }, open: null, lit: REMINDER }

  /** The island after `before`, with what was saved opened on it, and the microphone's own switch. */
  function talking(before: Look | null = null) {
    const looks = new Looks()
    looks.set('t', before)
    let state: Free = 'listening'
    const watchers = new Set<() => void>()
    const stop = closesWithTalk(looks, {
      current: () => state,
      subscribe: (watcher) => {
        watchers.add(watcher)
        return () => void watchers.delete(watcher)
      },
    })
    looks.openBySelf('t', SELF)
    const mic = (next: Free) => {
      state = next
      for (const watcher of watchers) watcher()
    }
    return { looks, mic, stop }
  }

  it('closes when the microphone goes off, and not before', () => {
    const { looks, mic } = talking()
    mic('hearing')
    mic('review')
    expect(looks.get('t')).toBe(SELF)
    mic('off')
    expect(looks.get('t')).toBeNull()
  })

  it('stays once the person touched it, or something was shown there', () => {
    const touched = talking()
    touched.looks.keep('t')
    touched.mic('off')
    expect(touched.looks.get('t')).toBe(SELF)

    const shown = talking()
    const there: Look = { app: 'reminders', list: { tab: 'today' }, open: null }
    shown.looks.set('t', there)
    shown.mic('off')
    expect(shown.looks.get('t')).toBe(there)
  })

  it('stays when it opened over the same app, opened by the person', () => {
    const { looks, mic } = talking({ app: 'reminders', list: { tab: 'today' }, open: null })
    mic('off')
    expect(looks.get('t')).toBe(SELF)
  })

  it('closes after a second change opened on it too', () => {
    const { looks, mic } = talking()
    looks.openBySelf('t', { ...SELF, list: { tab: 'today' } })
    mic('off')
    expect(looks.get('t')).toBeNull()
  })
})
