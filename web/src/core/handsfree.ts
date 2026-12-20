import { Capture, ListenStream, type ListenResult, type MicError, type VoiceFinal } from './capture'
import type { Voice } from './voice'
import { encodeWav, joinSamples } from './wav'

// Compatibility detector for servers without the streaming endpoint.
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
const SPEAKER_TAIL_MS = 240
/** Do not let a sustained noise hold an answer indefinitely. */
const UNCONFIRMED_MS = 1300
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
      this.lead = []
      this.leadSamples = 0
      this.voiced = this.loudRun
      this.quiet = 0
      return null
    }

    this.clip.push(block)
    if (loud) {
      this.voiced += block.length
      this.quiet = 0
    } else {
      this.quiet += block.length
    }
    return ms(this.quiet) >= SILENCE_MS ? this.finish() : null
  }

  finish(): Float32Array | null {
    if (!this.clip) return null
    const spoken = this.voiced * 1000 >= SHORTEST_SPEECH_MS * this.rate
    const samples = joinSamples(this.clip)
    const drop = Math.max(0, this.quiet - Math.round((TAIL_MS / 1000) * this.rate))
    this.reset()
    return spoken ? samples.subarray(0, samples.length - drop) : null
  }
}

/** How turning hands-free on went: `stopped` when it was turned off before it was on. */
export type HandsFreeStart = 'on' | 'denied' | 'failed' | 'stopped'

export type Free = 'off' | 'listening' | 'hearing' | 'review'

interface Details {
  partial: string
  pending: boolean
  /** Playback on a device without confirmed acoustic echo cancellation. */
  protected: boolean
}

interface Handler {
  heard: (final: VoiceFinal) => void
  interrupted?: (reason: MicError) => void
  onBarge?: () => void
}

const EMPTY: Details = { partial: '', pending: false, protected: false }

function normalized(text: string): string {
  return text.toLocaleLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()
}

// Only the whole utterance is classified. "Um, wait", "no", "stop" and
// other short spoken corrections must still be able to interrupt.
const NON_SPEECH = /^(?:(?:ahe+m+|u+h+|u+m+|e+r+m*|h+m+|m+m+|a+h+|cough(?:s|ing)?|sneez(?:e|es|ing)|throat clearing|clears throat|breathing|noise|silence|inaudible)(?: |$))+$/u
const CORRECTION = /^(?:no|yes|stop|pause|wait|cancel|repeat|hold on|go on|go back)$/u

// At rest, normal words like “silence” are valid requests. Ignore only a
// single hesitation, never an answer to a confirmation or part of a phrase.
export function idleFiller(text: string, confirming: boolean): boolean {
  return !confirming && /^(?:u+h+|u+m+|e+r+m*|h+m+|m+m+)$/u.test(normalized(text))
}

function matchesPlayback(words: string, playback: string): boolean {
  return !!words && !!playback && (' ' + normalized(playback) + ' ').includes(' ' + words + ' ')
}

/** The page owns one hands-free visit. It can follow the initial transition
 * into chat. Changing chats, cancellation and late API results cannot splice
 * one person's unfinished phrase into the next turn. */
export class HandsFreeSession {
  private readonly watchers = new Set<() => void>()
  private state: Free = 'off'
  private isFresh = false
  private value = EMPTY
  private voice?: Voice
  private device?: Capture
  private opening?: Promise<HandsFreeStart>
  private streaming = false
  private wire?: ListenStream
  private initialBlocks?: Float32Array[]
  private legacy?: Endpointer
  private handler?: Handler
  private blockedUntil = 0
  private playback = ''
  private pausedAt?: number
  private resumeTimer?: ReturnType<typeof setTimeout>
  private expired = false
  private beginning?: number
  private interrupted?: number
  private partialAt?: number
  private legacyQueue = Promise.resolve()
  private legacyPending = 0
  private legacyBytes = 0

  attach(heard: Handler['heard'], interrupted?: Handler['interrupted'], onBarge?: Handler['onBarge']): () => void {
    const handler = { heard, interrupted, onBarge }
    this.handler = handler
    return () => {
      if (this.handler === handler) this.handler = undefined
    }
  }

  subscribe = (watcher: () => void): (() => void) => {
    this.watchers.add(watcher)
    return () => { this.watchers.delete(watcher) }
  }

  current = (): Free => this.state
  fresh = (): boolean => this.isFresh
  details = (): Details => this.value

  start(voice: Voice, streaming = false): Promise<HandsFreeStart> {
    if (this.voice !== voice) this.stop()
    if (this.opening) return this.opening
    if (this.device) return Promise.resolve('on')
    const { device, blocks } = voice.takeTap()
    this.device = device
    this.voice = voice
    voice.session = this
    this.streaming = streaming
    device.lost = reason => this.lost(reason)
    const opening = device.start().then((status): HandsFreeStart => {
      if (this.device !== device) return 'stopped'
      this.opening = undefined
      if (status !== 'on' || !device.usable) {
        this.stop()
        return status === 'on' ? 'failed' : status
      }
      this.cancel()
      this.set('listening', EMPTY)
      device.receive = samples => this.receive(samples)
      for (const block of blocks) this.receive(block)
      return 'on'
    })
    this.opening = opening
    return opening
  }

  private receive(samples: Float32Array): void {
    const voice = this.voice
    const device = this.device
    if (!voice || !device) return
    // If output arrived in the middle of a phrase, hold it too. The device
    // may lack echo cancellation, so do this before masking microphone input.
    if (voice.playing && this.state === 'hearing' && !this.value.protected &&
        this.pausedAt === undefined && !this.expired)
      this.checkSpeech(this.value.partial)
    // No AEC guarantee on this route. Keep detector time aligned with silence
    // through playback and a short speaker tail. Tap-to-interrupt remains live.
    if (voice.playing && this.pausedAt === undefined &&
        (!this.streaming || device.settings?.echoCancellation !== true))
      this.blockedUntil = performance.now() + SPEAKER_TAIL_MS
    const blocked = performance.now() < this.blockedUntil
    if (blocked !== this.value.protected) this.set(this.state, { ...this.value, protected: blocked })
    const tail = this.pausedAt === undefined || performance.now() - this.pausedAt < SPEAKER_TAIL_MS
    if (blocked || (tail && voice.playing && voice.echo(samples, device.rate)))
      samples = new Float32Array(samples.length)
    if (this.wire) {
      this.initialBlocks?.push(samples)
      this.wire.feed(samples)
    } else if (this.legacy) {
      const clip = this.legacy.feed(samples)
      if (this.legacy.hearing) {
        this.legacyBytes += samples.length * 2
        if (this.legacyBytes > 9 * 1024 * 1024) return this.lost('failed')
      } else this.legacyBytes = 0
      if (clip) this.queueClip(clip)
      else if (!this.legacy.hearing && !this.legacyPending) this.clearTurn()
      if (this.legacy) this.set(this.legacy.hearing ? 'hearing' : 'listening', {
        ...this.value, pending: this.legacyPending > 0,
      })
    }
  }

  /** Voice activity is provisional. Keep the playback cursor, the network
   * stream and its queued packets until recognition has a usable final. */
  private checkSpeech(partial: string): void {
    const voice = this.voice
    if (!voice?.playing) return
    if (this.pausedAt === undefined) this.playback = voice.spokenWords()
    const words = normalized(partial)
    if (words && (NON_SPEECH.test(words) || (matchesPlayback(words, this.playback) && !CORRECTION.test(words)))) {
      this.resume()
      return
    }
    if (!words && this.expired) return
    if (this.pausedAt === undefined) {
      this.pausedAt = performance.now()
      voice.pauseOutput(true)
    }
    if (!words) this.limitPause()
    else {
      clearTimeout(this.resumeTimer)
      this.resumeTimer = undefined
    }
  }

  private limitPause(): void {
    if (this.resumeTimer !== undefined || this.pausedAt === undefined) return
    this.resumeTimer = setTimeout(() => {
      this.expired = true
      this.resume()
    }, UNCONFIRMED_MS)
  }

  private resume(): void {
    clearTimeout(this.resumeTimer)
    this.resumeTimer = undefined
    if (this.pausedAt !== undefined) this.voice?.pauseOutput(false)
    this.pausedAt = undefined
  }

  private result = (update: ListenResult): void => {
    const voice = this.voice
    if (!voice) return
    this.initialBlocks = undefined
    const { candidate, hearing, partial, pending, final } = update
    const now = performance.now()
    if (voice.playing && candidate) this.playback = voice.spokenWords()
    voice.duck(voice.playing && !this.value.protected && candidate && !hearing)
    if (candidate || hearing) this.beginning ??= now
    if (partial) this.partialAt ??= now
    if (hearing && !this.value.protected) this.checkSpeech(partial)
    else if (pending) this.limitPause()
    this.set(hearing ? 'hearing' : 'listening', {
      partial, pending, protected: this.value.protected,
    })
    if (final) this.accept(final)
    else if (!hearing && !pending && !candidate) this.clearTurn()
  }

  private accept(final: VoiceFinal): void {
    const words = normalized(final.text)
    const echo = matchesPlayback(words, this.playback)
    const speaking = this.voice?.current().speaking
    const overlap = speaking || !!this.playback || this.pausedAt !== undefined
    if (overlap && (final.error || !words || NON_SPEECH.test(words) || (echo && !CORRECTION.test(words)))) {
      this.clearTurn()
      return
    }
    if (speaking) this.interrupt()
    const first = this.partialAt !== undefined && this.beginning !== undefined
      ? Math.round(this.partialAt - this.beginning) : undefined
    const interrupt = this.interrupted
    this.clearTurn()
    // A correction such as “no” can be genuine even if it was also spoken
    // in the reply. Have the person review it before taking any action.
    this.handler?.heard({
      ...final, review: echo ? final.review ?? 'unclear' : final.review,
      first_partial_ms: first, interrupt_ms: interrupt,
    })
  }

  private queueClip(clip: Float32Array): void {
    if (this.legacyPending >= 4) return this.lost('offline')
    const detector = this.legacy
    this.legacyPending++
    this.set('listening', { ...this.value, pending: true })
    this.legacyQueue = this.legacyQueue.then(() => {
      if (detector === this.legacy) return this.transcribe(clip)
    })
  }

  private async transcribe(samples: Float32Array): Promise<void> {
    const detector = this.legacy
    const device = this.device
    const voice = this.voice
    if (!device || !voice || !detector) return
    try {
      const wav = new Blob([encodeWav(samples, device.rate)], { type: 'audio/wav' })
      const result = await voice.transport.transcribe(wav)
      if (detector !== this.legacy) return
      if (result === 'voice_off') {
        voice.unavailable()
        this.stop()
        return
      }
      this.accept({ ...result, review: null, error: result.text ? null : 'silence' })
    } catch {
      if (detector === this.legacy) this.lost('offline')
    } finally {
      if (detector === this.legacy) {
        this.legacyPending--
        this.set(this.state, { ...this.value, pending: this.legacyPending > 0 })
      }
    }
  }

  /** Only the audio is stopped. Web actions in flight keep their authoritative result. */
  interrupt(): void {
    if (!this.voice) return
    const start = performance.now()
    // Stop immediately, but don't feed the last queued speaker samples back
    // into the detector on unprotected routes. Preserve an ongoing utterance.
    if (this.voice.playing && this.state !== 'hearing' &&
        (!this.streaming || this.device?.settings?.echoCancellation !== true))
      this.blockedUntil = start + SPEAKER_TAIL_MS
    this.voice.stopSpeaking()
    this.interrupted = Math.round((this.pausedAt ?? start) - (this.beginning ?? start))
    this.set(this.state, { ...this.value, protected: start < this.blockedUntil })
    this.handler?.onBarge?.()
  }

  finish(): void {
    if (this.state !== 'hearing') return
    this.wire?.finish()
    const clip = this.legacy?.finish()
    if (clip) this.queueClip(clip)
  }

  /** Abandon a partial or pending phrase without reopening the microphone. */
  cancel(): void {
    this.reset()
    const device = this.device
    const voice = this.voice
    if (!device?.usable || !voice || this.opening) return
    if (this.streaming) {
      this.initialBlocks = []
      this.wire = new ListenStream(voice.transport, 'handsfree', device.rate, this.result, error => {
        if (error instanceof Error && error.message === 'voice_off') {
          voice.unavailable()
          this.stop()
        } else if (error instanceof Error && error.message === 'unavailable') {
          // Only change detectors while the complete beginning is available.
          // Never silently accept just the end of a phrase.
          const blocks = this.initialBlocks
          if (!blocks) return this.lost('failed')
          this.streaming = false
          this.cancel()
          for (const block of blocks) this.receive(block)
        } else this.lost('offline')
      })
    } else this.legacy = new Endpointer(device.rate)
    if (this.state !== 'off') this.set('listening', EMPTY)
  }

  private clearTurn(): void {
    this.resume()
    this.expired = false
    this.playback = ''
    this.beginning = this.partialAt = this.interrupted = undefined
  }

  private reset(): void {
    this.voice?.duck(false)
    this.wire?.close()
    this.wire = this.legacy = this.initialBlocks = undefined
    this.clearTurn()
    this.blockedUntil = 0
    this.legacyPending = this.legacyBytes = 0
    this.legacyQueue = Promise.resolve()
  }

  private lost(reason: MicError): void {
    this.stop()
    this.handler?.interrupted?.(reason)
  }

  /** Keep the conversation's mode, never a live microphone or recognition
   * buffer. A send gesture can open a new stream on this same visit. */
  pauseForReview(): void {
    if (this.state === 'off') return
    this.reset()
    this.device?.close()
    this.device = this.opening = undefined
    this.set('review', EMPTY)
  }

  stop(): void {
    this.reset()
    if (this.voice?.session === this) this.voice.session = undefined
    this.device?.close()
    this.device = this.voice = this.opening = undefined
    this.set('off', EMPTY)
  }

  private set(state: Free, value: Details): void {
    const detailChanged = this.value.partial !== value.partial || this.value.pending !== value.pending ||
      this.value.protected !== value.protected
    if (state === this.state && !detailChanged) return
    this.isFresh = state === 'listening' && (this.state === 'off' || this.isFresh)
    this.state = state
    if (detailChanged) this.value = value
    for (const watcher of this.watchers) watcher()
  }
}

export type FreeLine = 'instruction' | 'hearing' | 'waiting'

export function freeLine(free: Free, fresh: boolean, busy: boolean): FreeLine | null {
  if (free === 'off' || free === 'review') return null
  if (free === 'hearing') return 'hearing'
  if (busy) return 'waiting'
  return fresh ? 'instruction' : null
}

export const handsFree = new HandsFreeSession()
