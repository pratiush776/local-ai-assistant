import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApi, type Api } from '../src/core/api'
import { LiveTurns } from '../src/core/live'
import { Player, type PlayerContext } from '../src/core/player'
import { readSpeech, samplesOf, type SpeechEvent } from '../src/core/speech'
import { timingsLine, timingsOf } from '../src/core/stopwatch'
import type { TurnEvent } from '../src/core/types'
import { Voice } from '../src/core/voice'
import { encodeWav, joinSamples } from '../src/core/wav'
import { sse, streamOf } from './helpers'

describe('the WAV encoder', () => {
  it('writes a 16-bit mono file at the rate the samples were captured at', () => {
    const wav = encodeWav(new Float32Array([0, 0.5, -0.5, 1, -1, 2, -2]), 48000)
    const view = new DataView(wav)
    const ascii = (at: number, length: number) =>
      String.fromCharCode(...new Uint8Array(wav, at, length))

    expect(wav.byteLength).toBe(44 + 7 * 2)
    expect([ascii(0, 4), ascii(8, 4), ascii(12, 4), ascii(36, 4)]).toEqual(['RIFF', 'WAVE', 'fmt ', 'data'])
    expect(view.getUint32(4, true)).toBe(36 + 14)
    expect(view.getUint16(20, true)).toBe(1) // PCM
    expect(view.getUint16(22, true)).toBe(1) // mono
    expect(view.getUint32(24, true)).toBe(48000)
    expect(view.getUint32(28, true)).toBe(96000)
    expect(view.getUint16(32, true)).toBe(2)
    expect(view.getUint16(34, true)).toBe(16)
    expect(view.getUint32(40, true)).toBe(14)
    const samples = Array.from({ length: 7 }, (_, i) => view.getInt16(44 + i * 2, true))
    // full scale both ways, and what is past it is clipped
    expect(samples).toEqual([0, 16384, -16384, 32767, -32768, 32767, -32768])
  })

  it('joins the blocks a capture gathered in order', () => {
    const joined = joinSamples([new Float32Array([1, 2]), new Float32Array([]), new Float32Array([3])])
    expect(Array.from(joined)).toEqual([1, 2, 3])
  })
})

describe('the stopwatch', () => {
  const marks = {
    press: 1000,
    capture: 1080.4,
    release: 3000,
    words: 3200,
    sttMs: 140,
    firstText: 3900,
    firstAudio: 4500,
    firstSound: 4600.6,
    firstSynthMs: 310,
    firstSentenceChars: 27,
    outputLatencyMs: 21.7,
  }

  it('measures from the release unless named otherwise, in whole ms', () => {
    expect(timingsOf(marks)).toEqual({
      press_to_capture_ms: 80,
      held_ms: 2000,
      release_to_words_ms: 200,
      stt_ms: 140,
      release_to_first_text_ms: 900,
      release_to_first_audio_ms: 1500,
      release_to_first_sound_ms: 1601,
      first_synth_ms: 310,
      first_sentence_chars: 27,
      output_latency_ms: 22,
    })
  })

  it('leaves out what was not measured', () => {
    expect(timingsOf({ press: 1000, release: 2500, words: 2700, sttMs: 90 })).toEqual({
      held_ms: 1500,
      release_to_words_ms: 200,
      stt_ms: 90,
    })
  })

  it('reads as one line in seconds', () => {
    expect(timingsLine(timingsOf(marks))).toBe('words 0.2 s · first text 0.9 s · first sound 1.6 s')
    expect(timingsLine({ release_to_words_ms: 240, release_to_first_text_ms: 1260 })).toBe(
      'words 0.2 s · first text 1.3 s',
    )
  })

  it('carries the first piece and the gaps, and shows the gaps only when there were any', () => {
    const record = timingsOf({ ...marks, firstPieceMs: 480, gaps: 2 })
    expect(record).toMatchObject({ first_piece_ms: 480, gaps: 2 })
    expect(timingsLine(record)).toBe('words 0.2 s · first text 0.9 s · first sound 1.6 s · 2 gaps')
    expect(timingsLine({ ...record, gaps: 1 })).toBe('words 0.2 s · first text 0.9 s · first sound 1.6 s · 1 gap')
    expect(timingsLine({ ...record, gaps: 0 })).toBe('words 0.2 s · first text 0.9 s · first sound 1.6 s')
  })
})

/** A context whose time the test moves, and the sources it made. */
function fakeContext() {
  const sources: {
    startedAt: number | null
    stopped: boolean
    duration: number
    onended: (() => void) | null
  }[] = []
  const context = {
    currentTime: 0,
    destination: {},
    createBuffer: (_channels: number, length: number, rate: number) => {
      const data = new Float32Array(length)
      return { duration: length / rate, getChannelData: () => data, data }
    },
    createBufferSource: () => {
      const source = {
        buffer: null as { duration: number } | null,
        startedAt: null as number | null,
        stopped: false,
        onended: null as (() => void) | null,
        get duration() {
          return this.buffer?.duration ?? 0
        },
        connect: () => {},
        start(at: number) {
          this.startedAt = at
        },
        stop() {
          this.stopped = true
        },
      }
      sources.push(source)
      return source
    },
  }
  return { context: context as unknown as PlayerContext & { currentTime: number }, sources }
}

describe('the player', () => {
  it('plays each sentence where the one before it ends, at once when nothing plays', () => {
    const { context, sources } = fakeContext()
    const drained = vi.fn()
    const player = new Player(context, drained)

    expect(player.play(new Float32Array(24000), 24000)).toBe(0) // one second
    context.currentTime = 0.25
    expect(player.play(new Float32Array(12000), 24000)).toBe(1) // after the first
    expect(sources.map((s) => s.startedAt)).toEqual([0, 1])
    expect(player.playing).toBe(true)

    sources[0].onended?.()
    expect(drained).not.toHaveBeenCalled()
    sources[1].onended?.()
    expect(drained).toHaveBeenCalledOnce()
    expect(player.playing).toBe(false)

    context.currentTime = 5
    expect(player.play(new Float32Array(10), 24000)).toBe(5) // the queue had run dry
  })

  it('stops everything scheduled at once, and starts afresh after', () => {
    const { context, sources } = fakeContext()
    const drained = vi.fn()
    const player = new Player(context, drained)
    player.play(new Float32Array(24000), 24000)
    player.play(new Float32Array(24000), 24000)

    player.stop()

    expect(sources.every((s) => s.stopped && s.onended === null)).toBe(true)
    expect(player.playing).toBe(false)
    expect(drained).not.toHaveBeenCalled()
    context.currentTime = 0.5
    expect(player.play(new Float32Array(10), 24000)).toBe(0.5)
  })

  it('puts the samples in the buffer at their own rate', () => {
    const { context } = fakeContext()
    const made = vi.spyOn(context, 'createBuffer')
    new Player(context, () => {}).play(new Float32Array([0.5, -0.5]), 16000)
    expect(made).toHaveBeenCalledWith(1, 2, 16000)
    const buffer = made.mock.results[0].value as unknown as { data: Float32Array }
    expect(Array.from(buffer.data)).toEqual([0.5, -0.5])
  })
})

/** Base64 of little-endian 16-bit samples, as the backend writes them. */
function pcm(samples: number[]): string {
  const view = new DataView(new ArrayBuffer(samples.length * 2))
  samples.forEach((sample, i) => view.setInt16(i * 2, sample, true))
  return btoa(String.fromCharCode(...new Uint8Array(view.buffer)))
}

const audio = (seq: number, text: string) => ({
  seq,
  sample_rate: 24000,
  pcm: pcm([0, 16384, -32768]),
  text,
  audio_ms: 0,
  synth_ms: 120,
  since_start_ms: 900,
})

const speechEvent = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`

describe('the speech stream', () => {
  it('reads its sentences, then its end, skipping what it does not know', async () => {
    const body = streamOf([
      speechEvent('audio', audio(1, 'One here.')).slice(0, 20),
      speechEvent('audio', audio(1, 'One here.')).slice(20) + ': waiting\n\n',
      speechEvent('other', {}),
      speechEvent('audio', audio(2, 'Two here.')),
      speechEvent('end', {}),
    ])
    const events: SpeechEvent[] = []
    for await (const event of readSpeech(body)) events.push(event)

    expect(events).toEqual([
      { event: 'audio', data: audio(1, 'One here.') },
      { event: 'audio', data: audio(2, 'Two here.') },
      { event: 'end' },
    ])
  })

  it('throws on data that is not JSON', async () => {
    const read = async () => {
      for await (const event of readSpeech(streamOf(['event: audio\ndata: {nope\n\n']))) void event
    }
    await expect(read()).rejects.toThrow('not JSON')
  })

  it('turns the samples into floats', () => {
    expect(Array.from(samplesOf(pcm([0, 16384, -32768, 32767])))).toEqual([0, 0.5, -1, 32767 / 32768])
  })
})

/** A byte stream the test writes to as it goes. */
function pushable() {
  const encoder = new TextEncoder()
  let controller!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c
    },
  })
  return { body, push: (text: string) => controller.enqueue(encoder.encode(text)), close: () => controller.close() }
}

/** A piece of `ms` of sound at 24 kHz, as the speech stream sends it. */
const piece = (seq: number, text: string, ms: number) => ({
  ...audio(seq, text),
  pcm: pcm(new Array<number>((24000 * ms) / 1000).fill(100)),
  audio_ms: ms,
})

describe('the spoken answer', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  /**
   * A Voice over a faked audio context (its time moved by the test) and a backend whose
   * speech stream the test writes; a press made (the microphone fails: no capture needed)
   * and the turn started, so the answer's speech is being read.
   */
  async function speaking(options: { refuseRate?: boolean } = {}) {
    const { context, sources } = fakeContext()
    const made: unknown[] = []
    class FakeAudioContext {
      constructor(init?: { sampleRate: number }) {
        made.push(init)
        if (init && options.refuseRate) throw new DOMException('rate', 'NotSupportedError')
        return Object.assign(context, { resume: async () => {}, outputLatency: 0 })
      }
    }
    vi.stubGlobal('AudioContext', FakeAudioContext)
    vi.stubGlobal('navigator', {
      permissions: { query: async () => ({ state: 'granted' }) },
      mediaDevices: {
        getUserMedia: async () => {
          throw new Error('no microphone here')
        },
      },
    })
    const stream = pushable()
    const records: unknown[] = []
    const api = {
      speech: async () => new Response(stream.body),
      timings: async (record: unknown) => {
        records.push(record)
      },
    } as unknown as Api
    const voice = new Voice(api)
    await voice.press(() => {}, 24000)
    voice.follow('t')({ id: 1, event: 'turn', data: { thread_id: 't', client_id: 'c1' } }, 'c1')
    const send = async (data: unknown) => {
      const count = sources.length
      stream.push(speechEvent('audio', data))
      await vi.waitFor(() => expect(sources).toHaveLength(count + 1))
    }
    return { voice, context, sources, made, stream, records, send }
  }

  it('opens the audio at the rate of the backend speech', async () => {
    const { made } = await speaking()
    expect(made).toEqual([{ sampleRate: 24000 }])
  })

  it('opens the audio at its own rate when the browser refuses that one', async () => {
    const { made } = await speaking({ refuseRate: true })
    expect(made).toEqual([{ sampleRate: 24000 }, undefined])
  })

  it('counts a gap each time a piece starts later than the one before it ended', async () => {
    const { voice, context, sources, stream, records, send } = await speaking()

    await send(piece(1, 'One here.', 100)) // plays 0 to 0.1
    context.currentTime = 0.05
    await send(piece(2, '', 100)) // in time: 0.1 to 0.2
    context.currentTime = 0.5
    await send(piece(3, '', 100)) // the sound ran dry: 0.5 to 0.6
    context.currentTime = 0.55
    await send(piece(4, 'Two here.', 200)) // in time, a new sentence: 0.6 to 0.8
    context.currentTime = 1.0
    await send(piece(5, '', 100)) // ran dry again
    stream.push(speechEvent('end', {}))

    expect(sources.map((s) => s.startedAt)).toEqual([0, 0.1, 0.5, 0.6, 1.0])
    await new Promise((resolve) => setTimeout(resolve, 10))
    expect(records).toEqual([]) // the speech still plays: not recorded yet
    expect(voice.current().speaking).toBe(true)

    for (const source of sources) source.onended?.()

    await vi.waitFor(() => expect(records).toHaveLength(1))
    expect(records[0]).toMatchObject({ gaps: 2, first_piece_ms: 100 })
    expect(voice.current().last).toEqual(records[0])
    expect(voice.current().speaking).toBe(false)
  })

  it('is recorded when it is stopped, with what was counted until then', async () => {
    const { voice, records, send } = await speaking()
    await send(piece(1, 'One here.', 480))

    voice.stopSpeaking()

    expect(records).toEqual([expect.objectContaining({ gaps: 0, first_piece_ms: 480 })])
    voice.stopSpeaking()
    expect(records).toHaveLength(1) // once
  })
})

describe('a spoken message', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('carries speak only when it was spoken', async () => {
    const bodies: unknown[] = []
    vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
      bodies.push(JSON.parse(init.body as string))
      return new Response(null, { status: 204 })
    })
    const api = createApi('')

    await api.send('t', 'Hi', 'c1')
    await api.send('t', 'Hi', 'c2', true)

    expect(bodies).toEqual([
      { text: 'Hi', client_id: 'c1' },
      { text: 'Hi', client_id: 'c2', speak: true },
    ])
  })

  it('is sent with speak, and its events are told with the client id it was sent with', async () => {
    const sent: { clientId: string; speak?: boolean }[] = []
    const api = {
      send: async (_id: string, _text: string, clientId: string, speak?: boolean) => {
        sent.push({ clientId, speak })
        return new Response(
          streamOf([
            sse(1, 'turn', { thread_id: 't', client_id: clientId }),
            sse(2, 'delta', { text: 'Hello' }),
            sse(3, 'done', { stopped: null }),
          ]),
          { headers: { 'content-type': 'text/event-stream' } },
        )
      },
      stop: async () => ({ stopped: true }),
    } as unknown as Api
    const live = new LiveTurns(api, { turnStarted: vi.fn(), turnEnded: vi.fn(async () => {}), unreachable: vi.fn() })
    const told: [TurnEvent['event'], string][] = []

    await live.send('t', 'Hi', 0, { speak: true, onEvent: (event, clientId) => told.push([event.event, clientId]) })
    await vi.waitFor(() => expect(told).toHaveLength(3))
    await live.send('t', 'Hi again', 1)

    const [spoken, typed] = sent
    expect(spoken.speak).toBe(true)
    expect(typed.speak).toBeUndefined()
    expect(told).toEqual([
      ['turn', spoken.clientId],
      ['delta', spoken.clientId],
      ['done', spoken.clientId],
    ])
  })
})
