import { createParser } from 'eventsource-parser'
import type { TurnEvent, TurnEventKind } from './types'

const KINDS: ReadonlySet<string> = new Set<TurnEventKind>([
  'turn',
  'delta',
  'naming',
  'tool_call',
  'tool_result',
  'decision',
  'change',
  'outcome',
  'undone',
  'show',
  'changed',
  'job',
  'sources',
  'done',
])

/**
 * Reads a turn's event stream (web/API.md) and yields its events in order. Comment lines
 * (": waiting") are skipped. An event kind this contract does not name is skipped too.
 * A message without a numeric id or with data that is not JSON throws: the stream is
 * then treated as broken and joined again.
 */
export async function* readEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<TurnEvent> {
  const ready: TurnEvent[] = []
  let bad: Error | null = null
  const parser = createParser({
    onEvent(message) {
      if (bad || !message.event || !KINDS.has(message.event)) return
      const id = Number(message.id)
      if (!message.id || !Number.isInteger(id)) {
        bad = new Error(`event "${message.event}" has no numeric id`)
        return
      }
      try {
        ready.push({ id, event: message.event, data: JSON.parse(message.data) } as TurnEvent)
      } catch {
        bad = new Error(`event ${id} carries data that is not JSON`)
      }
    },
  })

  const reader = body.getReader()
  const decoder = new TextDecoder()
  try {
    for (;;) {
      const { done, value } = await reader.read()
      parser.feed(done ? decoder.decode() : decoder.decode(value, { stream: true }))
      while (ready.length > 0) yield ready.shift()!
      if (bad) throw bad
      if (done) return
    }
  } finally {
    reader.releaseLock()
  }
}
