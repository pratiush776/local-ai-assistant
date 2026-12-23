import { Capture, type ListenResult } from '../src/core/capture'
import type { Voice } from '../src/core/voice'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  Endpointer,
  freeLine,
  HandsFreeSession,
  idleFiller,
  LEAD_MS,
  SILENCE_MS,
  TAIL_MS,
} from '../src/core/handsfree'

const RATE = 16000
const BLOCK = 128

/** `ms` of sound at `level` (a square wave, so its loudness is `level`), in the tap's blocks. */
function blocks(ms: number, level: number): Float32Array[] {
  const count = Math.round((ms / 1000) * RATE / BLOCK)
  return Array.from({ length: count }, () => Float32Array.from({ length: BLOCK }, (_, i) => (i % 2 ? level : -level)))
}

/** Feeds the blocks; the clips that came out, in ms. */
function run(endpointer: Endpointer, sound: Float32Array[]): number[] {
  const clips: number[] = []
  for (const block of sound) {
    const clip = endpointer.feed(block)
    if (clip) clips.push((clip.length / RATE) * 1000)
  }
  return clips
}

describe('the hands-free endpointer', () => {
  it('ends a message at the pause after it, keeping a little before and after', () => {
    const endpointer = new Endpointer(RATE)
    const clips = run(endpointer, [...blocks(1000, 0.001), ...blocks(1200, 0.2), ...blocks(SILENCE_MS + 200, 0.001)])
    expect(clips).toHaveLength(1)
    expect(clips[0]).toBeGreaterThan(1200 + LEAD_MS - 50)
    expect(clips[0]).toBeLessThan(1200 + LEAD_MS + TAIL_MS + 120)
    expect(endpointer.hearing).toBe(false)
  })

  it('does not end a message at a pause shorter than the silence it waits for', () => {
    const endpointer = new Endpointer(RATE)
    const sound = [...blocks(500, 0.001), ...blocks(600, 0.2), ...blocks(SILENCE_MS - 300, 0.001), ...blocks(600, 0.2)]
    expect(run(endpointer, sound)).toHaveLength(0)
    expect(endpointer.hearing).toBe(true)
    expect(run(endpointer, blocks(SILENCE_MS + 100, 0.001))).toHaveLength(1)
  })

  it('keeps a soft last word after quieter syllables in the same utterance', () => {
    const sound = [
      ...blocks(500, 0.001),
      ...blocks(560, 0.16),
      ...blocks(240, 0.011),
      ...blocks(400, 0.022),
      ...blocks(SILENCE_MS + 200, 0.001),
    ]
    const clips = run(new Endpointer(RATE), sound)
    expect(clips).toHaveLength(1)
    expect(clips[0]).toBeGreaterThanOrEqual(LEAD_MS + 560 + 240 + 400 + TAIL_MS - 10)
  })

  it('keeps the room threshold during speech even as the hum gets louder', () => {
    const sound = [
      ...blocks(900, 0.008),
      ...blocks(640, 0.16),
      ...blocks(SILENCE_MS + 200, 0.018), // above the fixed floor, below the learned threshold
    ]
    const clips = run(new Endpointer(RATE), sound)
    expect(clips).toHaveLength(1)
    expect(clips[0]).toBeLessThan(LEAD_MS + 640 + TAIL_MS + 10)
  })

  it('takes a click or a tap for noise, not a message', () => {
    const endpointer = new Endpointer(RATE)
    expect(run(endpointer, [...blocks(500, 0.001), ...blocks(30, 0.5), ...blocks(SILENCE_MS + 300, 0.001)])).toHaveLength(0)
    expect(run(endpointer, [...blocks(120, 0.5), ...blocks(SILENCE_MS + 300, 0.001)])).toHaveLength(0)
    expect(endpointer.hearing).toBe(false)
  })

  it('learns the room: a steady hum is not speech, and speech over it still is', () => {
    const endpointer = new Endpointer(RATE)
    expect(run(endpointer, blocks(6000, 0.008))).toHaveLength(0)
    expect(endpointer.hearing).toBe(false)
    expect(run(endpointer, [...blocks(900, 0.2), ...blocks(SILENCE_MS + 200, 0.008)])).toHaveLength(1)
  })

  it('never splits a long utterance at the old 30-second boundary', () => {
    const detector = new Endpointer(RATE)
    expect(run(detector, blocks(91000, 0.04))).toEqual([])
    expect(detector.finish()!.length).toBe(91 * RATE)
  })

  it('starts afresh after a reset', () => {
    const endpointer = new Endpointer(RATE)
    run(endpointer, [...blocks(300, 0.001), ...blocks(700, 0.2)])
    expect(endpointer.hearing).toBe(true)
    endpointer.reset()
    expect(endpointer.hearing).toBe(false)
    expect(run(endpointer, blocks(SILENCE_MS + 200, 0.001))).toHaveLength(0)
  })
})

function sessionRig(aec = true) {
  let next: ListenResult = { hearing: false, candidate: false, pending: false, partial: '', certain: '', reopened: false, final: null }
  const close = vi.fn()
  const device = {
    start: vi.fn(async () => 'on'),
    usable: true, settings: { echoCancellation: aec }, rate: RATE,
    receive: undefined as ((samples: Float32Array) => void) | undefined,
    lost: undefined as ((error: string) => void) | undefined,
    close,
  }
  const playback = {
    playing: false, speaking: false,
    echo: vi.fn(() => false),
    spokenWords: () => 'I found two events today',
    duck: vi.fn(),
    pauseOutput: vi.fn(),
    current: () => ({ speaking: playback.speaking }),
    stopSpeaking: vi.fn(() => { playback.speaking = playback.playing = false }),
  }
  const transport = {
    listen: vi.fn(async (_id: string, _seq: number, _mode: string, _body: ArrayBuffer, _finish: boolean) => next),
    closeListen: vi.fn(async (_id: string) => {}),
  }
  const voice = Object.assign(playback, {
    takeTap: () => ({ device, blocks: [] }),
    transport,
  }) as unknown as Voice
  const session = new HandsFreeSession()
  const heard = vi.fn()
  const interrupted = vi.fn()
  const onBarge = vi.fn()
  const saying = vi.fn()
  session.attach(heard, interrupted, onBarge, saying)
  return {
    voice, device, session, heard, interrupted, onBarge, saying, playback, transport,
    start: () => session.start(voice, true),
    tick: async (result: Partial<ListenResult> = {}) => {
      next = { hearing: false, candidate: false, pending: false, partial: '', certain: '', reopened: false, final: null, ...result }
      device.receive?.(new Float32Array(1024).fill(0.2))
      await Promise.resolve()
    },
  }
}

describe('idle hands-free input', () => {
  it.each(['Uh.', 'mm', 'Mmm…', 'Uhh?', 'Hmm!', 'Um.'])('drops standalone %s', text => {
    expect(idleFiller(text)).toBe(true)
  })
  it.each(['No', 'Yes.', 'Um, actually…', 'Uh-huh', 'Mm-hmm', 'Wait', 'Silence', 'Uh, stop'])('keeps %s intact', text => {
    expect(idleFiller(text)).toBe(false)
  })
})

describe('the hands-free session', () => {
  const final = { text: 'Friday at four', ms: 22, error: null }

  it('is on only after the device is ready, with instructions until speech begins', async () => {
    const rig = sessionRig()
    const { session } = rig
    const starting = rig.start()
    expect(session.current()).toBe('off')
    expect(await starting).toBe('on')
    expect([session.current(), session.fresh()]).toEqual(['listening', true])
    await rig.tick({ hearing: true, partial: 'Friday' })
    expect([session.current(), session.fresh()]).toEqual(['hearing', false])
    expect(session.details().partial).toBe('Friday')
    await rig.tick({ pending: true })
    expect(session.details().pending).toBe(true)
    expect(rig.heard).not.toHaveBeenCalled()
    await rig.tick({ final })
    expect(session.details().pending).toBe(false)
    expect(rig.heard).toHaveBeenCalledWith(expect.objectContaining(final))
    expect([session.current(), session.fresh()]).toEqual(['listening', false])
    session.stop()
    expect([session.current(), session.fresh()]).toEqual(['off', false])
    await rig.start()
    expect(session.fresh()).toBe(true)
  })

  it('pauses for correction with no open device and resumes on a fresh recognition stream', async () => {
    const { session, device, start, tick, transport, voice } = sessionRig()
    await start()
    await tick({ hearing: true, partial: 'Friday' })
    const first = transport.listen.mock.calls[0][0]
    session.pauseForReview()
    expect(session.current()).toBe('review')
    expect(session.details().partial).toBe('')
    expect(device.close).toHaveBeenCalledOnce()
    expect(transport.closeListen).toHaveBeenCalledWith(first)
    expect(voice.session).toBe(session)
    await tick()
    expect(transport.listen).toHaveBeenCalledTimes(1)
    await start()
    expect(session.current()).toBe('listening')
    await tick()
    expect(transport.listen.mock.calls[1][0]).not.toBe(first)
    session.stop()
    expect(voice.session).toBeUndefined()
  })

  it('stays off when stopped before an already requested microphone arrives', async () => {
    const { session, start, device } = sessionRig()
    const starting = start()
    session.stop()
    expect(await starting).toBe('stopped')
    expect(session.current()).toBe('off')
    expect(device.close).toHaveBeenCalledOnce()
  })

  it('ends and clears the server stream when a live microphone is lost', async () => {
    const { session, start, device, tick, interrupted, transport } = sessionRig()
    await start()
    await tick({ hearing: true, partial: 'unfinished' })
    device.lost?.('muted')
    expect(session.current()).toBe('off')
    expect(session.details().partial).toBe('')
    expect(interrupted).toHaveBeenCalledWith('muted')
    expect(transport.closeListen).toHaveBeenCalledWith(transport.listen.mock.calls[0][0])
  })

  it('stays off when permission is refused', async () => {
    const { session, start, device } = sessionRig()
    device.start.mockResolvedValue('denied')
    expect(await start()).toBe('denied')
    expect([session.current(), session.fresh()]).toEqual(['off', false])
  })

  it('notifies only on changes and starts a fresh sequence on cancel', async () => {
    const { session, start, tick, transport } = sessionRig()
    const changes = vi.fn()
    session.subscribe(changes)
    await start()
    await tick({ hearing: true })
    await tick({ hearing: true })
    session.cancel()
    await tick()
    session.stop()
    session.stop()
    expect(changes).toHaveBeenCalledTimes(4)
    expect(transport.listen.mock.calls.map(row => row[1])).toEqual([0, 1, 0])
    expect(transport.listen.mock.calls[2][0]).not.toBe(transport.listen.mock.calls[0][0])
  })

  it('keeps listening while decoding and flushes only on demand', async () => {
    const { session, start, tick, heard, transport } = sessionRig()
    await start()
    await tick({ hearing: true, partial: 'Thursday' })
    session.finish()
    await Promise.resolve()
    expect(transport.listen.mock.calls[1][4]).toBe(true)
    await tick({ pending: true, hearing: true, partial: 'Another' })
    expect(session.current()).toBe('hearing')
    await tick({ hearing: true, partial: 'Another thought', final })
    expect(session.details().partial).toBe('Another thought')
    expect(heard).toHaveBeenCalledTimes(1)
  })

  it('ducks for possible speech, restores after noise, interrupts on confirmed speech only', async () => {
    const { start, tick, playback, onBarge, heard } = sessionRig()
    await start()
    playback.speaking = playback.playing = true
    await tick({ candidate: true })
    expect(playback.duck).toHaveBeenLastCalledWith(true)
    expect(playback.stopSpeaking).not.toHaveBeenCalled()
    await tick()
    expect(playback.duck).toHaveBeenLastCalledWith(false)
    await tick({ hearing: true })
    await tick({ hearing: true, partial: 'Friday' })
    expect(playback.pauseOutput).toHaveBeenCalledWith(true)
    expect(onBarge).not.toHaveBeenCalled()
    expect(playback.stopSpeaking).not.toHaveBeenCalled()
    await tick({ pending: true })
    expect(playback.pauseOutput).toHaveBeenLastCalledWith(true)
    await tick({ final })
    expect(onBarge).toHaveBeenCalledOnce()
    expect(playback.stopSpeaking).toHaveBeenCalledOnce()
    expect(heard).toHaveBeenCalledWith(expect.objectContaining({ ...final, interrupt_ms: expect.any(Number) }))
  })

  it.each(['Ahem.', '[Coughing]', 'uh, um', '...', '', 'noise', 'Ah!', '(clears throat)'])(
    'resumes the reply after %s without submitting a message', async text => {
      const { start, tick, playback, onBarge, heard } = sessionRig()
      await start()
      playback.speaking = playback.playing = true
      await tick({ hearing: true })
      await tick({ hearing: true, partial: 'I' })
      await tick({ pending: true })
      await tick({ final: { ...final, text, error: text ? null : 'silence' } })
      expect(playback.pauseOutput.mock.calls).toEqual([[true], [false]])
      expect(playback.stopSpeaking).not.toHaveBeenCalled()
      expect(onBarge).not.toHaveBeenCalled()
      expect(heard).not.toHaveBeenCalled()
      expect(playback.playing).toBe(true)
    })

  it('resumes if a provisional transcript fails or is cancelled, including when output arrived late', async () => {
    const { session, start, tick, playback, heard } = sessionRig()
    await start()
    playback.speaking = true
    await tick({ hearing: true })
    playback.playing = true
    await tick({ pending: true })
    expect(playback.pauseOutput).toHaveBeenLastCalledWith(true)
    await tick({ final: { ...final, error: 'failed', text: '' } })
    expect(playback.pauseOutput).toHaveBeenLastCalledWith(false)
    await tick({ hearing: true })
    session.cancel()
    expect(playback.pauseOutput).toHaveBeenLastCalledWith(false)
    expect(playback.stopSpeaking).not.toHaveBeenCalled()
    expect(heard).not.toHaveBeenCalled()
  })

  it('bounds a wordless disturbance and still accepts a subsequent short correction', async () => {
    vi.useFakeTimers()
    try {
      const { start, tick, playback, heard } = sessionRig()
      await start()
      playback.speaking = playback.playing = true
      await tick({ hearing: true })
      vi.advanceTimersByTime(1400)
      await tick({ hearing: true })
      expect(playback.pauseOutput.mock.calls).toEqual([[true], [false]])
      await tick({ hearing: true, partial: 'Wait' })
      expect(playback.pauseOutput).toHaveBeenLastCalledWith(true)
      await tick({ final: { ...final, text: 'Um, wait.' } })
      expect(heard).toHaveBeenCalledOnce()
      expect(playback.stopSpeaking).toHaveBeenCalledOnce()
    } finally { vi.useRealTimers() }
  })

  it('suppresses playback repeats even if device echo cancellation leaked speech', async () => {
    const { start, tick, playback, heard } = sessionRig()
    await start()
    playback.speaking = playback.playing = true
    await tick({ hearing: true })
    await tick({ final: { ...final, text: 'Two events today.' } })
    expect(heard).not.toHaveBeenCalled()
    expect(playback.pauseOutput.mock.calls).toEqual([[true], [false]])
    expect(playback.stopSpeaking).not.toHaveBeenCalled()
    await tick({ hearing: true, partial: 'two events' })
    await tick({ final: { ...final, text: 'two events' } })
    expect(heard).not.toHaveBeenCalled()
    expect(playback.stopSpeaking).not.toHaveBeenCalled()
    await tick({ hearing: true })
    await tick({ final })
    expect(heard).toHaveBeenCalledOnce()
  })

  it('takes a short correction for the person’s even when Splash has just said the word', async () => {
    const { start, tick, playback, heard } = sessionRig()
    await start()
    playback.speaking = playback.playing = true
    playback.spokenWords = () => 'I found no appointments'
    await tick({ hearing: true })
    await tick({ final: { ...final, text: 'No.' } })
    expect(heard).toHaveBeenCalledWith(expect.objectContaining({ text: 'No.' }))
  })

  it('says when the words began, and compares them only with what Splash said shortly before', async () => {
    const clock = vi.spyOn(performance, 'now').mockReturnValue(10_000)
    const { start, tick, playback, heard } = sessionRig()
    const lately = vi.fn((_ms: number) => 'Add this reminder')
    Object.assign(playback, { spokenWords: lately })
    await start()
    playback.speaking = playback.playing = true
    await tick({ candidate: true })
    expect(lately).toHaveBeenLastCalledWith(2000)
    clock.mockReturnValue(10_400)
    await tick({ hearing: true, partial: 'sure' })
    expect(lately).toHaveBeenLastCalledWith(2400)
    clock.mockReturnValue(12_000)
    await tick({ final: { ...final, text: 'Sure.' } })
    expect(heard).toHaveBeenCalledWith(expect.objectContaining({ text: 'Sure.', began: 10_000 }))
    clock.mockRestore()
  })

  it('substitutes silence for matching playback or unsupported echo cancellation, tap interrupts immediately', async () => {
    const clock = vi.spyOn(performance, 'now').mockReturnValue(1000)
    for (const aec of [false, true]) {
      clock.mockReturnValue(1000)
      const { session, start, tick, playback, transport } = sessionRig(aec)
      await start()
      playback.speaking = playback.playing = true
      playback.echo.mockReturnValue(true)
      await tick()
      expect(session.details().protected).toBe(!aec)
      expect(new Int16Array(transport.listen.mock.calls[0][3]).every(sample => !sample)).toBe(true)
      session.interrupt()
      expect(playback.playing).toBe(false)
      clock.mockReturnValue(1120)
      await tick()
      expect(session.details().protected).toBe(!aec)
      expect(new Int16Array(transport.listen.mock.calls[1][3]).some(Boolean)).toBe(aec)
      clock.mockReturnValue(1250)
      await tick()
      expect(session.details().protected).toBe(false)
      expect(new Int16Array(transport.listen.mock.calls[2][3]).some(Boolean)).toBe(true)
    }
    clock.mockRestore()
  })
})


describe("hands-free's microphone", () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('stop releases the microphone while audio setup is pending', async () => {
    const stop = vi.fn()
    const close = vi.fn(async () => {})
    let finish = () => {}
    const wait = new Promise<void>((resolve) => (finish = resolve))
    const resume = vi.fn(() => wait)
    vi.stubGlobal('navigator', {
      mediaDevices: { getUserMedia: async () => ({ getTracks: () => [{ stop }] }) },
    })
    vi.stubGlobal('AudioContext', class {
      resume = resume
      close = close
    })
    const microphone = new Capture()
    const starting = microphone.start()
    await vi.waitFor(() => expect(resume).toHaveBeenCalledOnce())
    microphone.close()
    expect(stop).toHaveBeenCalledOnce()
    expect(close).toHaveBeenCalledOnce()
    finish()
    expect(await starting).toBe('stopped')
    expect(microphone.usable).toBe(false)
  })

  it('closes what it was opening when it is stopped before the microphone came, and is not on', async () => {
    let grant: (stream: unknown) => void = () => {}
    const stopped: string[] = []
    const stream = { getTracks: () => [{ stop: () => stopped.push('track'), addEventListener: () => {} }] }
    vi.stubGlobal('navigator', {
      mediaDevices: { getUserMedia: () => new Promise((resolve) => (grant = resolve)) },
    })
    const microphone = new Capture()
    const starting = microphone.start()
    // A second start while the first is under way is the same start: one microphone.
    expect(microphone.start()).toBe(starting)
    microphone.close()
    grant(stream)
    expect(await starting).toBe('stopped')
    expect(stopped).toEqual(['track'])
    expect(microphone.usable).toBe(false)
  })
})

describe('what is read along while the person speaks', () => {
  const words = ['', '', 'What is on', 'What is on my', 'What is on my list']
  async function says(rig: ReturnType<typeof sessionRig>) {
    for (const certain of words) await rig.tick({ hearing: true, partial: certain + ' and', certain })
  }

  it('is asked for as speech begins and at the first four certain words, in each turn', async () => {
    const rig = sessionRig()
    rig.session.patience = 'open'
    await rig.start()
    await rig.tick({ candidate: true })
    expect(rig.saying).not.toHaveBeenCalled()
    await says(rig)
    expect(rig.saying.mock.calls).toEqual([[''], ['What is on my']])
    await rig.tick({ final: { text: 'What is on my list and', ms: 22, error: null } })
    await says(rig)
    expect(rig.saying.mock.calls).toHaveLength(4)
  })

  it('is not asked for when the message waits for the person’s own send', async () => {
    const rig = sessionRig()
    await rig.start()
    await says(rig)
    expect(rig.saying).not.toHaveBeenCalled()
  })

  it('is not asked for while Splash may be hearing itself', async () => {
    const rig = sessionRig(false)
    rig.session.patience = 'open'
    rig.playback.playing = true
    await rig.start()
    await says(rig)
    expect(rig.session.details().protected).toBe(true)
    expect(rig.saying).not.toHaveBeenCalled()
  })

  it('is not asked for while the message before may be gone on with', async () => {
    const rig = sessionRig()
    rig.session.patience = 'open'
    await rig.start()
    const message = {
      text: 'Tell me', open: true, grow: vi.fn(), takeBack: vi.fn(async () => true),
      sendAgain: vi.fn(), letGo: vi.fn(), close: vi.fn(),
    }
    rig.session.sent(message as unknown as Parameters<typeof rig.session.sent>[0])
    await rig.tick({ hearing: true })
    await says(rig)
    expect(message.takeBack).toHaveBeenCalledOnce()
    expect(rig.saying).not.toHaveBeenCalled()
  })
})

describe("hands-free's line under the message box", () => {
  it('is nothing while hands-free is off, whatever else is so', () => {
    for (const fresh of [true, false]) for (const busy of [true, false]) expect(freeLine('off', fresh, busy)).toBeNull()
  })

  it('gives its instruction once, as it turns on, and nothing while it listens after that', () => {
    expect(freeLine('listening', true, false)).toBe('instruction')
    expect(freeLine('listening', false, false)).toBeNull()
  })

  it('says it hears the person, and that Splash is answering while it is busy with what was said', () => {
    expect(freeLine('hearing', false, false)).toBe('hearing')
    expect(freeLine('listening', true, true)).toBe('waiting')
    expect(freeLine('listening', false, true)).toBe('waiting')
  })
})
