import { describe, expect, it, vi } from 'vitest'
import type { Api } from '../src/core/api'
import { copyText } from '../src/core/decisions'
import { LiveTurns } from '../src/core/live'
import type { Part } from '../src/core/types'
import { asked, made, reminder, sse, streamOf, text } from './helpers'

const eventStream = (chunks: string[], options?: { breakAtEnd?: boolean }) =>
  new Response(streamOf(chunks, options), { headers: { 'content-type': 'text/event-stream' } })

/** An Api whose streaming calls answer from scripts, recording how they were called. */
function fakeApi(script: {
  send?: () => Response
  answer?: () => Response
  events?: (after: number) => Response
}) {
  const calls: string[] = []
  const api = {
    send: async (_id: string, _text: string, clientId: string) => {
      calls.push(`send ${clientId}`)
      if (!script.send) throw new Error('no send script')
      return script.send()
    },
    answer: async (_id: string, requestId: string, answer: string) => {
      calls.push(`answer ${requestId} ${answer}`)
      if (!script.answer) throw new Error('no answer script')
      return script.answer()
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
  return {
    turnStarted: vi.fn(),
    turnEnded: vi.fn(async () => 0),
    unreachable: vi.fn(),
    shown: vi.fn(),
    changed: vi.fn(),
    undone: vi.fn(),
  }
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
      if (entry) seen.push(copyText(entry.turn.parts))
    })
    const gone = settled(live, 't')

    expect(await live.send('t', 'Hi', 2)).toBe('started')
    await gone
    expect(seen[0]).toBe('') // your message showed at once
    expect(seen).toContain('Hello')
    expect(h.turnStarted).toHaveBeenCalledWith('t')
    expect(h.turnEnded).toHaveBeenCalledWith('t')
  })

  it('tells of a change with the turn as it left it, and of one taken back in an earlier turn', async () => {
    const refs = [{ kind: 'reminder', id: 'reminder-7' }]
    const change = { change: reminder('r2'), outcome: 'done', undo: 'open' }
    const { api } = fakeApi({
      send: () =>
        eventStream([
          sse(1, 'turn', { thread_id: 't', client_id: 'c' }),
          sse(2, 'undone', { request_id: 'r1', undo: 'done' }),
          sse(3, 'changed', { refs }),
          sse(4, 'change', change),
          sse(5, 'changed', { refs }),
          sse(6, 'done', { stopped: null }),
        ]),
    })
    const h = hooks()
    const live = new LiveTurns(api, h)
    const gone = settled(live, 't')
    await live.send('t', 'No, I meant the bank', 0)
    await gone
    expect(h.undone.mock.calls).toEqual([['t', 'r1', 'done']])
    expect(h.changed.mock.calls.map(([, , , turn]) => turn.parts)).toEqual([[], [made(reminder('r2'))]])
  })

  it("sets what a receipt of the live turn offers, and leaves a turn without that change", async () => {
    const { api } = fakeApi({
      send: () => new Response(new ReadableStream({ start: (c) => c.enqueue(new TextEncoder().encode(
        sse(1, 'change', { change: reminder('r1'), outcome: 'done', undo: 'open' }))) })),
    })
    const live = new LiveTurns(api, hooks())
    void live.send('t', 'Remind me', 0)
    await vi.waitFor(() => expect(live.get('t')?.turn.parts).toEqual([made(reminder('r1'))]))
    const before = live.get('t')
    live.setUndo('t', 'r9', 'done')
    live.setUndo('other', 'r1', 'done')
    expect(live.get('t')).toBe(before)
    live.setUndo('t', 'r1', 'done')
    expect(live.get('t')?.turn.parts).toEqual([made(reminder('r1'), 'done')])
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
      const entry = live.get('t')
      if (entry) last = copyText(entry.turn.parts)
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
    live.join('t', { user: 'Hi', voice_input: true, user_attachments: [], parts: [], jobs: [], steps: [] }, 0)
    expect(live.get('t')?.turn).toMatchObject({ user: 'Hi', voice_input: true })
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

  it('a message sent as the answer before it ends waits until that answer is read back', async () => {
    const answers = ['One', 'Two'].map((words) => [
      sse(1, 'turn', { thread_id: 't', client_id: 'c' }), sse(2, 'delta', { text: words }), sse(3, 'done', { stopped: null }),
    ])
    const { api, calls } = fakeApi({ send: () => eventStream(answers.shift()!) })
    let read = (_turns: number) => {}
    const h = { ...hooks(), turnEnded: vi.fn(() => new Promise<number>((resolve) => (read = resolve))) }
    const live = new LiveTurns(api, h)
    const drawn: string[] = []
    let sent: Promise<unknown> | undefined
    live.subscribe(() => {
      const entry = live.get('t')
      drawn.push(entry ? `${entry.turn.user} after ${entry.base}` : 'the record')
      // A message that waited for the answer goes out in the moment it is over (Composer).
      if (entry?.turn.ended && !sent) sent = live.send('t', 'And then?', 3)
    })

    await live.send('t', 'Hi', 3)
    await vi.waitFor(() => expect(h.turnEnded).toHaveBeenCalled())
    expect(new Set(drawn), 'the exchange is not in the record as the page has it').toEqual(new Set(['Hi after 3']))
    read(4)
    await sent
    expect(h.turnEnded).toHaveBeenCalledOnce()
    expect(calls).toHaveLength(2)
    expect(drawn.slice(drawn.indexOf('the record')).slice(0, 2)).toEqual(['the record', 'And then? after 4'])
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

describe('LiveTurns answering a question', () => {
  const question = reminder('call_1')
  const recorded = { user: 'Remind me Thursday at four', user_attachments: [], parts: [text('Sure.'), asked(question)], jobs: [], steps: [] }

  /** Every state of the chat's live entry, as its parts and whether its card is being answered. */
  function watch(live: LiveTurns) {
    const states: { parts: Part[]; answered: string | null; seeded: number }[] = []
    live.subscribe(() => {
      const entry = live.get('t')
      if (entry) states.push({ parts: entry.turn.parts, answered: entry.answered, seeded: entry.seeded })
    })
    return states
  }

  it('a yes: the card reads doing at once, then its outcome, the text after it, and the chat is read again', async () => {
    const { api, calls } = fakeApi({
      answer: () =>
        eventStream([
          sse(1, 'tool_call', { name: 'reminder_add', label: 'Adding the reminder…' }),
          sse(2, 'outcome', { request_id: 'call_1', outcome: 'done' }),
          sse(3, 'delta', { text: 'Done.' }),
          sse(4, 'done', { stopped: null }),
        ]),
    })
    const h = hooks()
    const live = new LiveTurns(api, h)
    const states = watch(live)
    const gone = settled(live, 't')

    const result = live.answer('t', 'call_1', 'yes', 3, { ...recorded, voice_input: true })
    expect(live.get('t')?.turn.voice_input).toBe(true)
    expect(live.get('t')).toMatchObject({ base: 3, seeded: 2, answered: 'call_1' })
    expect(live.get('t')?.turn.parts).toEqual([text('Sure.'), asked(question, 'doing')])
    expect(await result).toBe('started')
    await gone

    expect(calls).toEqual(['answer call_1 yes'])
    expect(states.at(-1)?.parts).toEqual([text('Sure.'), asked(question, 'done'), text('Done.')])
    expect(h.turnEnded).toHaveBeenCalledWith('t')
  })

  it("keeps the turn's recorded steps, and the answer's own follow them", async () => {
    const before = { name: 'list_reminders', ok: true, line: 'Checked your reminders' }
    const after = { name: 'find_people', ok: true, line: 'Looked for Mark in People' }
    const { api } = fakeApi({
      answer: () =>
        eventStream([
          sse(1, 'tool_call', { name: 'add_reminder', label: 'Adding the reminder…' }),
          sse(2, 'outcome', { request_id: 'call_1', outcome: 'done' }),
          sse(3, 'tool_call', { name: 'find_people', label: 'Looking for Mark in People…' }),
          sse(4, 'tool_result', after),
          sse(5, 'done', { stopped: null }),
        ]),
    })
    const h = hooks()
    // the chat is read again only once the steps have been looked at
    let release = () => {}
    h.turnEnded.mockImplementation(() => new Promise<number>((resolve) => (release = () => resolve(1))))
    const live = new LiveTurns(api, h)

    const result = live.answer('t', 'call_1', 'yes', 0, { ...recorded, steps: [before] })
    expect(live.get('t')?.turn.steps).toEqual([before])
    await result
    await vi.waitFor(() => expect(live.get('t')?.turn.ended).toBe(true))
    expect(live.get('t')?.turn.steps).toEqual([before, after])
    release()
  })

  it('a join takes its steps from the events alone: the recorded ones come again in them', async () => {
    const searched = { name: 'web_search', ok: true, line: 'Searched the web: tides' }
    const { api } = fakeApi({
      events: () =>
        eventStream([
          sse(1, 'turn', { thread_id: 't', client_id: 'c' }),
          sse(2, 'tool_call', { name: 'web_search', label: 'Searching the web: tides…' }),
          sse(3, 'tool_result', searched),
          sse(4, 'done', { stopped: null }),
        ]),
    })
    const h = hooks()
    let release = () => {}
    h.turnEnded.mockImplementation(() => new Promise<number>((resolve) => (release = () => resolve(1))))
    const live = new LiveTurns(api, h)
    live.join('t', { ...recorded, parts: [], steps: [searched] }, 0)
    expect(live.get('t')?.turn.steps).toEqual([])
    await vi.waitFor(() => expect(live.get('t')?.turn.ended).toBe(true))
    expect(live.get('t')?.turn.steps).toEqual([searched])
    release()
  })

  it('a no: the card stays as it is, answered, until its outcome comes', async () => {
    const { api, calls } = fakeApi({
      answer: () =>
        eventStream([
          sse(1, 'outcome', { request_id: 'call_1', outcome: 'declined' }),
          sse(2, 'delta', { text: "Okay, I won't add it." }),
          sse(3, 'done', { stopped: null }),
        ]),
    })
    const live = new LiveTurns(api, hooks())
    const states = watch(live)
    const gone = settled(live, 't')
    void live.answer('t', 'call_1', 'no', 0, recorded)
    expect(states[0]).toEqual({ parts: [text('Sure.'), asked(question)], answered: 'call_1', seeded: 2 })
    await gone
    expect(calls).toEqual(['answer call_1 no'])
    expect(states.at(-1)?.parts).toEqual([text('Sure.'), asked(question, 'declined'), text("Okay, I won't add it.")])
  })

  it('reads the chat again when the question was answered already (409 decided)', async () => {
    const { api } = fakeApi({ answer: () => Response.json({ error: 'decided' }, { status: 409 }) })
    const h = hooks()
    const live = new LiveTurns(api, h)
    const gone = settled(live, 't')
    expect(await live.answer('t', 'call_1', 'yes', 0, recorded)).toBe('decided')
    await gone
    expect(h.turnEnded).toHaveBeenCalledWith('t')
  })

  it('leaves the card as it was when a turn runs there (409 busy)', async () => {
    const { api } = fakeApi({ answer: () => Response.json({ error: 'busy' }, { status: 409 }) })
    const h = hooks()
    const live = new LiveTurns(api, h)
    expect(await live.answer('t', 'call_1', 'yes', 0, recorded)).toBe('busy')
    expect(live.get('t')).toBeUndefined()
    expect(h.turnEnded).not.toHaveBeenCalled()
  })

  it('goes home when the chat is gone (404)', async () => {
    const { api } = fakeApi({ answer: () => Response.json({}, { status: 404 }) })
    const live = new LiveTurns(api, hooks())
    expect(await live.answer('t', 'call_1', 'no', 0, recorded)).toBe('missing')
    expect(live.get('t')).toBeUndefined()
  })

  it('joins a broken answer stream again from its last id, never asking twice or doubling text', async () => {
    const { api, calls } = fakeApi({
      answer: () =>
        eventStream(
          [
            sse(1, 'tool_call', { name: 'reminder_add', label: 'Adding the reminder…' }),
            sse(2, 'outcome', { request_id: 'call_1', outcome: 'done' }),
            sse(3, 'delta', { text: 'Done. ' }),
          ],
          { breakAtEnd: true },
        ),
      events: () =>
        eventStream([sse(3, 'delta', { text: 'Done. ' }), sse(4, 'delta', { text: 'Thursday.' }), sse(5, 'done', { stopped: null })]),
    })
    const live = new LiveTurns(api, hooks())
    const states = watch(live)
    const gone = settled(live, 't')
    await live.answer('t', 'call_1', 'yes', 0, recorded)
    await gone
    expect(calls).toEqual(['answer call_1 yes', 'events after=3'])
    expect(states.at(-1)?.parts).toEqual([text('Sure.'), asked(question, 'done'), text('Done. Thursday.')])
  })

  it('reads the chat again when the answer ends busy: the question still waits in the record', async () => {
    const { api } = fakeApi({ answer: () => eventStream([sse(1, 'done', { stopped: 'busy' })]) })
    const h = hooks()
    const live = new LiveTurns(api, h)
    const gone = settled(live, 't')
    await live.answer('t', 'call_1', 'yes', 0, recorded)
    await gone
    expect(h.turnEnded).toHaveBeenCalledWith('t')
  })

  it('joins a running turn from its last answered question, its events from the first', async () => {
    const { api, calls } = fakeApi({
      events: () => eventStream([sse(1, 'outcome', { request_id: 'call_1', outcome: 'done' }), sse(2, 'done', { stopped: null })]),
    })
    const live = new LiveTurns(api, hooks())
    const states = watch(live)
    const gone = settled(live, 't')
    live.join('t', { user: 'Remind me', user_attachments: [], parts: [text('Sure.'), asked(question, 'doing'), text('later')], jobs: [], steps: [] }, 0)
    expect(states[0]).toEqual({ parts: [text('Sure.'), asked(question, 'doing')], answered: null, seeded: 2 })
    await gone
    expect(calls).toEqual(['events after=0'])
    expect(states.at(-1)?.parts).toEqual([text('Sure.'), asked(question, 'done')])
  })
})
