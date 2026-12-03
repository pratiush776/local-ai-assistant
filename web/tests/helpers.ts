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
