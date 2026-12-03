import { describe, expect, it, vi } from 'vitest'
import type { Api } from '../src/core/api'
import { LiveTurns } from '../src/core/live'
import { sse, streamOf } from './helpers'

const eventStream = (chunks: string[], options?: { breakAtEnd?: boolean }) =>
  new Response(streamOf(chunks, options), { headers: { 'content-type': 'text/event-stream' } })

/** An Api whose two streaming calls answer from scripts, recording how they were called. */
function fakeApi(script: { send?: () => Response; events?: (after: number) => Response }) {
  const calls: string[] = []
  const api = {
    send: async (_id: string, _text: string, clientId: string) => {
      calls.push(`send ${clientId}`)
      if (!script.send) throw new Error('no send script')
      return script.send()
    },
    events: async (_id: string, after: number) => {
      calls.push(`events after=${after}`)
      if (!script.events) throw new Error('no events script')
      return script.events(after)
    },
    stop: async () => ({ stopped: true }),
  } as unknown as Api
  return { api, calls }
}

function hooks() {
  return { turnStarted: vi.fn(), turnEnded: vi.fn(async () => {}), unreachable: vi.fn() }
}

/** Resolves once the chat's live turn is gone (the chat was read again). */
function settled(live: LiveTurns, threadId: string): Promise<void> {
  return new Promise((resolve) => {
    const stop = live.subscribe(() => {
      if (!live.get(threadId)) {
        stop()
        resolve()
      }
    })
  })
}

describe('LiveTurns', () => {
  it('draws a sent turn, then reads the chat again and lets the recorded turn take over', async () => {
    const { api } = fakeApi({
      send: () =>
        eventStream([
          sse(1, 'turn', { thread_id: 't', client_id: 'c' }),
          sse(2, 'delta', { text: 'Hello' }),
          sse(3, 'done', { stopped: null }),
        ]),
    })
    const h = hooks()
    const live = new LiveTurns(api, h)
    const seen: string[] = []
    live.subscribe(() => {
      const entry = live.get('t')
      if (entry) seen.push(entry.turn.text)
    })
    const gone = settled(live, 't')

    expect(await live.send('t', 'Hi', 2)).toBe('started')
    await gone
    expect(seen[0]).toBe('') // your message showed at once
    expect(seen).toContain('Hello')
    expect(h.turnStarted).toHaveBeenCalledWith('t')
    expect(h.turnEnded).toHaveBeenCalledWith('t')
  })

  it('joins again from the last id after a broken stream, and never doubles text', async () => {
    const { api, calls } = fakeApi({
      send: () =>
        eventStream([sse(1, 'turn', { thread_id: 't', client_id: 'c' }), sse(2, 'delta', { text: 'one ' })], {
          breakAtEnd: true,
        }),
      // The rejoin replays event 2 as well; it must be ignored.
      events: () =>
        eventStream([sse(2, 'delta', { text: 'one ' }), sse(3, 'delta', { text: 'two' }), sse(4, 'done', { stopped: null })]),
    })
    const live = new LiveTurns(api, hooks())
    let last = ''
    live.subscribe(() => {
      last = live.get('t')?.turn.text ?? last
    })
    const gone = settled(live, 't')
    await live.send('t', 'Hi', 0)
    await gone
    expect(calls).toEqual([calls[0], 'events after=2'])
    expect(calls[0]).toMatch(/^send /)
    expect(last).toBe('one two')
  })

  it('sends the same client_id again when the message itself was lost', async () => {
    let attempt = 0
    const { api, calls } = fakeApi({
      send: () => {
        attempt += 1
        if (attempt === 1) throw new TypeError('fetch failed')
        return eventStream([sse(1, 'turn', { thread_id: 't', client_id: 'c' }), sse(2, 'done', { stopped: null })])
      },
    })
    const live = new LiveTurns(api, hooks())
    const gone = settled(live, 't')
    await live.send('t', 'Hi', 0)
    await gone
    expect(calls).toHaveLength(2)
    expect(calls[0]).toBe(calls[1])
  })

  it('reads the chat again when a join answers 204: the turn is over', async () => {
    const { api } = fakeApi({ events: () => new Response(null, { status: 204 }) })
    const h = hooks()
    const live = new LiveTurns(api, h)
    const gone = settled(live, 't')
    live.join('t', 'Hi', 0)
    expect(live.get('t')?.turn.user).toBe('Hi')
    await gone
    expect(h.turnEnded).toHaveBeenCalledWith('t')
  })

  it('reports busy on 409 and leaves nothing on screen', async () => {
    const { api } = fakeApi({ send: () => Response.json({ error: 'busy' }, { status: 409 }) })
    const live = new LiveTurns(api, hooks())
    expect(await live.send('t', 'Hi', 0)).toBe('busy')
    expect(live.get('t')).toBeUndefined()
  })

  it('reports a missing chat on 404', async () => {
    const { api } = fakeApi({ send: () => Response.json({}, { status: 404 }) })
    const live = new LiveTurns(api, hooks())
    expect(await live.send('t', 'Hi', 0)).toBe('missing')
    expect(live.get('t')).toBeUndefined()
  })

  it('keeps the ended turn on screen when the chat cannot be read again', async () => {
    const { api } = fakeApi({
      send: () => eventStream([sse(1, 'turn', { thread_id: 't', client_id: 'c' }), sse(2, 'done', { stopped: 'cut_off' })]),
    })
    const h = { ...hooks(), turnEnded: vi.fn(async () => Promise.reject(new Error('offline'))) }
    const live = new LiveTurns(api, h)
    await live.send('t', 'Hi', 0)
    await vi.waitFor(() => expect(h.turnEnded).toHaveBeenCalled())
    await Promise.resolve()
    expect(live.get('t')?.turn).toMatchObject({ ended: true, stopped: 'cut_off' })
  })

  it('keeps a turn the backend refused as busy: nothing recorded it', async () => {
    const { api } = fakeApi({
      send: () => eventStream([sse(1, 'turn', { thread_id: 't', client_id: 'c' }), sse(2, 'done', { stopped: 'busy' })]),
    })
    const h = hooks()
    const live = new LiveTurns(api, h)
    await live.send('t', 'Hi', 0)
    await vi.waitFor(() => expect(live.get('t')?.turn.ended).toBe(true))
    await Promise.resolve()
    expect(live.get('t')?.turn).toMatchObject({ user: 'Hi', stopped: 'busy' })
    expect(h.turnEnded).not.toHaveBeenCalled()
  })

  it('ends a turn here, and says the backend is gone, when a refusal will not change', async () => {
    const { api } = fakeApi({ send: () => Response.json({ error: 'forbidden' }, { status: 403 }) })
    const h = hooks()
    const live = new LiveTurns(api, h)
    await live.send('t', 'Hi', 0)
    expect(live.get('t')?.turn).toMatchObject({ user: 'Hi', ended: true, stopped: 'model_error' })
    expect(h.unreachable).toHaveBeenCalledWith('t')
  })
})
