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

  it('ducks on a candidate and rejects a quieter time-shifted copy of its playback', () => {
    const { context } = fakeContext()
    const target = vi.fn()
    Object.assign(context, { createGain: () => ({ connect() {}, gain: { setTargetAtTime: target } }) })
    const player = new Player(context, () => {})
    const waveform = (ms: number, hz: number) => Float32Array.from(
      { length: ms * 24 }, (_, i) => 0.6 * Math.sin(i * Math.PI * 2 * hz / 24000))
    player.play(waveform(400, 356), 24000)
    context.currentTime = 0.175
    player.duck(true)
    expect(target).toHaveBeenCalledWith(0.7, 0.175, 0.015)
    expect(player.echo(waveform(16, 356).map(v => v * 0.18), 24000)).toBe(true)
    expect(player.echo(waveform(16, 1000), 24000)).toBe(false)
    player.stop()
    expect(target).toHaveBeenLastCalledWith(1, 0.175, 0.015)
    expect(player.echo(waveform(16, 356), 24000)).toBe(false)
  })

  it('puts the samples in the buffer at their own rate', () => {
    const { context } = fakeContext()
    const made = vi.spyOn(context, 'createBuffer')
    new Player(context, () => {}).play(new Float32Array([0.5, -0.5]), 16000)
    expect(made).toHaveBeenCalledWith(1, 2, 16000)
    const buffer = made.mock.results[0].value as unknown as { data: Float32Array }
    expect(Array.from(buffer.data)).toEqual([0.5, -0.5])
  })

  it('keeps fast starts immediate and covers growing packets near real time', () => {
    // Libra's 6, 6, 8, 10, 12 frame schedule, rounded to milliseconds.
    const replay = (cost: number) => {
      const { context } = fakeContext()
      const player = new Player(context, () => {})
      const starts: number[] = []
      const breaks: number[] = []
      for (const ms of [480, 480, 640, 800, 960, 960]) {
        const synth = Math.round(ms * cost)
        if (starts.length) context.currentTime += synth / 1000
        const previous = player.endsAt
        const at = player.play(new Float32Array(ms * 24), 24000, synth)
        starts.push(at)
        if (previous && at - previous > 0.01) breaks.push(at - previous)
      }
      return { starts, breaks }
    }
    const fast = replay(0.6)
    expect(fast.starts[0]).toBe(0)
    expect(fast.breaks).toEqual([])
    const slow = replay(0.88)
    expect(slow.starts[0]).toBeCloseTo(0.132)
    expect(slow.breaks).toEqual([])
    expect(replay(1.4).starts[0]).toBeCloseTo(0.16)
  })

  it('combines small repeated shortages into one bounded recovery, then clears on stop', () => {
    const { context } = fakeContext()
    const player = new Player(context, () => {})
    const piece = new Float32Array(4800)
    player.play(piece, 24000, 220)
    context.currentTime = 0.32 // 40 ms late
    expect(player.play(piece, 24000, 240)).toBeCloseTo(0.4)
    context.currentTime = 0.56 // 40 ms late without the reserve
    expect(player.play(piece, 24000, 240)).toBeCloseTo(0.6)
    player.stop()
    expect(player.play(piece, 24000, 60)).toBe(0.56)
    context.currentTime = 0.79 // an isolated delay after a fast packet
    expect(player.play(piece, 24000, 230)).toBe(0.79)
  })

  it('buffers only a slow startup, leaving a normal continuation sample exact', () => {
    const { context } = fakeContext()
    const made = vi.spyOn(context, 'createBuffer')
    const player = new Player(context, () => {})
    const piece = new Float32Array(4800).fill(0.5)
    expect(player.play(piece, 24000, 800)).toBeCloseTo(0.08)
    context.currentTime = 0.21
    expect(player.play(piece, 24000, 210)).toBeCloseTo(0.28)
    expect(made.mock.results[1].value.getChannelData(0)[0]).toBe(0.5)
    context.currentTime = 0.6
    expect(player.play(piece, 24000, 350)).toBe(0.6)
    const recovered = made.mock.results[2].value.getChannelData(0)
    expect(recovered[0]).toBe(0)
    expect(recovered[80]).toBe(0.5)
    player.stop()
    expect(player.play(piece, 24000, 100)).toBe(0.6)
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
  synth_ms: 10,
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
  async function speaking(options: { refuseRate?: boolean; handsFree?: boolean } = {}) {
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
    const askedAgain: string[][] = []
    const api = {
      speech: async () => new Response(stream.body),
      speechPlayed: async (threadId: string, clientId: string) => {
        played.push([threadId, clientId])
      },
      jobSpeech: async (jobId: string) => {
        jobSpeech.push(jobId)
        return new Response(streamOf([speechEvent('end', {})]))
      },
      questionSpeech: async (threadId: string, requestId: string) => {
        askedAgain.push([threadId, requestId])
        return new Response(streamOf([speechEvent('end', {})]))
      },
      timings: async (record: unknown) => {
        records.push(record)
      },
    } as unknown as Api
    const voice = new Voice(api, () => {})
    if (options.handsFree) {
      voice.spoken({ text: 'hello', error: null, ms: 140, endpoint_ms: 640 }, 24000)
    } else await voice.press(performance.now(), () => {}, 24000)
    const lane = new VoiceLane()
    const cues: Cue[] = []
    lane.subscribe((cue) => cues.push(cue))
    voice.follow('t', lane)({ id: 1, event: 'turn', data: { thread_id: 't', client_id: 'c1' } }, 'c1')
    const send = async (data: unknown) => {
      const count = sources.length
      stream.push(speechEvent('audio', data))
      await vi.waitFor(() => expect(sources).toHaveLength(count + 1))
    }
    return { voice, context, sources, made, stream, records, send, played, jobSpeech, askedAgain, cues }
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

  it('tells the lane once a second of the answer has sounded, not counting the time it is held back', async () => {
    const { voice, context, send, cues } = await speaking()
    Object.assign(context, { suspend: async () => {} })
    const heard = () => cues.filter((cue) => cue.kind === 'heard')
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      await send({ ...piece(1, 'Let me check.', 700), event_id: 4 })
      await vi.advanceTimersByTimeAsync(5000)
      expect(heard(), 'only 0.7 s has come').toEqual([])
      await send(piece(2, '', 700))
      await vi.advanceTimersByTimeAsync(500)
      context.currentTime = 0.5
      voice.pauseOutput(true)
      await vi.advanceTimersByTimeAsync(5000)
      expect(heard(), 'held back').toEqual([])
      voice.pauseOutput(false)
      await vi.advanceTimersByTimeAsync(480)
      expect(heard(), 'half a second is missing').toEqual([])
      await vi.advanceTimersByTimeAsync(40)
      expect(heard()).toEqual([{ kind: 'heard', any: true }])
    } finally {
      vi.useRealTimers()
    }
  })

  it('tells the lane at the end of an answer shorter than a second, and when none of it was heard', async () => {
    for (const any of [true, false]) {
      const { voice, context, send, stream, sources, cues } = await speaking()
      if (any) {
        await send({ ...piece(1, 'Yes.', 400), event_id: 4 })
        stream.push(speechEvent('end', {}))
        await vi.waitFor(() => expect(cues.at(-1)).toEqual({ kind: 'off' }))
        context.currentTime = 0.4
        sources[0].onended?.()
      } else voice.stopSpeaking()
      expect(cues.filter((cue) => cue.kind === 'heard')).toEqual([{ kind: 'heard', any }])
    }
  })

  it('pauses only the output clock and keeps arrivals queued at the original sample offsets', async () => {
    const { voice, context, sources, stream, send, records, played } = await speaking()
    const suspend = vi.fn(async () => {})
    const resume = vi.fn(async () => {})
    Object.assign(context, { suspend, resume })
    expect(voice.current()).toMatchObject({ speaking: true, audible: false })
    await send(piece(1, 'One here.', 480))
    expect(voice.current().audible).toBe(true)
    context.currentTime = 0.125
    voice.pauseOutput(true)
    voice.pauseOutput(true)
    expect(voice.current()).toMatchObject({ speaking: true, audible: false })
    expect(suspend).toHaveBeenCalledOnce()
    await send(piece(2, '', 480))
    await send(piece(3, 'Two here.', 200))
    stream.push(speechEvent('end', {}))
    expect(sources.map(s => s.startedAt)).toEqual([0, 0.48, 0.96])
    expect(sources.some(s => s.stopped)).toBe(false)
    expect(played).toEqual([])
    expect(records).toEqual([])
    voice.pauseOutput(false)
    expect(resume).toHaveBeenCalledOnce()
    expect(voice.current().audible).toBe(true)
    for (const source of sources) source.onended?.()
    await vi.waitFor(() => expect(records).toHaveLength(1))
    expect(records[0]).toMatchObject({ gaps: 0, waits: 0 })
    expect(played).toHaveLength(1)
    expect(voice.current().audible).toBe(false)
  })

  it('records endpoint delay, recognition and a bounded playback lead in hands-free timing', async () => {
    const { voice, send, records } = await speaking({ handsFree: true })
    await send({ ...piece(1, 'First.', 100), synth_ms: 600 })
    await vi.waitFor(() => expect(voice.current().audible).toBe(true))
    voice.stopSpeaking()
    expect(records[0]).toMatchObject({ release_to_words_ms: 780, endpoint_ms: 640 })
    const t = records[0] as { release_to_first_audio_ms: number; release_to_first_sound_ms: number }
    expect(t.release_to_first_sound_ms - t.release_to_first_audio_ms).toBeCloseTo(80, -1)
  })

  it('counts the actual recovery silence and holds the same queued position through a pause', async () => {
    const { voice, context, sources, send, records } = await speaking()
    Object.assign(context, { suspend: async () => {} })
    await send({ ...piece(1, 'Go ahead.', 200), synth_ms: 220 })
    await vi.waitFor(() => expect(voice.current().audible).toBe(true))
    // The old onended has not run yet. A late packet starts after a new reserve.
    context.currentTime = 0.32
    await send({ ...piece(2, '', 200), synth_ms: 240 })
    voice.pauseOutput(true)
    await send({ ...piece(3, '', 200), synth_ms: 240 })
    expect(voice.current().audible).toBe(false)
    expect(sources[1].startedAt).toBeCloseTo(0.4)
    expect(sources[2].startedAt).toBeCloseTo(0.6)
    voice.pauseOutput(false)
    expect(voice.current().audible).toBe(false)
    voice.stopSpeaking()
    expect(records[0]).toMatchObject({ gaps: 1, first_gap_piece: 2, longest_gap_ms: 120 })
    expect(sources.every(source => source.stopped)).toBe(true)
  })

  it('never plays a cancelled paused reply after a new turn or a late resume', async () => {
    const { voice, context, send, sources, played } = await speaking()
    Object.assign(context, { suspend: async () => {} })
    await send(piece(1, 'One here.', 400))
    voice.pauseOutput(true)
    voice.stopSpeaking()
    voice.pauseOutput(false)
    expect(sources.every(source => source.stopped)).toBe(true)
    expect(voice.current()).toMatchObject({ audible: false, speaking: false })
    expect(played).toHaveLength(1)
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
    await vi.waitFor(() => expect(cues).toEqual([{ kind: 'off' }, { kind: 'heard', any: false }]))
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

  it('asks a question again over what it is saying, in the chat on screen only', async () => {
    const { voice, askedAgain } = await speaking()
    voice.askAgain('u', 'call_1')
    expect(askedAgain).toEqual([])
    voice.askAgain('t', 'call_1')
    await vi.waitFor(() => expect(askedAgain).toEqual([['t', 'call_1']]))
  })

  it('gives the sentences the microphone can have heard lately, each whole', async () => {
    const { voice, context, sources, send } = await speaking()
    await send(piece(1, 'Okay.', 500))
    await send(piece(2, 'Call the clinic, Thursday at nine.', 1200))
    await send(piece(3, 'Add this reminder?', 1200))
    const [, second, third] = sources.map(({ startedAt }) => startedAt!)
    context.currentTime = second + 0.3
    expect(voice.spokenWords(600)).toBe('Okay. Call the clinic, Thursday at nine.')
    context.currentTime = second + 1
    expect(voice.spokenWords(600)).toBe('Call the clinic, Thursday at nine.')
    context.currentTime = third + 0.3
    expect(voice.spokenWords(600)).toBe('Call the clinic, Thursday at nine. Add this reminder?')
  })

  it('retains the spoken-choice for an approval after an answer drains', async () => {
    const { voice, sources, send, stream } = await speaking()
    await send(piece(1, 'One here.', 480))
    stream.close()
    sources[0].onended?.()
    await vi.waitFor(() => expect(voice.current().speaking).toBe(false))
    expect(voice.canContinue('t')).toBe(true)
    expect(voice.canContinue('other')).toBe(false)
    voice.sent()
    expect(voice.canContinue('t')).toBe(false)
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

  it('distinguishes StrictMode re-entry from navigating to another thread before cleanup', async () => {
    const { voice, send, sources } = await speaking()
    await send(piece(1, 'Previous thread.', 480))
    voice.leave('t', true)
    voice.enter('t')
    await Promise.resolve()
    expect(sources[0].stopped).toBe(false)
    voice.leave('t', true)
    voice.enter('next')
    await Promise.resolve()
    expect(sources[0].stopped).toBe(true)
    expect(voice.canContinue('t')).toBe(false)
  })

  it('does not silence the next playback from a delayed cleanup', async () => {
    const { voice, send, sources } = await speaking()
    await send(piece(1, 'Previous thread.', 480))
    voice.leave('t', true)
    voice.enter('next')
    voice.preparePlayback(24000)
    voice.follow('next', new VoiceLane())({ id: 1, event: 'turn', data: { thread_id: 'next', client_id: 'z' } }, 'z')
    await Promise.resolve()
    expect(sources[0].stopped).toBe(true)
    expect(voice.canContinue('next')).toBe(true)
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
    next.voice.preparePlayback(24000) // a typed message read aloud starts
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
    void pressed.voice.press(performance.now(), () => {}, 24000) // a new spoken message starts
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
    state: 'running',
    onstatechange: null as null | (() => void),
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
  const flush = { ack: true, tail: true }
  vi.stubGlobal(
    'AudioWorkletNode',
    class {
      port = {
        onmessage: null as null | ((message: { data: Float32Array | string }) => void),
        postMessage: () => {
          if (flush.tail) this.port.onmessage?.({ data: new Float32Array(1) })
          if (flush.ack) this.port.onmessage?.({ data: 'flushed' })
        },
      }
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
    flush,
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

  it('never opens a microphone just for focus or for typed audio playback', async () => {
    const rig = microphoneRig()
    rig.voice.preparePlayback(24000)
    await settled()
    expect(rig.opened).toHaveLength(0)
    expect(rig.permission.queries).toBe(0)
  })

  it('cold, opens at the press and starts the clip at its first sound, then closes', async () => {
    const rig = microphoneRig()
    const listening = vi.fn()
    const started = rig.voice.press(performance.now(), listening, 24000)
    expect(rig.opened).toHaveLength(0) // asked first whether it may
    expect(await started).toBe('capturing')
    expect(rig.opened).toHaveLength(1)
    expect(listening).not.toHaveBeenCalled()
    rig.at(1080)
    rig.sound(100, 0.5)
    expect(listening).toHaveBeenCalledOnce()
    rig.sound(300, 0.6)
    rig.at(1600)
    const clip = await rig.voice.release(performance.now())

    expect(await clipSamples(clip)).toHaveLength(401) // includes the final sample from flush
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
    await rig.voice.press(performance.now(), () => {}, null)
    rig.sound(400, 0.5)
    rig.at(1500)
    await rig.voice.release(performance.now())
    expect(rig.opened[0].constraints).toEqual({ audio: { channelCount: 1, noiseSuppression: false, echoCancellation: true } })
    expect(await rig.recordOf()).toMatchObject({ noise_suppression: true })
  })

  it('a tap completed before the first permission grant can continue with its own device', async () => {
    const rig = microphoneRig({ state: 'prompt' })
    rig.gate.held = true
    const started = rig.voice.press(performance.now(), () => {}, 24000)
    await vi.waitFor(() => expect(rig.opened).toHaveLength(1))
    rig.at(1070)
    const released = rig.voice.release(performance.now())
    rig.at(4500)
    rig.open()
    expect(await started).toBe('capturing')
    expect(await released).toEqual({ kind: 'short' })
    const { device } = rig.voice.takeTap()
    expect(device.usable).toBe(true)
    device.close()
    expect(rig.opened).toHaveLength(1)
  })

  it('uses the whole held input when the detector is unavailable on the first packet', async () => {
    const rig = microphoneRig()
    Object.assign(rig.voice.transport, {
      listen: async () => { throw new Error('unavailable') },
      closeListen: async () => {},
    })
    await rig.voice.press(performance.now(), () => {}, 24000, undefined, true)
    rig.at(1400)
    rig.sound(300, 0.2)
    await settled()
    rig.sound(240, 0.6)
    const samples = await clipSamples(await rig.voice.release(performance.now()))
    expect(samples).toHaveLength(541)
    expect([samples[0], samples[539]]).toEqual([0.2, 0.6])
  })

  it('a click stays a click when the page is late to its release', async () => {
    const rig = microphoneRig()
    const closeListen = vi.fn(async () => {})
    Object.assign(rig.voice.transport, { listen: () => new Promise(() => {}), closeListen })
    await rig.voice.press(1000, () => {}, 24000, undefined, true)
    rig.sound(100, 0.4)
    rig.at(1900)
    rig.sound(200, 0.4) // the page, busy since the press, begins to send it as a hold
    expect(await rig.voice.release(1080)).toEqual({ kind: 'short' })
    expect(closeListen).toHaveBeenCalledOnce()
    const { device, blocks } = rig.voice.takeTap()
    expect(blocks.map(block => block.length)).toEqual([100, 200])
    device.close()
  })

  it('a tap hands its samples and device to hands-free without a second permission request', async () => {
    const rig = microphoneRig()
    await rig.voice.press(performance.now(), () => {}, 24000)
    rig.sound(100, 0.4)
    rig.at(1100)
    expect(await rig.voice.release(performance.now())).toEqual({ kind: 'short' })
    const { device, blocks } = rig.voice.takeTap()
    expect(device.usable).toBe(true)
    expect(blocks[0]).toHaveLength(100)
    expect(await device.start()).toBe('on')
    expect(rig.opened).toHaveLength(1)
    device.close()
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
  })

  it('a tap never leaves a microphone open if its composer goes away', async () => {
    vi.useFakeTimers()
    const rig = microphoneRig()
    await rig.voice.press(performance.now(), () => {}, 24000)
    rig.at(1080)
    expect(await rig.voice.release(performance.now())).toEqual({ kind: 'short' })
    await vi.advanceTimersByTimeAsync(300)
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
  })

  it('closes an abandoned device even if the microphone permission arrived late', async () => {
    const rig = microphoneRig()
    rig.gate.held = true
    const opening = rig.voice.press(performance.now(), () => {}, 24000)
    await vi.waitFor(() => expect(rig.opened).toHaveLength(1))
    rig.voice.discard()
    rig.open()
    expect(await opening).toBe('released')
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
  })

  it('a hold released before there is any sound never becomes a tap', async () => {
    const rig = microphoneRig()
    const started = rig.voice.press(performance.now(), () => {}, 24000)
    await started
    rig.at(1600)
    expect(await rig.voice.release(performance.now())).toEqual({ kind: 'missed' })
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
  })

  it.each(['discard', 'release'])('%s closes the held microphone while audio setup is pending', async (end) => {
    const rig = microphoneRig()
    let finish = () => {}
    const wait = new Promise<void>((resolve) => (finish = resolve))
    const loading = vi.spyOn(rig.audio.audioWorklet, 'addModule').mockImplementation(async () => {
      await wait
    })
    const starting = rig.voice.press(performance.now(), () => {}, 24000)
    await vi.waitFor(() => expect(loading).toHaveBeenCalledOnce())
    rig.at(1500)
    const ending = end === 'discard' ? rig.voice.discard() : rig.voice.release(performance.now())
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
    finish()
    expect(await starting).toBe('released')
    if (end === 'release') expect(await ending).toEqual({ kind: 'missed' })
    expect(rig.taps).toHaveLength(0)
  })

  it('waits for the first unmute on the same microphone before listening', async () => {
    const rig = microphoneRig({ muted: true })
    const listening = vi.fn()
    const opening = rig.voice.press(performance.now(), listening, 24000)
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
    expect((await rig.voice.release(performance.now())).kind).toBe('clip')
  })

  it('gives up on a persistently muted microphone and releases its track', async () => {
    vi.useFakeTimers()
    const rig = microphoneRig({ muted: true })
    const opening = rig.voice.press(performance.now(), () => {}, 24000)
    await vi.advanceTimersByTimeAsync(3100)
    expect(await opening).toBe('failed')
    expect(rig.taps).toHaveLength(0)
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
    expect(await rig.voice.release(performance.now())).toEqual({ kind: 'none' })
  })

  it('a discard while waiting for unmute resolves immediately without reopening', async () => {
    const rig = microphoneRig({ muted: true })
    const opening = rig.voice.press(performance.now(), () => {}, 24000)
    await settled()
    rig.voice.discard()
    expect(await opening).toBe('released')
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
    expect(rig.taps).toHaveLength(0)
  })

  it.each(['ack', 'tail'] as const)('rejects the prefix when the worklet loses the %s', async part => {
    vi.useFakeTimers()
    const rig = microphoneRig()
    rig.flush[part] = false
    await rig.voice.press(performance.now(), () => {}, null)
    rig.sound(300, 0.4)
    rig.at(1500)
    const clip = rig.voice.release(performance.now())
    await vi.advanceTimersByTimeAsync(1500)
    expect(await clip).toEqual({ kind: 'missed' })
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
  })

  it('closes the microphone when audio setup stays suspended', async () => {
    vi.useFakeTimers()
    const rig = microphoneRig()
    rig.audio.resume = () => new Promise<void>(() => {})
    const opening = rig.voice.press(performance.now(), () => {}, null)
    await vi.advanceTimersByTimeAsync(11000)
    expect(await opening).toBe('failed')
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
  })

  it.each(['no first block', 'stalled', 'interrupted'])('closes a live track on %s', async reason => {
    vi.useFakeTimers()
    const rig = microphoneRig()
    const lost = vi.fn()
    await rig.voice.press(performance.now(), () => {}, null, lost)
    if (reason !== 'no first block') rig.sound(300, 0.4)
    if (reason === 'interrupted') {
      rig.audio.state = 'interrupted'
      rig.audio.onstatechange?.()
    } else await vi.advanceTimersByTimeAsync(5100)
    expect(lost).toHaveBeenCalledWith('failed')
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
    expect(await rig.voice.release(performance.now())).toEqual({ kind: 'none' })
  })

  it('a release that beats the mute event drops the partial clip', async () => {
    const rig = microphoneRig()
    await rig.voice.press(performance.now(), () => {}, 24000)
    rig.sound(400, 0.5)
    rig.at(1500)
    Object.assign(rig.opened[0].tracks[0], { muted: true })
    expect(await rig.voice.release(performance.now())).toEqual({ kind: 'missed' })
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
  })

  it.each(['ended', 'mute'])('an interrupted hold drops its clip on %s', async (event) => {
    const rig = microphoneRig()
    const interrupted = vi.fn()
    await rig.voice.press(performance.now(), () => {}, 24000, interrupted)
    rig.sound(100, 0.5)
    rig.opened[0].tracks[0].dispatchEvent(new Event(event))
    expect(interrupted).toHaveBeenCalledOnce()
    expect(interrupted).toHaveBeenCalledWith(event === 'mute' ? 'muted' : 'ended')
    expect(rig.taps[0].port.onmessage).toBeNull()
    expect(await rig.voice.release(performance.now())).toEqual({ kind: 'none' })
    expect(await rig.voice.press(performance.now(), () => {}, 24000)).toBe('capturing')
    expect(rig.opened).toHaveLength(2)
    rig.voice.discard()
  })

  it('keeps revisable words out of the chat and returns only the final after a hold', async () => {
    const rig = microphoneRig()
    const listen = vi.fn(async (_id, _seq, mode, _bytes, finish) => {
      expect(mode).toBe('hold')
      return {
        candidate: false, hearing: !finish, pending: false, partial: finish ? '' : 'Thursday',
        final: finish ? { text: 'Friday', ms: 13, error: null } : null,
      }
    })
    const close = vi.fn(async () => {})
    Object.assign(rig.voice.transport, { listen, closeListen: close })
    await rig.voice.press(performance.now(), () => {}, null, undefined, true)
    rig.at(1400)
    rig.sound(170, 0.5)
    await settled()
    expect(rig.voice.current().partial).toBe('Thursday')
    expect(close).not.toHaveBeenCalled()
    expect(await rig.voice.release(performance.now())).toMatchObject({ kind: 'transcript', final: { text: 'Friday' } })
    expect(rig.voice.current().partial).toBe('')
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
    expect(close).toHaveBeenCalledOnce()
    expect(listen.mock.calls.filter(call => call[4])).toHaveLength(1)
  })

  it('cancelling a final already decoding suppresses its result', async () => {
    const rig = microphoneRig()
    const waiting = vi.fn()
    Object.assign(rig.voice.transport, {
      listen: async (_id: string, _seq: number, _mode: string, _pcm: ArrayBuffer, finish: boolean) => {
        if (finish) waiting()
        return { hearing: true, candidate: false, pending: true, partial: 'Draft', final: null }
      },
      closeListen: async () => {},
    })
    await rig.voice.press(performance.now(), () => {}, null, undefined, true)
    rig.at(1400)
    rig.sound(170, 0.5)
    const done = rig.voice.release(performance.now())
    await vi.waitFor(() => expect(waiting).toHaveBeenCalledOnce())
    rig.voice.discard()
    expect(await done).toEqual({ kind: 'none' })
    expect(rig.voice.current().partial).toBe('')
    expect(rig.opened[0].tracks[0].stopped).toBe(true)
  })

  it('a discarded hold keeps nothing and closes the microphone', async () => {
    const rig = microphoneRig()
    await rig.voice.press(performance.now(), () => {}, 24000)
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

  it('keeps a typed message typed even when read aloud', async () => {
    const bodies: unknown[] = []
    vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
      bodies.push(JSON.parse(init.body as string))
      return new Response(null, { status: 204 })
    })
    const api = createApi('')

    await api.send('t', 'Hi', 'c1')
    await api.send('t', 'Hi', 'c2', true)

    expect(bodies).toEqual([
      { text: 'Hi', client_id: 'c1', voice_input: false, screen: null },
      { text: 'Hi', client_id: 'c2', speak: true, voice_input: false, screen: null },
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
    const live = new LiveTurns(api, { turnStarted: vi.fn(), turnEnded: vi.fn(async () => 0), unreachable: vi.fn(), shown: vi.fn(), changed: vi.fn(), undone: vi.fn() })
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
