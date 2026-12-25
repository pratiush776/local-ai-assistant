import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  admit,
  BeatGate,
  due,
  flush,
  heard,
  nextAt,
  openBeat,
  silent,
  SYNC_BOUND_MS,
  VoiceLane,
  type Beat,
} from '../src/core/beat'
import { LiveTurns, type LiveEntry } from '../src/core/live'
import type { Api } from '../src/core/api'
import type { Part, TurnEvent } from '../src/core/types'
import { reminder, sse } from './helpers'

const turn: TurnEvent = { id: 1, event: 'turn', data: { thread_id: 't', client_id: 'c' } }
const call = (id: number, label = 'Opening Mail…'): TurnEvent => ({
  id,
  event: 'tool_call',
  data: { name: 'screen', label },
})
const result = (id: number): TurnEvent => ({
  id,
  event: 'tool_result',
  data: { name: 'screen', ok: true, line: 'Opened Mail' },
})
const show = (id: number): TurnEvent => ({
  id,
  event: 'show',
  data: { id: `s${id}`, app: 'mail', tab: null, title: 'Mail', rows: [], open: null } as never,
})
const named = (id: number, label = 'Opening it…'): TurnEvent => ({ id, event: 'naming', data: { label } })
const delta = (id: number, text: string): TurnEvent => ({ id, event: 'delta', data: { text } })
const done = (id: number, stopped: string | null = null): TurnEvent => ({
  id,
  event: 'done',
  data: { stopped } as never,
})

/** Takes `events` at `now`, one after another: the beat after them and the ids given out. */
function take(beat: Beat, events: TurnEvent[], now = 0): { beat: Beat; out: number[] } {
  const out: number[] = []
  for (const event of events) {
    const step = admit(beat, event, now)
    beat = step.beat
    out.push(...step.out.map((e) => e.id))
  }
  return { beat, out }
}

describe('the beat of a turn not spoken', () => {
  it('draws everything as it comes, a show too', () => {
    const { beat, out } = take(openBeat(false), [turn, named(2), call(3), result(4), show(5), delta(6, 'Hi'), done(7)])
    expect(out).toEqual([1, 2, 3, 4, 5, 6, 7])
    expect(beat.held).toEqual([])
  })
})

describe('the beat of a spoken turn', () => {
  /** A spoken turn whose step opened Mail: what it says of it waits for its sound. */
  const opened = () => take(openBeat(true), [turn, call(2), result(3), show(4), delta(5, 'Mail is open.')], 0)

  it('draws a show as it comes, and holds the text after it until its sound starts', () => {
    const { beat, out } = opened()
    expect(out).toEqual([1, 2, 3, 4])
    expect(beat.held.map((e) => e.id)).toEqual([5])
    expect(heard(beat, 5, 300, 200).out).toEqual([]) // ready, starting at 300
    const ready = heard(beat, 5, 300, 200).beat
    expect(nextAt(ready)).toBe(300)
    expect(due(ready, 300).out.map((e) => e.id)).toEqual([5])
  })

  it('gives the text out at the bound when the sound has not come', () => {
    const { beat } = opened()
    expect(nextAt(beat)).toBe(SYNC_BOUND_MS)
    expect(due(beat, SYNC_BOUND_MS - 1).out).toEqual([])
    expect(due(beat, SYNC_BOUND_MS).out.map((e) => e.id)).toEqual([5])
  })

  it('gives it out at once when the sound came before it', () => {
    const before = heard(openBeat(true), 2, 10, 10).beat
    expect(take(before, [turn, delta(2, 'Hi.')], 20).out).toEqual([1, 2])
  })

  it('gives out a held text at once when a change was made after it', () => {
    const change: TurnEvent = { id: 6, event: 'change', data: {} as never }
    expect(take(opened().beat, [change], 100).out).toEqual([5, 6])
  })

  it('gives it out at once when no sound is coming', () => {
    expect(silent(opened().beat).out.map((e) => e.id)).toEqual([5])
    const off = silent(openBeat(true)).beat
    expect(take(off, [turn, delta(2, 'Hi.')]).out).toEqual([1, 2])
  })

  it('takes the sound of later words as the beat: those it waited for made none', () => {
    expect(heard(opened().beat, 7, 100, 100).out.map((e) => e.id)).toEqual([5])
    expect(heard(opened().beat, 3, 100, 100).out).toEqual([]) // earlier words: not this beat
  })

  it('keeps the events behind a held text behind it, in order', () => {
    const { beat } = take(opened().beat, [delta(6, ' Want more?'), show(7)])
    expect(beat.held.map((e) => e.id)).toEqual([5, 6, 7])
    expect(heard(beat, 5, 0, 0).out.map((e) => e.id)).toEqual([5, 6, 7])
  })

  it('gives out everything at done, a stopped turn or one that failed too', () => {
    for (const stopped of [null, 'cancelled', 'model_error']) {
      expect(take(opened().beat, [delta(6, ' It is.'), done(7, stopped)]).out).toEqual([5, 6, 7])
    }
  })

  it('gives out everything when the stream is over or broke', () => {
    expect(flush(opened().beat).out.map((e) => e.id)).toEqual([5])
  })

  it("holds the first text of an answer with no screen change until its sound starts", () => {
    const { beat, out } = take(openBeat(true), [turn, delta(2, 'It is '), delta(3, 'sunny.')], 0)
    expect(out).toEqual([1])
    expect(beat.held.map((e) => e.id)).toEqual([2, 3])
    expect(heard(beat, 2, 0, 0).out.map((e) => e.id)).toEqual([2, 3])
    // after the beat, text goes as it comes
    const after = heard(beat, 2, 0, 0).beat
    expect(take(after, [delta(4, ' Warm too.')]).out).toEqual([4])
  })

  it('gives out a first text held at once when a step is named or follows it: it was not the answer', () => {
    const { beat } = take(openBeat(true), [turn, delta(2, 'Let me search.')])
    expect(take(beat, [named(3, 'Looking on the web…')]).out).toEqual([2, 3])
    expect(take(beat, [call(3, 'Searching the web: tides…')]).out).toEqual([2, 3])
    expect(take(beat, [{ id: 3, event: 'decision', data: {} as never }]).out).toEqual([2, 3])
  })

  it("holds the answer's first text after a step until its own sound starts", () => {
    const narrated = take(openBeat(true), [turn, delta(2, 'Let me search.'), named(3), call(4), result(5)])
    expect(narrated.out).toEqual([1, 2, 3, 4, 5])
    const answer = take(narrated.beat, [delta(6, 'High tide is at 4.')])
    expect(answer.out).toEqual([])
    expect(heard(answer.beat, 2, 0, 0).out).toEqual([]) // the narration's sound is not the answer's
    expect(heard(answer.beat, 6, 0, 0).out.map((e) => e.id)).toEqual([6])
  })

  it('holds the first text after a named step whose request never came', () => {
    const { beat } = take(openBeat(true), [turn, delta(2, 'Let me search.'), named(3)])
    expect(take(beat, [delta(4, 'It is at 4.')]).out).toEqual([])
  })

  it('never holds a working line, a trail, a question, a job, a show or a blank text', () => {
    const { out } = take(openBeat(true), [
      turn,
      named(2),
      call(3),
      result(4),
      { id: 5, event: 'job', data: {} as never },
      show(6),
      delta(7, '\n\n'),
      { id: 8, event: 'decision', data: {} as never },
    ])
    expect(out).toEqual([1, 2, 3, 4, 5, 6, 7, 8])
  })
})

describe('the gate', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('gives out what is held when its sound starts, and at the bound when it does not come', () => {
    vi.useFakeTimers({ now: 0 })
    const lane = new VoiceLane()
    const released: number[][] = []
    const gate = new BeatGate(lane, (events) => released.push(events.map((e) => e.id)))
    for (const event of [turn, delta(2, 'Mail is open.'), delta(3, ' Want more?')]) gate.admit(event)
    expect(released).toEqual([[1]])
    vi.advanceTimersByTime(200)
    lane.sound(2, 100) // ready now, sounding in 100 ms
    vi.advanceTimersByTime(99)
    expect(released).toEqual([[1]])
    vi.advanceTimersByTime(1)
    expect(released).toEqual([[1], [2, 3]])

    for (const event of [call(4), show(5), delta(6, 'Here it is.')]) gate.admit(event)
    expect(released).toEqual([[1], [2, 3], [4], [5]])
    vi.advanceTimersByTime(SYNC_BOUND_MS - 1)
    expect(released).toHaveLength(4)
    vi.advanceTimersByTime(1)
    expect(released.at(-1)).toEqual([6])
    gate.close()
  })

  it('gives out what is held at once when the lane says no sound is coming', () => {
    vi.useFakeTimers({ now: 0 })
    const lane = new VoiceLane()
    const released: number[][] = []
    const gate = new BeatGate(lane, (events) => released.push(events.map((e) => e.id)))
    for (const event of [turn, delta(2, 'Mail is open.'), delta(3, ' Want more?')]) gate.admit(event)
    lane.off()
    expect(released).toEqual([[1], [2, 3]])
    gate.close()
  })

  it('gives out what is held when closed, and waits for nothing after', () => {
    vi.useFakeTimers({ now: 0 })
    const released: number[][] = []
    const gate = new BeatGate(new VoiceLane(), (events) => released.push(events.map((e) => e.id)))
    for (const event of [turn, delta(2, 'Mail is open.'), delta(3, ' Want more?')]) gate.admit(event)
    gate.close()
    expect(released).toEqual([[1], [2, 3]])
    vi.advanceTimersByTime(SYNC_BOUND_MS)
    expect(released).toHaveLength(2)
  })
})

describe('a live turn spoken', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('tells of each change with the turn as it left it, also when a text held gives out several at once', async () => {
    let push!: (text: string) => void
    const body = new ReadableStream<Uint8Array>({
      start: (controller) => { push = (text) => controller.enqueue(new TextEncoder().encode(text)) },
    })
    const changed = vi.fn()
    const live = new LiveTurns({ send: async () => new Response(body) } as unknown as Api, {
      turnStarted: vi.fn(), turnEnded: vi.fn(async () => 0), unreachable: vi.fn(), shown: vi.fn(), changed, undone: vi.fn(),
    })
    const updates: number[] = []
    live.subscribe(() => updates.push(live.get('t')!.turn.lastId))
    void live.send('t', 'No, I meant the bank', 0, { speak: true, lane: new VoiceLane() })
    const right = { change: reminder('r2'), outcome: 'done', undo: 'open' }
    push([
      sse(1, 'turn', turn.data), sse(2, 'delta', { text: 'Sure.' }), sse(3, 'undone', { request_id: 'r1', undo: 'done' }),
      sse(4, 'changed', { refs: [] }), sse(5, 'change', right), sse(6, 'changed', { refs: [] }),
    ].join(''))
    await vi.waitFor(() => expect(changed).toHaveBeenCalledTimes(2))
    expect(updates, 'the four came out together').not.toContain(4)
    const kinds = changed.mock.calls.map(([, , , then]) => then.parts.map((part: Part) => part.type))
    expect(kinds).toEqual([['text'], ['text', 'change']])
  })

  it('opens the island at once and draws the words when their sound starts', async () => {
    vi.useFakeTimers({ now: 0, toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    let push!: (text: string) => void
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        const encoder = new TextEncoder()
        push = (text) => controller.enqueue(encoder.encode(text))
      },
    })
    const api = { send: async () => new Response(body) } as unknown as Api
    const shown = vi.fn()
    const live = new LiveTurns(api, {
      turnStarted: vi.fn(),
      turnEnded: vi.fn(async () => 0),
      unreachable: vi.fn(),
      shown,
      changed: vi.fn(),
      undone: vi.fn(),
    })
    const lane = new VoiceLane()
    const drawn: LiveEntry[] = []
    live.subscribe(() => drawn.push(live.get('t')!))
    void live.send('t', 'open mail', 0, { speak: true, lane })
    push([turn, call(2), result(3), show(4), delta(5, 'Mail is open.')].map((e) => sse(e.id, e.event, e.data)).join(''))
    await vi.waitFor(() => expect(live.get('t')?.turn.lastId).toBe(4))
    expect(shown).toHaveBeenCalledTimes(1)
    expect(live.get('t')?.turn.parts.map((part) => part.type)).toEqual(['shown'])

    const updates = drawn.length
    lane.sound(5, 0)
    vi.advanceTimersByTime(0)
    expect(drawn.length).toBe(updates + 1)
    expect(live.get('t')?.turn.lastId).toBe(5)
    expect(live.get('t')?.turn.parts.map((part) => part.type)).toEqual(['shown', 'text'])
  })
})
