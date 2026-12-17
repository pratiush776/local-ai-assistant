import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApi, type Api } from '../src/core/api'
import { VoiceLane, type Cue } from '../src/core/beat'
import { LiveTurns } from '../src/core/live'
import { Player, type PlayerContext } from '../src/core/player'
import { readSpeech, samplesOf, type SpeechEvent } from '../src/core/speech'
import { timingsLine, timingsOf } from '../src/core/stopwatch'
import type { TurnEvent } from '../src/core/types'
import { Voice, type Clip } from '../src/core/voice'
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

  it('carries the first piece, the breaks and the pauses; the line shows the breaks only', () => {
    const record = timingsOf({ ...marks, firstPieceMs: 480, gaps: 2, waits: 3, longestGapMs: 412.6, firstGapPiece: 7 })
    expect(record).toMatchObject({ first_piece_ms: 480, gaps: 2, waits: 3, longest_gap_ms: 413, first_gap_piece: 7 })
    expect(timingsLine(record)).toBe('words 0.2 s · first text 0.9 s · first sound 1.6 s · 2 breaks')
    expect(timingsLine({ ...record, gaps: 1 })).toBe('words 0.2 s · first text 0.9 s · first sound 1.6 s · 1 break')
    expect(timingsLine({ ...record, gaps: 0 })).toBe('words 0.2 s · first text 0.9 s · first sound 1.6 s')
  })

  it('carries how the microphone was opened', () => {
    expect(timingsOf({ press: 1000, capture: 1000, warm: true, prerollMs: 199.6, noiseSuppression: false })).toEqual({
      warm: true,
      preroll_ms: 200,
      noise_suppression: false,
      press_to_capture_ms: 0,
    })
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
    const played: string[][] = []
    const jobSpeech: string[] = []
    const api = {
      speech: async () => new Response(stream.body),
      speechPlayed: async (threadId: string, clientId: string) => {
        played.push([threadId, clientId])
      },
      jobSpeech: async (jobId: string) => {
        jobSpeech.push(jobId)
        return new Response(streamOf([speechEvent('end', {})]))
      },
      timings: async (record: unknown) => {
        records.push(record)
      },
    } as unknown as Api
    const voice = new Voice(api, () => {})
    await voice.press(() => {}, 24000)
    const lane = new VoiceLane()
    const cues: Cue[] = []
    lane.subscribe((cue) => cues.push(cue))
    voice.follow('t', lane)({ id: 1, event: 'turn', data: { thread_id: 't', client_id: 'c1' } }, 'c1')
    const send = async (data: unknown) => {
      const count = sources.length
      stream.push(speechEvent('audio', data))
      await vi.waitFor(() => expect(sources).toHaveLength(count + 1))
    }
    return { voice, context, sources, made, stream, records, send, played, jobSpeech, cues }
  }

  it("tells the turn's lane when a message's words start to sound, and when no more sound is coming", async () => {
    const now = Date.now()
    vi.spyOn(Date, 'now').mockReturnValue(now)
    try {
      const { send, stream, cues, context } = await speaking()
      await send({ ...piece(1, 'Closed Mail.', 500), event_id: 4 })
      await send(piece(2, '', 200)) // a later piece: no message starts here
      context.currentTime = 0.1
      await send({ ...piece(3, 'Mail is closed.', 300), event_id: 6 }) // after the two before it
      expect(cues).toEqual([
        { kind: 'sound', id: 4, at: now },
        { kind: 'sound', id: 6, at: now + 600 },
      ])
      stream.push(speechEvent('end', {}))
      await vi.waitFor(() => expect(cues.at(-1)).toEqual({ kind: 'off' }))
    } finally {
      vi.restoreAllMocks()
    }
  })

  it("tells the turn's lane that no sound is coming once the person stops it", async () => {
    const { voice, send, cues } = await speaking()
    await send({ ...piece(1, 'Closed Mail.', 500), event_id: 2 })
    voice.stopSpeaking()
    expect(cues.at(-1)).toEqual({ kind: 'off' })
  })

  it("tells the lane that no sound is coming when the turn's speech can not be opened", async () => {
    const voice = new Voice({ speech: async () => new Response(null, { status: 404 }) } as unknown as Api, () => {})
    const lane = new VoiceLane()
    const cues: Cue[] = []
    lane.subscribe((cue) => cues.push(cue))
    voice.follow('t', lane)({ id: 1, event: 'turn', data: { thread_id: 't', client_id: 'c1' } }, 'c1')
    await vi.waitFor(() => expect(cues).toEqual([{ kind: 'off' }]))
  })

  it('tells the backend once when it was stopped, so a picture waiting for it may start', async () => {
    const { voice, send, played } = await speaking()
    await send(piece(1, 'One here.', 480))
    expect(played).toEqual([])
    voice.stopSpeaking()
    await vi.waitFor(() => expect(played).toEqual([['t', 'c1']]))
    voice.stopSpeaking()
    expect(played).toHaveLength(1)
  })

  it('tells the backend when it finished playing', async () => {
    const { send, stream, played, sources } = await speaking()
    await send(piece(1, 'One here.', 100))
    stream.push(speechEvent('end', {}))
    await new Promise((resolve) => setTimeout(resolve, 10))
    expect(played).toEqual([]) // the speech still plays
    for (const source of sources) source.onended?.()
    await vi.waitFor(() => expect(played).toEqual([['t', 'c1']]))
  })

  it("reads what Splash says of an ended job aloud only in the chat on screen whose answers are, and not over speech", async () => {
    const { voice, jobSpeech } = await speaking()
    voice.speakJob('t', 'job_1') // the answer is still being said
    expect(jobSpeech).toEqual([])
    voice.stopSpeaking()
    voice.speakJob('u', 'job_1') // another chat
    expect(jobSpeech).toEqual([])
    voice.speakJob('t', 'job_1')
    await vi.waitFor(() => expect(jobSpeech).toEqual(['job_1']))

    const typed = await speaking()
    typed.voice.stopSpeaking()
    typed.voice.sent() // a message whose answer is not read aloud
    typed.voice.speakJob('t', 'job_2')
    expect(typed.jobSpeech).toEqual([])
  })

  it('opens the audio at the rate of the backend speech', async () => {
    const { made } = await speaking()
    expect(made).toEqual([{ sampleRate: 24000 }])
  })

  it('opens the audio at its own rate when the browser refuses that one', async () => {
    const { made } = await speaking({ refuseRate: true })
    expect(made).toEqual([{ sampleRate: 24000 }, undefined])
  })

  it('counts a late later piece of a sentence as a break, a late first piece as a pause', async () => {
    const { voice, context, sources, stream, records, send } = await speaking()

    await send(piece(1, 'One here.', 100)) // plays 0 to 0.1
    context.currentTime = 0.05
    await send(piece(2, '', 100)) // in time: 0.1 to 0.2
    context.currentTime = 0.5
    await send(piece(3, '', 100)) // the sound ran dry inside the sentence, 300 ms: 0.5 to 0.6
    context.currentTime = 0.55
    await send(piece(4, 'Two here.', 200)) // in time, a new sentence: 0.6 to 0.8
    context.currentTime = 1.2
    await send(piece(5, 'Three here.', 100)) // the next sentence was not ready, 400 ms: a pause
    context.currentTime = 1.5
    await send(piece(6, '', 100)) // ran dry again, 200 ms
    stream.push(speechEvent('end', {}))

    expect(sources.map((s) => s.startedAt)).toEqual([0, 0.1, 0.5, 0.6, 1.2, 1.5])
    await new Promise((resolve) => setTimeout(resolve, 10))
    expect(records).toEqual([]) // the speech still plays: not recorded yet
    expect(voice.current().speaking).toBe(true)

    for (const source of sources) source.onended?.()

    await vi.waitFor(() => expect(records).toHaveLength(1))
    expect(records[0]).toMatchObject({
      gaps: 2,
      waits: 1,
      longest_gap_ms: 400,
      first_gap_piece: 3,
      first_piece_ms: 100,
    })
    expect(voice.current().last).toEqual(records[0])
    expect(voice.current().speaking).toBe(false)
  })

  it('counts nothing for a piece up to 10 ms late', async () => {
    const { voice, context, records, send } = await speaking()

    await send(piece(1, 'One here.', 100)) // plays 0 to 0.1
    context.currentTime = 0.109
    await send(piece(2, '', 100)) // 9 ms late
    context.currentTime = 0.22
    await send(piece(3, 'Two here.', 100)) // 11 ms late: a pause
    voice.stopSpeaking()

    expect(records).toEqual([expect.objectContaining({ gaps: 0, waits: 1 })])
    expect(records[0]).not.toHaveProperty('first_gap_piece')
    expect((records[0] as { longest_gap_ms: number }).longest_gap_ms).toBe(11)
  })

  it('is recorded when it is stopped, with what was counted until then', async () => {
    const { voice, records, send } = await speaking()
    await send(piece(1, 'One here.', 480))

    voice.stopSpeaking()

    expect(records).toEqual([expect.objectContaining({ gaps: 0, waits: 0, first_piece_ms: 480 })])
    voice.stopSpeaking()
    expect(records).toHaveLength(1) // once
  })

  it("is the screens' last record only while its chat is on screen: it goes as the chat leaves, and one made by leaving is not shown", async () => {
    const { voice, records, send } = await speaking()
    voice.enter('t')
    await send(piece(1, 'One here.', 480))
    voice.leave('t') // the speech stops as the chat goes: recorded, not shown
    expect(records).toHaveLength(1)
    expect(voice.current().last).toBeNull()
  })

  it('goes when another chat enters the screen, and when a new message starts', async () => {
    const { voice, records, send } = await speaking()
    await send(piece(1, 'One here.', 480))
    voice.stopSpeaking()
    expect(voice.current().last).toEqual(records[0])
    voice.enter('t') // the same chat: it stays
    expect(voice.current().last).toEqual(records[0])
    voice.enter('u')
    expect(voice.current().last).toBeNull()

    const next = await speaking()
    await next.send(piece(1, 'One here.', 480))
    next.voice.stopSpeaking()
    expect(next.voice.current().last).not.toBeNull()
    next.voice.speakTyped(24000) // a typed message read aloud starts
    expect(next.voice.current().last).toBeNull()

    const typed = await speaking()
    await typed.send(piece(1, 'One here.', 480))
    typed.voice.stopSpeaking()
    expect(typed.voice.current().last).not.toBeNull()
    typed.voice.sent() // a typed message, not read aloud, is sent
    expect(typed.voice.current().last).toBeNull()

    const pressed = await speaking()
    await pressed.send(piece(1, 'One here.', 480))
    pressed.voice.stopSpeaking()
    void pressed.voice.press(() => {}, 24000) // a new spoken message starts
    expect(pressed.voice.current().last).toBeNull()
  })
})

describe('the sample line', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  /** A Voice over a faked audio context whose backend's preview stream the test writes. */
  function previewing() {
    const { context, sources } = fakeContext()
    vi.stubGlobal(
      'AudioContext',
      class {
        constructor() {
          return Object.assign(context, { resume: async () => {}, outputLatency: 0 })
        }
      },
    )
    const streams: ReturnType<typeof pushable>[] = []
    const signals: AbortSignal[] = []
    const records: unknown[] = []
    const api = {
      preview: async (signal: AbortSignal) => {
        const stream = pushable()
        streams.push(stream)
        signals.push(signal)
        return new Response(stream.body)
      },
      timings: async (record: unknown) => {
        records.push(record)
      },
    } as unknown as Api
    return { voice: new Voice(api, () => {}), context, sources, streams, signals, records }
  }

  it('plays as a spoken answer does, speaking until it is over, and keeps no stopwatch', async () => {
    const { voice, sources, streams, records } = previewing()

    const done = voice.preview(24000)
    expect(voice.current().speaking).toBe(true)
    await vi.waitFor(() => expect(streams).toHaveLength(1))
    streams[0].push(speechEvent('audio', piece(1, 'Hello, I am Nina.', 100)))
    await vi.waitFor(() => expect(sources).toHaveLength(1))
    streams[0].push(speechEvent('audio', piece(2, '', 100)))
    await vi.waitFor(() => expect(sources).toHaveLength(2))
    streams[0].push(speechEvent('end', {}))
    await done
    expect(voice.current().speaking).toBe(true) // still sounding

    for (const source of sources) source.onended?.()

    expect(voice.current().speaking).toBe(false)
    expect(voice.current().last).toBeNull()
    expect(records).toEqual([])
  })

  it('is ended by a new sample and by stopSpeaking', async () => {
    const { voice, sources, streams, signals } = previewing()

    void voice.preview(24000)
    await vi.waitFor(() => expect(streams).toHaveLength(1))
    streams[0].push(speechEvent('audio', piece(1, 'Hello.', 100)))
    await vi.waitFor(() => expect(sources).toHaveLength(1))

    void voice.preview(24000)
    expect(signals[0].aborted).toBe(true)
    expect(sources[0].stopped).toBe(true)
    await vi.waitFor(() => expect(streams).toHaveLength(2))
    streams[1].push(speechEvent('audio', piece(1, 'Hello again.', 100)))
    await vi.waitFor(() => expect(sources).toHaveLength(2))

    voice.stopSpeaking()
    expect(signals[1].aborted).toBe(true)
    expect(sources[1].stopped).toBe(true)
    expect(voice.current().speaking).toBe(false)
  })

  it('plays nothing, and stops speaking, when the backend can not speak', async () => {
    const { context } = fakeContext()
    vi.stubGlobal(
      'AudioContext',
      class {
        constructor() {
          return Object.assign(context, { resume: async () => {} })
        }
      },
    )
    const voice = new Voice({ preview: async () => new Response(null, { status: 404 }) } as unknown as Api, () => {})
    await voice.preview(null)
    expect(voice.current().speaking).toBe(false)
  })
})

/**
 * The microphone and its audio, faked: a context at 1 kHz (1 sample is 1 ms), the tap's
 * blocks sent by the test, the microphone's opening held back while `gate.held`.
 */
function microphoneRig(options: { state?: PermissionState; noiseSuppression?: boolean; muted?: boolean } = {}) {
  const permission = { state: options.state ?? 'granted', queries: 0 }
  const opened: { constraints: MediaStreamConstraints; tracks: (EventTarget & { stopped: boolean })[] }[] = []
  const taps: { port: { onmessage: ((message: { data: Float32Array }) => void) | null } }[] = []
  const gate = { held: false, waiting: [] as (() => void)[] }
  const { context } = fakeContext()
  const audio = Object.assign(context, {
    sampleRate: 1000,
    resume: async () => {},
    audioWorklet: { addModule: async () => {} },
    createMediaStreamSource: () => ({ context: audio, connect: () => {}, disconnect: () => {} }),
  })
  vi.stubGlobal(
    'AudioContext',
    class {
      constructor() {
        return audio
      }
    },
  )
  vi.stubGlobal(
    'AudioWorkletNode',
    class {
      port = { onmessage: null }
      constructor() {
        taps.push(this)
      }
      connect() {}
      disconnect() {}
    },
  )
  vi.stubGlobal('navigator', {
    permissions: {
      query: async () => {
        permission.queries += 1
        return permission
      },
    },
    mediaDevices: {
      getUserMedia: async (constraints: MediaStreamConstraints) => {
        const track = Object.assign(new EventTarget(), {
          muted: options.muted ?? false,
          stopped: false,
          stop() {
            this.stopped = true
          },
          getSettings: () => ({ noiseSuppression: options.noiseSuppression ?? false }),
        })
        opened.push({ constraints, tracks: [track] })
        if (gate.held) await new Promise<void>((resolve) => gate.waiting.push(resolve))
        return { getTracks: () => [track], getAudioTracks: () => [track] }
      },
    },
  })
  let now = 1000
  vi.spyOn(performance, 'now').mockImplementation(() => now)
  const records: Record<string, unknown>[] = []
  const api = {
    transcribe: async () => ({ text: 'Hello', ms: 5 }),
    speech: async () => new Response(streamOf([speechEvent('end', {})])),
    speechPlayed: async () => {},
    timings: async (record: Record<string, unknown>) => {
      records.push(record)
    },
  } as unknown as Api
  const voice = new Voice(api, () => {})
  return {
    voice,
    audio,
    permission,
    opened,
    taps,
    gate,
    records,
    /** The clock moves to `ms`. */
    at: (ms: number) => {
      now = ms
    },
    /** The microphone gives a block of `ms` of sound, every sample `value`. */
    sound: (ms: number, value: number) => taps.at(-1)!.port.onmessage?.({ data: new Float32Array(ms).fill(value) }),
    open: () => gate.waiting.splice(0).forEach((resolve) => resolve()),
    /** The spoken turn of the clip just released is over: its record is sent. */
    async recordOf(): Promise<Record<string, unknown>> {
      voice.follow('t', new VoiceLane())({ id: 1, event: 'turn', data: { thread_id: 't', client_id: 'c' } }, 'c')
      await vi.waitFor(() => expect(records).toHaveLength(1))
      return records[0]
    },
  }
}

/** The samples of a WAV clip, rounded to a tenth. */
async function clipSamples(clip: Clip): Promise<number[]> {
  if (clip.kind !== 'clip') throw new Error(`no clip: ${clip.kind}`)
  const view = new DataView(await clip.wav.arrayBuffer())
  return Array.from({ length: (view.byteLength - 44) / 2 }, (_, i) => Math.round((view.getInt16(44 + i * 2, true) / 0x8000) * 10) / 10)
}

/** Lets the promises waiting now run. */
const settled = () => new Promise((resolve) => setTimeout(resolve, 0))

describe('the microphone', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('warm, starts the clip at the press with the last 200 ms before it', async () => {
    const rig = microphoneRig()
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.taps).toHaveLength(1))
    expect(rig.opened).toHaveLength(1)
    rig.sound(100, 0.1)
    rig.sound(100, 0.2)
    rig.sound(100, 0.3) // the pre-roll keeps the last 200 ms: 0.2 and 0.3

    const listening = vi.fn()
    rig.at(2000)
    const started = rig.voice.press(listening, 24000)
    expect(listening).toHaveBeenCalledOnce() // at once, before any new sound
    expect(await started).toBe('capturing')
    rig.sound(100, 0.5)
    rig.sound(300, 0.6)
    rig.at(2500)
    const clip = await rig.voice.release()

    const samples = await clipSamples(clip)
    expect(samples).toHaveLength(600)
    expect([samples[0], samples[100], samples[200], samples[300]]).toEqual([0.2, 0.3, 0.5, 0.6])
    expect(rig.opened).toHaveLength(1) // the press opened nothing
    expect(rig.opened[0].tracks[0].stopped).toBe(false) // still warm
    expect(await rig.voice.transcribe((clip as { wav: Blob }).wav)).toBe('Hello')
    expect(await rig.recordOf()).toMatchObject({
      warm: true,
      preroll_ms: 200,
      noise_suppression: false,
      press_to_capture_ms: 0,
      held_ms: 500,
    })
  })

  it('cold, opens at the press and starts the clip at its first sound, then closes', async () => {
    const rig = microphoneRig()
    const listening = vi.fn()
    const started = rig.voice.press(listening, 24000)
    expect(rig.opened).toHaveLength(0) // asked first whether it may
    expect(await started).toBe('capturing')
    expect(rig.opened).toHaveLength(1)
    expect(listening).not.toHaveBeenCalled()
    rig.at(1080)
    rig.sound(100, 0.5)
    expect(listening).toHaveBeenCalledOnce()
    rig.sound(300, 0.6)
    rig.at(1600)
    const clip = await rig.voice.release()

    expect(await clipSamples(clip)).toHaveLength(400)
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
    expect(await rig.recordOf()).toMatchObject({
      warm: false,
      preroll_ms: 0,
      noise_suppression: false,
      press_to_capture_ms: 80,
    })
  })

  it('is opened with the noise suppression off, and records what the browser applied', async () => {
    const rig = microphoneRig({ noiseSuppression: true })
    rig.voice.warm(null)
    await vi.waitFor(() => expect(rig.taps).toHaveLength(1))
    void rig.voice.press(() => {}, null)
    rig.sound(400, 0.5)
    rig.at(1500)
    await rig.voice.release()

    expect(rig.opened[0].constraints).toEqual({ audio: { channelCount: 1, noiseSuppression: false } })
    expect(await rig.recordOf()).toMatchObject({ noise_suppression: true })
  })

  it('opens nothing on a warm-up unless the page may already use it, and asks the browser once', async () => {
    for (const state of ['prompt', 'denied'] as const) {
      const rig = microphoneRig({ state })
      rig.voice.warm(24000)
      await settled()
      rig.voice.warm(24000)
      rig.voice.warm(24000)
      await settled()
      expect(rig.opened, state).toHaveLength(0)
      expect(rig.permission.queries, state).toBe(1)
      vi.unstubAllGlobals()
    }
  })

  it('warm with no sound yet (the audio still asleep), tells listening at once and starts at the first block', async () => {
    const rig = microphoneRig()
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.taps).toHaveLength(1))
    const listening = vi.fn()
    expect(await rig.voice.press(listening, 24000)).toBe('capturing')
    expect(listening).toHaveBeenCalledOnce()
    rig.at(1030)
    rig.sound(400, 0.5)
    rig.at(1500)
    expect(await clipSamples(await rig.voice.release())).toHaveLength(400)
    expect(await rig.recordOf()).toMatchObject({ warm: true, preroll_ms: 0, press_to_capture_ms: 30 })
  })

  it('keeps exactly the last 200 ms when the blocks do not fall on it', async () => {
    const rig = microphoneRig()
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.taps).toHaveLength(1))
    rig.sound(150, 0.1)
    rig.sound(150, 0.2) // 300 ms: the last 50 of the first, all of the second
    void rig.voice.press(() => {}, 24000)
    rig.sound(400, 0.5)
    rig.at(1500)
    const samples = await clipSamples(await rig.voice.release())
    expect(samples).toHaveLength(600)
    expect([samples[0], samples[49], samples[50], samples[199], samples[200]]).toEqual([0.1, 0.1, 0.2, 0.2, 0.5])
  })

  it('warms once: a warm microphone warmed again opens nothing more', async () => {
    const rig = microphoneRig()
    rig.voice.warm(24000)
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.taps).toHaveLength(1))
    rig.voice.warm(24000)
    await settled()
    expect(rig.opened).toHaveLength(1)
  })

  it('cools: the tracks stop and the pre-roll goes', async () => {
    const rig = microphoneRig()
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.taps).toHaveLength(1))
    rig.sound(200, 0.2)

    rig.voice.cool()

    expect(rig.opened[0].tracks[0].stopped).toBe(true)
    expect(rig.taps[0].port.onmessage).toBeNull()
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.taps).toHaveLength(2))
    void rig.voice.press(() => {}, 24000)
    rig.sound(400, 0.5)
    rig.at(1500)
    expect(await clipSamples(await rig.voice.release())).toHaveLength(400) // none of the old pre-roll
  })

  it('cools by itself 5 s after the last warm call, and 5 s after a release', async () => {
    vi.useFakeTimers()
    const rig = microphoneRig()
    rig.voice.warm(24000)
    await vi.advanceTimersByTimeAsync(0)
    expect(rig.taps).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(4000)
    rig.voice.warm(24000) // the pointer moved: renewed
    await vi.advanceTimersByTimeAsync(4000)
    expect(rig.opened[0].tracks[0].stopped).toBe(false)
    await vi.advanceTimersByTimeAsync(1000)
    expect(rig.opened[0].tracks[0].stopped).toBe(true)

    rig.voice.warm(24000)
    await vi.advanceTimersByTimeAsync(0)
    void rig.voice.press(() => {}, 24000)
    await vi.advanceTimersByTimeAsync(10_000) // not while held
    expect(rig.opened[1].tracks[0].stopped).toBe(false)
    rig.sound(400, 0.5)
    rig.at(1500)
    await rig.voice.release()
    await vi.advanceTimersByTimeAsync(4999)
    expect(rig.opened[1].tracks[0].stopped).toBe(false)
    await vi.advanceTimersByTimeAsync(1)
    expect(rig.opened[1].tracks[0].stopped).toBe(true)
  })

  it('does not cool while held', async () => {
    const rig = microphoneRig()
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.taps).toHaveLength(1))
    void rig.voice.press(() => {}, 24000)
    rig.voice.cool()
    expect(rig.opened[0].tracks[0].stopped).toBe(false)
  })

  it.each([
    [150, 'short'],
    [500, 'missed'],
  ])('a %i ms press released during warm-up is %s', async (duration, kind) => {
    const rig = microphoneRig()
    rig.gate.held = true
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.opened).toHaveLength(1))
    void rig.voice.press(() => {}, 24000)
    rig.at(1000 + duration)
    const clip = rig.voice.release()
    rig.open()

    expect(await clip).toEqual({ kind })
    expect(rig.opened).toHaveLength(1) // the press joined the warm-up
    await vi.waitFor(() => expect(rig.taps).toHaveLength(1))
    expect(rig.opened[0].tracks[0].stopped).toBe(false) // warm, for the next press
  })

  it('a press during a warm-up captures once it came, not counted as warm', async () => {
    const rig = microphoneRig()
    rig.gate.held = true
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.opened).toHaveLength(1))
    const listening = vi.fn()
    const started = rig.voice.press(listening, 24000)
    rig.open()
    expect(await started).toBe('capturing')
    expect(listening).toHaveBeenCalledOnce()
    rig.at(1050)
    rig.sound(400, 0.5)
    rig.at(1500)
    expect(await clipSamples(await rig.voice.release())).toHaveLength(400)
    expect(await rig.recordOf()).toMatchObject({ warm: false, preroll_ms: 0, press_to_capture_ms: 50 })
  })

  it('a warm-up cooled before the microphone came closes it when it comes', async () => {
    const rig = microphoneRig()
    rig.gate.held = true
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.opened).toHaveLength(1))
    rig.voice.cool()
    rig.open()
    await vi.waitFor(() => expect(rig.opened[0].tracks[0].stopped).toBe(true))
    rig.gate.held = false
    void rig.voice.press(() => {}, 24000) // cold again: opens its own
    await vi.waitFor(() => expect(rig.opened).toHaveLength(2))
  })

  it('keeps the clip when the microphone is cooled as it is let go', async () => {
    const rig = microphoneRig()
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.taps).toHaveLength(1))
    rig.sound(200, 0.2)
    void rig.voice.press(() => {}, 24000)
    rig.sound(400, 0.5)
    rig.at(1500)
    const clip = rig.voice.release()
    rig.voice.cool() // the pointer left as it let go

    expect(await clipSamples(await clip)).toHaveLength(600)
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
  })

  it('counts the shortest hold from the press, not from the pre-roll', async () => {
    const rig = microphoneRig()
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.taps).toHaveLength(1))
    rig.sound(200, 0.2)
    void rig.voice.press(() => {}, 24000)
    rig.sound(200, 0.5)
    rig.at(1200)
    expect(await rig.voice.release()).toEqual({ kind: 'short' })
  })

  it.each(['discard', 'release'])('%s closes the held microphone while audio setup is pending', async (end) => {
    const rig = microphoneRig()
    let finish = () => {}
    const wait = new Promise<void>((resolve) => (finish = resolve))
    const loading = vi.spyOn(rig.audio.audioWorklet, 'addModule').mockImplementation(async () => {
      await wait
    })
    const starting = rig.voice.press(() => {}, 24000)
    await vi.waitFor(() => expect(loading).toHaveBeenCalledOnce())
    rig.at(1500)
    const ending = end === 'discard' ? rig.voice.discard() : rig.voice.release()
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
    finish()
    expect(await starting).toBe('released')
    if (end === 'release') expect(await ending).toEqual({ kind: 'missed' })
    expect(rig.taps).toHaveLength(0)
  })

  it('waits for the first unmute on the same microphone before listening', async () => {
    const rig = microphoneRig({ muted: true })
    const listening = vi.fn()
    const opening = rig.voice.press(listening, 24000)
    await settled()
    expect(rig.taps).toHaveLength(0)
    const track = rig.opened[0].tracks[0]
    Object.assign(track, { muted: false })
    track.dispatchEvent(new Event('unmute'))
    expect(await opening).toBe('capturing')
    expect(rig.opened).toHaveLength(1)
    rig.sound(400, 0.5)
    expect(listening).toHaveBeenCalledOnce()
    rig.at(1500)
    expect((await rig.voice.release()).kind).toBe('clip')
  })

  it('gives up on a persistently muted microphone and releases its track', async () => {
    vi.useFakeTimers()
    const rig = microphoneRig({ muted: true })
    const opening = rig.voice.press(() => {}, 24000)
    await vi.advanceTimersByTimeAsync(3100)
    expect(await opening).toBe('failed')
    expect(rig.taps).toHaveLength(0)
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
    expect(await rig.voice.release()).toEqual({ kind: 'none' })
  })

  it('a discard while waiting for unmute resolves immediately without reopening', async () => {
    const rig = microphoneRig({ muted: true })
    const opening = rig.voice.press(() => {}, 24000)
    await settled()
    rig.voice.discard()
    expect(await opening).toBe('released')
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
    expect(rig.taps).toHaveLength(0)
  })

  it('a release that beats the mute event drops the partial clip', async () => {
    const rig = microphoneRig()
    await rig.voice.press(() => {}, 24000)
    rig.sound(400, 0.5)
    rig.at(1500)
    Object.assign(rig.opened[0].tracks[0], { muted: true })
    expect(await rig.voice.release()).toEqual({ kind: 'missed' })
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
  })

  it.each(['ended', 'mute'])('an interrupted warm hold drops its clip on %s', async (event) => {
    const rig = microphoneRig()
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.taps).toHaveLength(1))
    const interrupted = vi.fn()
    await rig.voice.press(() => {}, 24000, interrupted)
    rig.sound(100, 0.5)
    rig.opened[0].tracks[0].dispatchEvent(new Event(event))
    expect(interrupted).toHaveBeenCalledOnce()
    expect(interrupted).toHaveBeenCalledWith(event === 'mute' ? 'muted' : 'ended')
    expect(rig.taps[0].port.onmessage).toBeNull()
    expect(await rig.voice.release()).toEqual({ kind: 'none' })
    expect(await rig.voice.press(() => {}, 24000)).toBe('capturing')
    expect(rig.opened).toHaveLength(2)
    rig.voice.discard()
  })

  it('a lost idle microphone discards pre-roll and a fresh hold opens a new device', async () => {
    const rig = microphoneRig()
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.taps).toHaveLength(1))
    rig.sound(200, 0.3)
    rig.opened[0].tracks[0].dispatchEvent(new Event('ended'))
    await rig.voice.press(() => {}, 24000)
    rig.sound(400, 0.6)
    rig.at(1500)
    expect(await clipSamples(await rig.voice.release())).toEqual(Array(400).fill(0.6))
  })

  it('a discarded hold keeps nothing and closes the microphone', async () => {
    const rig = microphoneRig()
    rig.voice.warm(24000)
    await vi.waitFor(() => expect(rig.taps).toHaveLength(1))
    void rig.voice.press(() => {}, 24000)
    rig.sound(400, 0.5)
    rig.voice.discard()
    await vi.waitFor(() => expect(rig.opened[0].tracks[0].stopped).toBe(true))
  })
})

describe('the voice read and the sample call', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('reads the voices, styles and paces, and has them empty where they are not given; a state it does not know is off', async () => {
    const answers = [
      {
        listen: true,
        speak: true,
        state: 'ready',
        sample_rate: 24000,
        voices: [{ name: 'nina', label: 'Nina' }, { name: 7 }],
        styles: ['warm', 3],
        paces: ['slow', 'fast'],
      },
      { listen: true, speak: false, state: 'sleeping', sample_rate: null },
    ]
    vi.stubGlobal('fetch', async () => Response.json(answers.shift()))
    const api = createApi('')

    expect(await api.voice()).toEqual({
      listen: true,
      speak: true,
      state: 'ready',
      sample_rate: 24000,
      voices: [{ name: 'nina', label: 'Nina' }],
      styles: ['warm'],
      paces: ['slow', 'fast'],
    })
    expect(await api.voice()).toEqual({
      listen: true,
      speak: false,
      state: 'off',
      sample_rate: null,
      voices: [],
      styles: [],
      paces: [],
    })
  })

  it('asks for the sample line as an event stream, with no body', async () => {
    const calls: [string, RequestInit][] = []
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      calls.push([url, init])
      return new Response(null)
    })
    const signal = new AbortController().signal
    await createApi('').preview(signal)
    expect(calls).toEqual([
      ['/v0/voice/preview', { method: 'POST', headers: { accept: 'text/event-stream' }, signal }],
    ])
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
      { text: 'Hi', client_id: 'c1', screen: null },
      { text: 'Hi', client_id: 'c2', speak: true, screen: null },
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
    const live = new LiveTurns(api, { turnStarted: vi.fn(), turnEnded: vi.fn(async () => {}), unreachable: vi.fn(), shown: vi.fn(), changed: vi.fn() })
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
