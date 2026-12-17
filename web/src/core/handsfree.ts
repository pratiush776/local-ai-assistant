import { waitForInput } from './microphone'
import { encodeWav, joinSamples } from './wav'

/** The microphone's samples come through this module (public/tap-worklet.js). */
const TAP_URL = '/tap-worklet.js'

/** This much quiet after speech ends what the person was saying. */
export const SILENCE_MS = 900
/** Sound kept from before the speech was noticed, so its first sound is in the clip. */
export const LEAD_MS = 300
/** Speech shorter than this is a noise, not a message. */
const SHORTEST_SPEECH_MS = 250
/** This much loud sound in a row starts a message (a click or a tap is shorter). */
const ONSET_MS = 60
/** Quiet kept after the last sound of the message. */
export const TAIL_MS = 200
/** A message is cut off here, however long the person goes on. */
const LONGEST_MS = 30_000
/** Sound is loud when it is over this, and over `LOUDER` times the room's own level. */
const QUIETEST = 0.012
const LOUDER = 3.5

/**
 * Finds where a person starts and stops speaking in the microphone's blocks, by loudness
 * alone: speech starts after `ONSET_MS` of loud sound and ends after `SILENCE_MS` of quiet.
 * The room's own level is learnt from the quiet blocks, so a steady hum is not speech.
 * `feed` gives back the samples of a finished message (with `LEAD_MS` before it and
 * `TAIL_MS` after), or null.
 */
export class Endpointer {
  private readonly rate: number
  private lead: Float32Array[] = []
  private leadSamples = 0
  private clip: Float32Array[] | null = null
  private clipSamples = 0
  private loudRun = 0
  private voiced = 0
  private quiet = 0
  private room = 0.003

  constructor(sampleRate: number) {
    this.rate = sampleRate
  }

  /** True while a message is being gathered. */
  get hearing(): boolean {
    return this.clip !== null
  }

  /** Forgets what it holds: the next sound starts afresh. */
  reset(): void {
    this.lead = []
    this.leadSamples = 0
    this.clip = null
    this.clipSamples = 0
    this.loudRun = 0
    this.voiced = 0
    this.quiet = 0
  }

  feed(block: Float32Array): Float32Array | null {
    const ms = (samples: number) => (samples / this.rate) * 1000
    let sum = 0
    for (let i = 0; i < block.length; i += 1) sum += block[i] * block[i]
    const level = Math.sqrt(sum / Math.max(1, block.length))
    const loud = level > Math.max(QUIETEST, this.room * LOUDER)

    if (this.clip === null) {
      // Learn the room between utterances. Quiet syllables within a clip
      // would otherwise raise the threshold and cut off the last words.
      if (!loud) this.room += (level - this.room) * 0.05
      this.lead.push(block)
      this.leadSamples += block.length
      while (this.lead.length > 1 && ms(this.leadSamples - this.lead[0].length) >= LEAD_MS + ONSET_MS) {
        this.leadSamples -= this.lead.shift()!.length
      }
      this.loudRun = loud ? this.loudRun + block.length : 0
      if (ms(this.loudRun) < ONSET_MS) return null
      this.clip = this.lead
      this.clipSamples = this.leadSamples
      this.lead = []
      this.leadSamples = 0
      this.voiced = this.loudRun
      this.quiet = 0
      return null
    }

    this.clip.push(block)
    this.clipSamples += block.length
    if (loud) {
      this.voiced += block.length
      this.quiet = 0
    } else {
      this.quiet += block.length
    }
    const over = ms(this.clipSamples) >= LONGEST_MS
    if (ms(this.quiet) < SILENCE_MS && !over) return null
    const spoken = ms(this.voiced) >= SHORTEST_SPEECH_MS
    const samples = joinSamples(this.clip)
    const drop = Math.max(0, this.quiet - Math.round((TAIL_MS / 1000) * this.rate))
    this.reset()
    return spoken ? samples.subarray(0, samples.length - drop) : null
  }
}

/** How turning hands-free on went: `stopped` when it was turned off before it was on. */
export type HandsFreeStart = 'on' | 'denied' | 'failed' | 'stopped'

/** The microphone that hands-free leaves open (`HandsFree`), as the session uses it. */
export interface Listener {
  start(heard: (wav: Blob) => void, hearing: (now: boolean) => void, ended: () => void): Promise<HandsFreeStart>
  pause(): void
  resume(): void
  stop(): void
}

/**
 * The microphone left open: each thing the person says, ended by their own pause, is handed
 * to `heard` as a WAV clip. It listens only while not `pause`d (Splash is thinking or
 * talking), and `hearing` is told as a message starts and ends; `ended` is told when the
 * microphone stops by itself (unplugged, or taken away by the system). Its audio is its own:
 * it shares nothing with the held microphone. A `stop` while it is still starting wins: what
 * it was opening is closed.
 */
export class HandsFree implements Listener {
  private context: AudioContext | null = null
  private stream: MediaStream | null = null
  private paused = false
  private wasHearing = false
  /** Which start is the current one; a stop moves it on. */
  private starts = 0
  private starting: Promise<HandsFreeStart> | null = null
  /** Stop an acquired device even if the browser has suspended audio startup. */
  private stopOpening: (() => void) | null = null

  get on(): boolean {
    return this.stream !== null
  }

  start(heard: (wav: Blob) => void, hearing: (now: boolean) => void, ended: () => void): Promise<HandsFreeStart> {
    if (this.stream) return Promise.resolve('on')
    if (this.starting) return this.starting
    const start = ++this.starts
    const starting = this.open(start, heard, hearing, ended)
    this.starting = starting
    void starting.then(() => {
      if (this.starting === starting) this.starting = null
    })
    return starting
  }

  private async open(
    start: number,
    heard: (wav: Blob) => void,
    hearing: (now: boolean) => void,
    ended: () => void,
  ): Promise<HandsFreeStart> {
    let stream: MediaStream
    try {
      // The browser's own echo and noise handling: a headset's microphone hears the room.
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } })
    } catch (error) {
      const refused = error instanceof DOMException && ['NotAllowedError', 'SecurityError'].includes(error.name)
      return refused ? 'denied' : 'failed'
    }
    let context: AudioContext | null = null
    const controller = new AbortController()
    const shut = () => {
      controller.abort()
      stream.getTracks().forEach((track) => track.stop())
      void context?.close().catch(() => {})
    }
    if (start !== this.starts) {
      shut()
      return 'stopped'
    }
    this.stopOpening = shut
    try {
      context = new AudioContext()
      await context.resume()
      if (start !== this.starts) return 'stopped'
      await context.audioWorklet.addModule(TAP_URL)
      if (start !== this.starts) return 'stopped'
      const track = stream.getAudioTracks()[0]
      if (track?.muted) await waitForInput(track, controller.signal)
      if (start !== this.starts) return 'stopped'
      // A device lost during setup has already fired its ended event.
      if (!stream.active || !track || track.muted || track.readyState === 'ended') {
        shut()
        return 'failed'
      }
      const source = context.createMediaStreamSource(stream)
      const tap = new AudioWorkletNode(context, 'splash-tap')
      const endpointer = new Endpointer(context.sampleRate)
      const rate = context.sampleRate
      tap.port.onmessage = (message: MessageEvent<Float32Array>) => {
        if (this.paused || start !== this.starts) return
        const samples = endpointer.feed(message.data)
        if (endpointer.hearing !== this.wasHearing) {
          this.wasHearing = endpointer.hearing
          hearing(this.wasHearing)
        }
        if (samples) heard(new Blob([encodeWav(samples, rate)], { type: 'audio/wav' }))
      }
      // A mute yields silence, which could otherwise submit a half sentence.
      const lost = () => {
        if (this.stream === stream) ended()
      }
      track.addEventListener('mute', lost, { once: true })
      track.addEventListener('ended', lost, { once: true })
      this.reset = () => endpointer.reset()
      source.connect(tap)
      tap.connect(context.destination) // pulled by the graph; its output is silence
      this.context = context
      this.stream = stream
      this.paused = false
      return 'on'
    } catch {
      if (start !== this.starts) return 'stopped'
      shut()
      return 'failed'
    } finally {
      if (this.stopOpening === shut) this.stopOpening = null
    }
  }

  /** Stops listening for now: what was being gathered is dropped. */
  pause(): void {
    if (this.paused) return
    this.paused = true
    this.wasHearing = false
    this.reset()
  }

  resume(): void {
    this.paused = false
  }

  /** Closes the microphone, or the one still being opened. */
  stop(): void {
    this.starts += 1
    this.starting = null
    this.stopOpening?.()
    this.stopOpening = null
    this.stream?.getTracks().forEach((track) => track.stop())
    this.stream = null
    void this.context?.close().catch(() => {})
    this.context = null
    this.wasHearing = false
    this.reset = () => {}
  }

  private reset: () => void = () => {}
}

/** Hands-free as the screens see it: `off`, `listening` for the person, or `hearing` them. */
export type Free = 'off' | 'listening' | 'hearing'

/**
 * Hands-free for the whole page: it stays on as screens come and go (a new chat opening its
 * conversation), and what is heard goes to whichever message box is on screen (`handler`).
 * It is on only while its microphone really is open: a stop while it is starting keeps it
 * off, and a microphone that stops by itself turns it off. `fresh` from the moment it turns
 * on until it first hears the person, or turns off: the time its instruction is shown.
 */
export class HandsFreeSession {
  private readonly listener: Listener
  private readonly watchers = new Set<() => void>()
  private state: Free = 'off'
  private isFresh = false
  /** The message box on screen: it sends what was heard. */
  private handler: { heard: (wav: Blob) => void; interrupted?: () => void } | null = null

  constructor(listener: Listener = new HandsFree()) {
    this.listener = listener
  }

  /** `heard` gets what is heard from now on; the function returned takes it away again. */
  attach(heard: (wav: Blob) => void, interrupted?: () => void): () => void {
    const handler = { heard, interrupted }
    this.handler = handler
    return () => {
      if (this.handler === handler) this.handler = null
    }
  }

  subscribe = (watcher: () => void): (() => void) => {
    this.watchers.add(watcher)
    return () => {
      this.watchers.delete(watcher)
    }
  }

  current = (): Free => this.state

  fresh = (): boolean => this.isFresh

  async start(): Promise<HandsFreeStart> {
    const started = await this.listener.start(
      (wav) => this.handler?.heard(wav),
      (now) => {
        if (this.state !== 'off') this.set(now ? 'hearing' : 'listening')
      },
      () => {
        this.stop()
        this.handler?.interrupted?.()
      },
    )
    if (started === 'on') this.set('listening')
    return started
  }

  /** Turns it off, or keeps one still starting from turning on. */
  stop(): void {
    this.listener.stop()
    this.set('off')
  }

  /** Stops listening for now (Splash is thinking or talking). */
  pause(): void {
    this.listener.pause()
    if (this.state === 'hearing') this.set('listening')
  }

  resume(): void {
    this.listener.resume()
  }

  private set(state: Free): void {
    if (state === this.state) return
    const fresh = state === 'listening' ? this.state === 'off' || this.isFresh : false
    this.state = state
    this.isFresh = fresh
    for (const watcher of this.watchers) watcher()
  }
}

/** What hands-free says under the message box. */
export type FreeLine = 'instruction' | 'hearing' | 'waiting'

/**
 * The line hands-free shows under the message box, or none: nothing while it is off; while
 * Splash is busy with what was said (`busy`), that it is answering; while it hears the
 * person, that it does; listening, its instruction only while it is `fresh` (once, as it
 * turns on), and nothing after.
 */
export function freeLine(free: Free, fresh: boolean, busy: boolean): FreeLine | null {
  if (free === 'off') return null
  if (busy) return 'waiting'
  if (free === 'hearing') return 'hearing'
  return fresh ? 'instruction' : null
}

/** The page's one hands-free session. */
export const handsFree = new HandsFreeSession()
