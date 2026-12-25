import { describe, expect, it } from 'vitest'
import { readEvents } from '../src/core/sse'
import type { TurnEvent } from '../src/core/types'
import { reminder, sse, streamOf } from './helpers'

async function collect(body: ReadableStream<Uint8Array>): Promise<TurnEvent[]> {
  const events: TurnEvent[] = []
  for await (const event of readEvents(body)) events.push(event)
  return events
}

describe('readEvents', () => {
  it('reads each event with its numeric id, kind and parsed data', async () => {
    const events = await collect(
      streamOf([
        sse(1, 'turn', { thread_id: 't1', client_id: 'c1' }),
        sse(2, 'tool_call', { name: 'calendar_search', label: 'Checking your calendar…' }),
        sse(3, 'tool_result', { name: 'calendar_search', ok: true, line: 'Checked your calendar' }),
        sse(4, 'delta', { text: 'Hello' }),
        sse(5, 'done', { stopped: null }),
      ]),
    )
    expect(events).toEqual([
      { id: 1, event: 'turn', data: { thread_id: 't1', client_id: 'c1' } },
      { id: 2, event: 'tool_call', data: { name: 'calendar_search', label: 'Checking your calendar…' } },
      { id: 3, event: 'tool_result', data: { name: 'calendar_search', ok: true, line: 'Checked your calendar' } },
      { id: 4, event: 'delta', data: { text: 'Hello' } },
      { id: 5, event: 'done', data: { stopped: null } },
    ])
  })

  it('reads a change made at once, and one taken back', async () => {
    const change = { change: reminder('r1'), outcome: 'done', undo: 'open' }
    const undone = { request_id: 'r1', undo: 'done' }
    expect(await collect(streamOf([sse(1, 'change', change), sse(2, 'undone', undone)]))).toEqual([
      { id: 1, event: 'change', data: change },
      { id: 2, event: 'undone', data: undone },
    ])
  })

  it('joins an event split across chunks, even inside a field and a multi-byte character', async () => {
    const whole = sse(7, 'delta', { text: 'café …' })
    const bytes = new TextEncoder().encode(whole)
    // Cut inside the "é" (two bytes) so a naive decode would break it.
    const cut = whole.indexOf('é')
    const cutByte = new TextEncoder().encode(whole.slice(0, cut)).length + 1
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(bytes.slice(0, 4)) // "id: "
        controller.enqueue(bytes.slice(4, cutByte))
        controller.enqueue(bytes.slice(cutByte))
        controller.close()
      },
    })
    expect(await collect(body)).toEqual([{ id: 7, event: 'delta', data: { text: 'café …' } }])
  })

  it("reads a named step's sentence", async () => {
    const events = await collect(streamOf([sse(1, 'naming', { label: 'Writing a draft…' })]))
    expect(events).toEqual([{ id: 1, event: 'naming', data: { label: 'Writing a draft…' } }])
  })

  it('skips comment lines', async () => {
    const events = await collect(
      streamOf([': waiting\n\n', sse(1, 'delta', { text: 'a' }), ': waiting\n\n', sse(2, 'delta', { text: 'b' })]),
    )
    expect(events.map((event) => event.id)).toEqual([1, 2])
  })

  it('skips an event kind the contract does not name', async () => {
    const events = await collect(streamOf([sse(1, 'mentions', { n: 1 }), sse(2, 'delta', { text: 'a' })]))
    expect(events).toEqual([{ id: 2, event: 'delta', data: { text: 'a' } }])
  })

  it('throws on an event without a numeric id, after the events before it', async () => {
    const body = streamOf([sse(1, 'delta', { text: 'a' }), 'event: delta\ndata: {"text":"b"}\n\n'])
    const seen: number[] = []
    await expect(async () => {
      for await (const event of readEvents(body)) seen.push(event.id)
    }).rejects.toThrow('no numeric id')
    expect(seen).toEqual([1])
  })

  it('throws on data that is not JSON', async () => {
    await expect(collect(streamOf(['id: 1\nevent: delta\ndata: {nope\n\n']))).rejects.toThrow('not JSON')
  })

  it('passes a broken connection on as an error', async () => {
    await expect(collect(streamOf([sse(1, 'delta', { text: 'a' })], { breakAtEnd: true }))).rejects.toThrow(
      'connection lost',
    )
  })
})
