import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  admit,
  BeatGate,
  due,
  flush,
  heard,
  LINE_GRACE_MS,
  nextAt,
  openBeat,
  silent,
  SYNC_BOUND_MS,
  VoiceLane,
  type Beat,
} from '../src/core/beat'
import { LiveTurns, type LiveEntry } from '../src/core/live'
import type { Api } from '../src/core/api'
import type { TurnEvent } from '../src/core/types'
import { sse } from './helpers'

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
const early = (id: number, text = 'Opened Mail.'): TurnEvent => ({ id, event: 'early', data: { text } })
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
  it('draws a show and the line after it together', () => {
    const shown = take(openBeat(false), [turn, call(2), result(3), show(4)])
    expect(shown.out).toEqual([1, 2, 3]) // the step's working line and trail at once
    const lined = take(shown.beat, [early(5)])
    expect(lined.out).toEqual([4, 5])
    expect(lined.beat.held).toEqual([])
  })

  it('draws a show no line follows as soon as the next event comes, or at the grace', () => {
    const shown = take(openBeat(false), [turn, show(2)])
    expect(take(shown.beat, [call(3)]).out).toEqual([2, 3])
    expect(nextAt(shown.beat)).toBe(LINE_GRACE_MS)
    expect(due(shown.beat, LINE_GRACE_MS - 1).out).toEqual([])
    expect(due(shown.beat, LINE_GRACE_MS).out.map((e) => e.id)).toEqual([2])
  })

  it('holds no text', () => {
    expect(take(openBeat(false), [turn, delta(2, 'Hi'), delta(3, ' there.'), done(4)]).out).toEqual([1, 2, 3, 4])
  })
})

describe('the beat of a spoken turn', () => {
  /** A spoken turn whose step opened Mail: its show and line wait for the line's sound. */
  const opened = () => take(openBeat(true), [turn, call(2), result(3), show(4), early(5)], 0)

  it("holds the show and its line until the line's sound starts, then gives out both", () => {
    const { beat, out } = opened()
    expect(out).toEqual([1, 2, 3])
    expect(beat.held.map((e) => e.id)).toEqual([4, 5])
    expect(heard(beat, 5, 300, 200).out).toEqual([]) // ready, starting at 300
    const ready = heard(beat, 5, 300, 200).beat
    expect(nextAt(ready)).toBe(300)
    expect(due(ready, 300).out.map((e) => e.id)).toEqual([4, 5])
  })

  it('gives them out at the bound, from the show, when the sound has not come', () => {
    const shown = take(openBeat(true), [turn, show(2)], 0)
    const { beat } = take(shown.beat, [early(3)], 40)
    expect(nextAt(beat)).toBe(SYNC_BOUND_MS)
    expect(due(beat, SYNC_BOUND_MS - 1).out).toEqual([])
    expect(due(beat, SYNC_BOUND_MS).out.map((e) => e.id)).toEqual([2, 3])
  })

  it('gives them out at once when the sound came before them', () => {
    const before = heard(openBeat(true), 3, 10, 10).beat
    expect(take(before, [turn, show(2), early(3)], 20).out).toEqual([1, 2, 3])
  })

  it('gives them out at once when no sound is coming', () => {
    expect(silent(opened().beat).out.map((e) => e.id)).toEqual([4, 5])
    const off = silent(openBeat(true)).beat
    expect(take(off, [turn, show(2), early(3)]).out).toEqual([1, 2, 3])
  })

  it('takes the sound of later words as the beat: those it waited for made none', () => {
    expect(heard(opened().beat, 7, 100, 100).out.map((e) => e.id)).toEqual([4, 5])
    expect(heard(opened().beat, 3, 100, 100).out).toEqual([]) // earlier words: not this beat
  })

  it('keeps the events behind a held one behind it, in order', () => {
    const { beat } = take(opened().beat, [call(6), result(7)])
    expect(beat.held.map((e) => e.id)).toEqual([4, 5, 6, 7])
    expect(heard(beat, 5, 0, 0).out.map((e) => e.id)).toEqual([4, 5, 6, 7])
  })

  it('gives out everything at done, a stopped turn or one that failed too', () => {
    for (const stopped of [null, 'cancelled', 'model_error']) {
      expect(take(opened().beat, [delta(6, 'Opened Mail.'), done(7, stopped)]).out).toEqual([4, 5, 6, 7])
    }
  })

  it('gives out everything when the stream is over or broke', () => {
    expect(flush(opened().beat).out.map((e) => e.id)).toEqual([4, 5])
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

  it('gives out a first text held at once when a step follows it: it was not the answer', () => {
    const { beat } = take(openBeat(true), [turn, delta(2, 'Let me search.')])
    expect(take(beat, [call(3, 'Searching the web: tides…')]).out).toEqual([2, 3])
    expect(take(beat, [{ id: 3, event: 'decision', data: {} as never }]).out).toEqual([2, 3])
  })

  it("holds the answer's first text after a step until its own sound starts", () => {
    const narrated = take(openBeat(true), [turn, delta(2, 'Let me search.'), call(3), result(4)])
    expect(narrated.out).toEqual([1, 2, 3, 4])
    const answer = take(narrated.beat, [delta(5, 'High tide is at 4.')])
    expect(answer.out).toEqual([])
    expect(heard(answer.beat, 2, 0, 0).out).toEqual([]) // the narration's sound is not the answer's
    expect(heard(answer.beat, 5, 0, 0).out.map((e) => e.id)).toEqual([5])
  })

  it('never holds a working line, a trail, a question, a job or a show no line follows', () => {
    const { out } = take(openBeat(true), [
      turn,
      call(2),
      result(3),
      { id: 4, event: 'job', data: {} as never },
      show(5),
      call(6),
      { id: 7, event: 'decision', data: {} as never },
    ])
    expect(out).toEqual([1, 2, 3, 4, 5, 6, 7])
  })

  it('never holds the text that takes the place of a standing line, nor a blank one', () => {
    const { beat } = opened()
    const after = heard(beat, 5, 0, 0).beat
    expect(take(after, [delta(6, '\n\n'), delta(7, 'Mail is open. Want more?')]).out).toEqual([6, 7])
    // a chain: the next step's working line under the line, then its own line waits
    const chained = take(after, [call(6, 'Opening the Clock…'), result(7), show(8), early(9, 'Opened the Clock.')])
    expect(chained.out).toEqual([6, 7])
    expect(chained.beat.held.map((e) => e.id)).toEqual([8, 9])
  })

  it("holds the answer's first text after a step that followed a line, until its own sound starts", () => {
    const after = heard(opened().beat, 5, 0, 0).beat
    const looked = take(after, [call(6, 'Checking your calendar…'), result(7), delta(8, 'You are free at 4.')])
    expect(looked.out).toEqual([6, 7])
    expect(heard(looked.beat, 8, 0, 0).out.map((e) => e.id)).toEqual([8])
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
    for (const event of [turn, show(2), early(3)]) gate.admit(event)
    expect(released).toEqual([[1]])
    vi.advanceTimersByTime(200)
    lane.sound(3, 100) // ready now, sounding in 100 ms
    vi.advanceTimersByTime(99)
    expect(released).toEqual([[1]])
    vi.advanceTimersByTime(1)
    expect(released).toEqual([[1], [2, 3]])

    for (const event of [call(4), result(5), show(6), early(7)]) gate.admit(event)
    expect(released).toEqual([[1], [2, 3], [4], [5]])
    vi.advanceTimersByTime(SYNC_BOUND_MS - 1)
    expect(released).toHaveLength(4)
    vi.advanceTimersByTime(1)
    expect(released.at(-1)).toEqual([6, 7])
    gate.close()
  })

  it('gives out what is held at once when the lane says no sound is coming', () => {
    vi.useFakeTimers({ now: 0 })
    const lane = new VoiceLane()
    const released: number[][] = []
    const gate = new BeatGate(lane, (events) => released.push(events.map((e) => e.id)))
    for (const event of [turn, show(2), early(3)]) gate.admit(event)
    lane.off()
    expect(released).toEqual([[1], [2, 3]])
    gate.close()
  })

  it('gives out what is held when closed, and waits for nothing after', () => {
    vi.useFakeTimers({ now: 0 })
    const released: number[][] = []
    const gate = new BeatGate(new VoiceLane(), (events) => released.push(events.map((e) => e.id)))
    for (const event of [turn, show(2), early(3)]) gate.admit(event)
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

  it('opens the island and draws the line in one update, when the sound starts', async () => {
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
      turnEnded: vi.fn(async () => {}),
      unreachable: vi.fn(),
      shown,
      changed: vi.fn(),
    })
    const lane = new VoiceLane()
    const drawn: LiveEntry[] = []
    live.subscribe(() => drawn.push(live.get('t')!))
    void live.send('t', 'open mail', 0, { speak: true, lane })
    push([turn, call(2), result(3), show(4), early(5)].map((e) => sse(e.id, e.event, e.data)).join(''))
    await vi.waitFor(() => expect(live.get('t')?.turn.lastId).toBe(3))
    expect(shown).not.toHaveBeenCalled()
    expect(live.get('t')?.turn.parts).toEqual([])

    const updates = drawn.length
    lane.sound(5, 0)
    vi.advanceTimersByTime(0)
    expect(drawn.length).toBe(updates + 1) // one update: the island and the line together
    expect(live.get('t')?.turn.lastId).toBe(5)
    expect(live.get('t')?.turn.parts.map((part) => part.type)).toEqual(['shown', 'text'])
    expect(shown).toHaveBeenCalledTimes(1)
  })
})
