import { createParser } from 'eventsource-parser'

/** One piece of a spoken answer, as the backend's speech stream sends it. */
export interface SpeechAudio {
  seq: number
  sample_rate: number
  /** Base64 of the samples: little-endian 16-bit, mono. */
  pcm: string
  /** The sentence, on its first piece; empty on its later ones. */
  text: string
  audio_ms: number
  /**
   * How long the backend took to make this piece: a sentence's first from the sentence
   * being taken up, a later one from the piece before it being ready.
   */
  synth_ms: number
  /** From the turn's start on the backend to this piece being ready. */
  since_start_ms: number
  /** On the first piece of the words a message of the turn's stream started: that message's id. */
  event_id?: number
}

export type SpeechEvent = { event: 'audio'; data: SpeechAudio } | { event: 'end' }

/**
 * Reads a spoken answer's stream (`/v0/threads/{id}/speech`): its `audio` events (one per
 * piece) in order, then `end`. Anything else is skipped; data that is not JSON throws.
 */
export async function* readSpeech(body: ReadableStream<Uint8Array>): AsyncGenerator<SpeechEvent> {
  const ready: SpeechEvent[] = []
  let bad: Error | null = null
  const parser = createParser({
    onEvent(message) {
      if (bad) return
      if (message.event === 'end') {
        ready.push({ event: 'end' })
        return
      }
      if (message.event !== 'audio') return
      try {
        ready.push({ event: 'audio', data: JSON.parse(message.data) as SpeechAudio })
      } catch {
        bad = new Error('a speech event carries data that is not JSON')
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

/** The samples of a piece (`SpeechAudio.pcm`) as floats in [-1, 1). */
export function samplesOf(pcm: string): Float32Array {
  const raw = atob(pcm)
  const view = new DataView(new ArrayBuffer(raw.length))
  for (let i = 0; i < raw.length; i += 1) view.setUint8(i, raw.charCodeAt(i))
  const samples = new Float32Array(Math.floor(raw.length / 2))
  for (let i = 0; i < samples.length; i += 1) samples[i] = view.getInt16(i * 2, true) / 0x8000
  return samples
}
