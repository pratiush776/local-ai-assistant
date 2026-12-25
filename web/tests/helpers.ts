import type { ChangePart, Decision, Outcome, Part, Undo } from '../src/core/types'

/** A byte stream that delivers `chunks` one read at a time, then closes (or breaks). */
export function streamOf(chunks: string[], options: { breakAtEnd?: boolean } = {}) {
  const encoder = new TextEncoder()
  const queue = [...chunks]
  return new ReadableStream<Uint8Array>({
    pull(controller) {
      const chunk = queue.shift()
      if (chunk !== undefined) controller.enqueue(encoder.encode(chunk))
      else if (options.breakAtEnd) controller.error(new Error('connection lost'))
      else controller.close()
    },
  })
}

/** One server-sent event as the backend writes it. */
export function sse(id: number, event: string, data: unknown): string {
  return `id: ${id}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

/** The reminder question of web/API.md, with its id and any field changed. */
export function reminder(requestId: string, changes: Partial<Decision> = {}): Decision {
  return {
    request_id: requestId,
    kind: 'reminder',
    title: 'Add this reminder?',
    action: 'Add reminder',
    rows: [
      { label: 'Reminder', value: 'Submit the receipt', was: null },
      { label: 'When', value: 'Thursday, December 10 at 4:00 PM', was: null },
    ],
    note: null,
    warning: null,
    needs_press: false,
    done: 'Reminder added',
    not_done: 'Not added',
    failed: "Couldn't add the reminder",
    replaces: null,
    refs: [],
    ...changes,
  }
}

export const text = (value: string): Part => ({ type: 'text', text: value })

export const asked = (decision: Decision, outcome: Outcome = 'waiting', undo: Undo = null): Part => ({
  type: 'decision',
  decision,
  outcome,
  undo,
})

/** A change made at once, which can be taken back. */
export const made = (change: Decision, undo: Undo = 'open', outcome: ChangePart['outcome'] = 'done'): ChangePart => ({
  type: 'change',
  change,
  outcome,
  undo,
})
