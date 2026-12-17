import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  Endpointer,
  freeLine,
  HandsFree,
  HandsFreeSession,
  LEAD_MS,
  SILENCE_MS,
  TAIL_MS,
  type HandsFreeStart,
  type Listener,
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

  it('starts afresh after a reset', () => {
    const endpointer = new Endpointer(RATE)
    run(endpointer, [...blocks(300, 0.001), ...blocks(700, 0.2)])
    expect(endpointer.hearing).toBe(true)
    endpointer.reset()
    expect(endpointer.hearing).toBe(false)
    expect(run(endpointer, blocks(SILENCE_MS + 200, 0.001))).toHaveLength(0)
  })
})

/** A microphone for the session that the test opens, ends and hears through by hand. */
function fakeListener() {
  let open: ((started: HandsFreeStart) => void) | null = null
  const told: { hearing?: (now: boolean) => void; ended?: () => void } = {}
  const calls: string[] = []
  const listener: Listener = {
    start: (_heard, hearing, ended) => {
      calls.push('start')
      Object.assign(told, { hearing, ended })
      return new Promise((resolve) => {
        open = resolve
      })
    },
    pause: () => calls.push('pause'),
    resume: () => calls.push('resume'),
    stop: () => {
      calls.push('stop')
      // A start still under way is turned down, as HandsFree does.
      open?.('stopped')
      open = null
    },
  }
  return { listener, told, calls, opened: (started: HandsFreeStart = 'on') => open?.(started) }
}

describe('the hands-free session', () => {
  it('is on only once its microphone is open, its instruction fresh from then until it first hears the person', async () => {
    const { listener, told, opened } = fakeListener()
    const session = new HandsFreeSession(listener)
    const starting = session.start()
    expect(session.current()).toBe('off')
    opened()
    expect(await starting).toBe('on')
    expect([session.current(), session.fresh()]).toEqual(['listening', true])
    told.hearing?.(true)
    expect([session.current(), session.fresh()]).toEqual(['hearing', false])
    told.hearing?.(false)
    // Back to listening after the first message: the instruction is not shown again.
    expect([session.current(), session.fresh()]).toEqual(['listening', false])
    session.stop()
    expect([session.current(), session.fresh()]).toEqual(['off', false])
    // Turned on again, it is fresh again.
    const again = session.start()
    opened()
    await again
    expect([session.current(), session.fresh()]).toEqual(['listening', true])
  })

  it('stays off when it is stopped while its microphone is still opening', async () => {
    const { listener, opened } = fakeListener()
    const session = new HandsFreeSession(listener)
    const starting = session.start()
    session.stop()
    opened() // too late: the start was already turned down
    expect(await starting).toBe('stopped')
    expect(session.current()).toBe('off')
  })

  it('turns off when its microphone stops by itself', async () => {
    const { listener, told, calls, opened } = fakeListener()
    const session = new HandsFreeSession(listener)
    const starting = session.start()
    opened()
    await starting
    told.ended?.()
    expect(session.current()).toBe('off')
    expect(calls).toEqual(['start', 'stop'])
  })

  it('stays off when the microphone is refused', async () => {
    const { listener, opened } = fakeListener()
    const session = new HandsFreeSession(listener)
    const starting = session.start()
    opened('denied')
    expect(await starting).toBe('denied')
    expect([session.current(), session.fresh()]).toEqual(['off', false])
  })

  it('tells its watchers each change, and only changes', async () => {
    const { listener, told, opened } = fakeListener()
    const session = new HandsFreeSession(listener)
    let changes = 0
    session.subscribe(() => (changes += 1))
    const starting = session.start()
    opened()
    await starting
    told.hearing?.(true)
    told.hearing?.(true)
    session.pause()
    session.stop()
    session.stop()
    expect(changes).toBe(4) // on, hearing, listening, off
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
    const microphone = new HandsFree()
    const starting = microphone.start(() => {}, () => {}, () => {})
    await vi.waitFor(() => expect(resume).toHaveBeenCalledOnce())
    microphone.stop()
    expect(stop).toHaveBeenCalledOnce()
    expect(close).toHaveBeenCalledOnce()
    finish()
    expect(await starting).toBe('stopped')
    expect(microphone.on).toBe(false)
  })

  it('closes what it was opening when it is stopped before the microphone came, and is not on', async () => {
    let grant: (stream: unknown) => void = () => {}
    const stopped: string[] = []
    const stream = { getTracks: () => [{ stop: () => stopped.push('track'), addEventListener: () => {} }] }
    vi.stubGlobal('navigator', {
      mediaDevices: { getUserMedia: () => new Promise((resolve) => (grant = resolve)) },
    })
    const microphone = new HandsFree()
    const starting = microphone.start(() => {}, () => {}, () => {})
    // A second start while the first is under way is the same start: one microphone.
    expect(microphone.start(() => {}, () => {}, () => {})).toBe(starting)
    microphone.stop()
    grant(stream)
    expect(await starting).toBe('stopped')
    expect(stopped).toEqual(['track'])
    expect(microphone.on).toBe(false)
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
