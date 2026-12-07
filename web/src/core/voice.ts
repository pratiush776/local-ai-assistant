import type { Api } from './api'
import { Player } from './player'
import { readSpeech, samplesOf, type SpeechAudio } from './speech'
import { timingsOf, type Marks, type VoiceTimings } from './stopwatch'
import type { TurnEvent } from './types'
import { encodeWav, joinSamples } from './wav'

/** The shortest hold that is a message. */
export const SHORTEST_HOLD_MS = 300

/** The microphone's samples come through this module (public/tap-worklet.js). */
const TAP_URL = '/tap-worklet.js'

/**
 * How a press of the microphone began: capturing; the person was asked for the microphone
 * and allowed it (nothing is captured on that press); it was refused; it could not be
 * opened; or the hold was over before the microphone came.
 */
export type PressResult = 'capturing' | 'granted' | 'denied' | 'failed' | 'released'

/** What a hold gave: a clip of the person speaking, a hold too short to be one, or nothing. */
export type Clip = { kind: 'clip'; wav: Blob } | { kind: 'short' } | { kind: 'none' }

/** The microphone while it is held: the stream and the nodes it runs through. */
interface Capture {
  stream: MediaStream
  source: MediaStreamAudioSourceNode
  tap: AudioWorkletNode
  blocks: Float32Array[]
}

/** A spoken message's stopwatch, until its record is made. */
interface Watch extends Marks {
  recorded: boolean
}

/** The state the screens draw from: a spoken answer is playing (or on its way), and the last record. */
export interface VoiceState {
  speaking: boolean
  last: VoiceTimings | null
}

/**
 * The page's voice: the microphone held to talk, and the spoken answer played as it comes.
 * One `AudioContext` serves both; it is made or woken on a press, a gesture, which also
 * wakes the output device. Speech is a side channel beside the chat's live turn: a spoken
 * message's stream opens its speech once the backend has the message (`follow`), and only
 * while its chat is on screen (`enter`). `stopSpeaking` silences it at once and ignores
 * whatever of its stream comes late. The speech comes in pieces, each scheduled where the
 * one before it ends; a piece that starts later than that is a gap (the sound ran dry).
 * Each spoken turn's stopwatch shows at its first sound, and is sent to the backend when its
 * speech has finished playing or is stopped, so its gaps are counted; it is the screens'
 * last record for this session.
 */
export class Voice {
  private readonly api: Api
  private readonly listeners = new Set<() => void>()
  private state: VoiceState = { speaking: false, last: null }
  private context: AudioContext | null = null
  private player: Player | null = null
  private tapReady: Promise<void> | null = null
  private capture: Capture | null = null
  /** Which press this is; the microphone is held while `holding` is that press. */
  private presses = 0
  private holding = 0
  private starting: Promise<PressResult> = Promise.resolve('released')
  private watch: Watch | null = null
  /** The stopwatch of the speech playing or on its way, recorded when it is over. */
  private speech: Watch | null = null
  /** The chat on screen: only its speech plays. */
  private chat: string | null = null
  /** Which speech stream is the current one; a stop moves it on. */
  private generation = 0
  private abort: AbortController | null = null
  private streaming = false

  constructor(api: Api) {
    this.api = api
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  current = (): VoiceState => this.state

  /** The chat `threadId` is on screen. */
  enter(threadId: string): void {
    this.chat = threadId
  }

  /** The chat `threadId` left the screen: its speech stops. */
  leave(threadId: string): void {
    if (this.chat !== threadId) return
    this.chat = null
    this.stopSpeaking()
  }

  /**
   * The microphone is pressed: the context is made or woken, and the microphone opened.
   * The context is made at `sampleRate`, the backend's speech's, when it is known, so its
   * pieces play without being resampled one by one. `listening` is told when its first
   * samples come. The person is asked for the microphone the first time; that press
   * captures nothing.
   */
  press(listening: () => void, sampleRate: number | null): Promise<PressResult> {
    this.stopSpeaking()
    this.presses += 1
    this.holding = this.presses
    this.watch = { press: performance.now(), recorded: false }
    const watch = this.watch
    const context = this.wake(sampleRate)
    this.starting = this.open(context, this.presses, () => {
      watch.capture = performance.now()
      listening()
    })
    return this.starting
  }

  /**
   * A typed message whose answer is to be read aloud (Settings' spoken replies, "Always"):
   * what is being said stops, the context is made or woken (the send is a gesture), and the
   * message's turn is then followed as a spoken one's is (`follow`). It keeps no stopwatch:
   * that is for spoken turns, from the microphone's release.
   */
  speakTyped(sampleRate: number | null): void {
    this.stopSpeaking()
    this.watch = { press: performance.now(), recorded: true }
    this.wake(sampleRate)
  }

  /** The microphone is let go: the clip it captured, encoded. */
  async release(): Promise<Clip> {
    const released = performance.now()
    this.holding = 0
    const started = await this.starting
    const capture = this.capture
    this.close()
    if (started !== 'capturing' && started !== 'released') return { kind: 'none' }
    const watch = this.watch
    if (!watch || !capture || capture.blocks.length === 0) return { kind: 'short' }
    watch.release = released
    if (released - watch.press < SHORTEST_HOLD_MS) return { kind: 'short' }
    const rate = capture.source.context.sampleRate
    return { kind: 'clip', wav: new Blob([encodeWav(joinSamples(capture.blocks), rate)], { type: 'audio/wav' }) }
  }

  /** The hold was broken off (the window lost focus, the pointer was taken): nothing is kept. */
  discard(): void {
    this.holding = 0
    this.watch = null
    const starting = this.starting
    void starting.then(() => {
      if (this.starting === starting) this.close()
    })
  }

  /** The words of a clip; empty when none were heard or they could not be had. */
  async transcribe(wav: Blob): Promise<string> {
    const watch = this.watch
    try {
      const { text, ms } = await this.api.transcribe(wav)
      if (watch) Object.assign(watch, { words: performance.now(), sttMs: ms })
      return text.trim()
    } catch {
      return ''
    }
  }

  /**
   * Follows the turn of the spoken message just released in the chat `threadId`: its
   * speech is opened when the backend has the message, and its first text is timed. The
   * message is sent from that chat, or from the new-chat screen as it opens the chat, so
   * the chat is on screen from here (its screen may not have entered it yet).
   */
  follow(threadId: string): (event: TurnEvent, clientId: string) => void {
    this.chat = threadId
    const watch = this.watch
    return (event, clientId) => {
      if (!watch || watch !== this.watch) return // another press took over
      if (event.event === 'turn' && this.chat === threadId) void this.play(threadId, clientId, watch)
      if (event.event === 'delta' && watch.firstText === undefined) watch.firstText = performance.now()
    }
  }

  /** Silences the spoken answer at once, and closes its stream; its stopwatch is recorded. */
  stopSpeaking(): void {
    this.generation += 1
    this.abort?.abort()
    this.abort = null
    this.streaming = false
    this.player?.stop()
    this.update({ speaking: false })
    const speech = this.speech
    this.speech = null
    if (speech) this.record(speech)
  }

  private wake(sampleRate: number | null): AudioContext {
    this.context ??= openContext(sampleRate)
    void this.context.resume().catch(() => {})
    this.player ??= new Player(this.context, () => this.settle())
    return this.context
  }

  private async open(context: AudioContext, press: number, heard: () => void): Promise<PressResult> {
    const held = () => this.holding === press
    const asked = await permission()
    if (asked === 'denied') return 'denied'
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } })
    } catch (error) {
      const refused = error instanceof DOMException && ['NotAllowedError', 'SecurityError'].includes(error.name)
      return refused ? 'denied' : 'failed'
    }
    const release = () => stream.getTracks().forEach((track) => track.stop())
    if (asked === 'prompt') {
      release()
      return 'granted'
    }
    if (!held()) {
      release()
      return 'released'
    }
    try {
      this.tapReady ??= context.audioWorklet.addModule(TAP_URL)
      await this.tapReady
    } catch {
      this.tapReady = null
      release()
      return 'failed'
    }
    if (!held()) {
      release()
      return 'released'
    }
    const source = context.createMediaStreamSource(stream)
    const tap = new AudioWorkletNode(context, 'splash-tap')
    const capture: Capture = { stream, source, tap, blocks: [] }
    tap.port.onmessage = (message: MessageEvent<Float32Array>) => {
      if (capture.blocks.length === 0) heard()
      capture.blocks.push(message.data)
    }
    source.connect(tap)
    tap.connect(context.destination) // pulled by the graph; its output is silence
    this.capture = capture
    return 'capturing'
  }

  /** Lets the microphone go: its tracks stop, so it is on only while held. */
  private close(): void {
    const capture = this.capture
    this.capture = null
    if (!capture) return
    capture.tap.port.onmessage = null
    capture.source.disconnect()
    capture.tap.disconnect()
    capture.stream.getTracks().forEach((track) => track.stop())
  }

  private async play(threadId: string, clientId: string, watch: Watch): Promise<void> {
    this.stopSpeaking()
    const generation = this.generation
    const abort = new AbortController()
    this.abort = abort
    this.speech = watch
    this.streaming = true
    this.update({ speaking: true })
    try {
      const res = await this.api.speech(threadId, clientId, abort.signal)
      if (res.ok && res.body) {
        for await (const event of readSpeech(res.body)) {
          if (generation !== this.generation) return
          if (event.event === 'end') break
          this.hear(event.data, watch)
        }
      }
    } catch {
      // Stopped, or the stream broke: what was heard stays heard.
    }
    if (generation !== this.generation) return
    this.streaming = false
    this.abort = null
    this.settle()
  }

  private hear(audio: SpeechAudio, watch: Watch): void {
    const context = this.context
    if (!context || !this.player) return
    const ended = this.player.endsAt
    const at = this.player.play(samplesOf(audio.pcm), audio.sample_rate)
    if (watch.firstAudio !== undefined) {
      if (at > ended) watch.gaps = (watch.gaps ?? 0) + 1 // the sound ran dry before it
      return
    }
    const now = performance.now()
    const wait = Math.max(0, (at - context.currentTime) * 1000)
    Object.assign(watch, {
      firstAudio: now,
      firstSound: now + wait,
      firstSynthMs: audio.synth_ms,
      firstSentenceChars: audio.text.length,
      firstPieceMs: audio.audio_ms,
      gaps: 0,
      outputLatencyMs: context.outputLatency ? context.outputLatency * 1000 : undefined,
    })
    // The line shows at the first sound; the record is made when the speech is over.
    setTimeout(() => {
      if (!watch.recorded) this.update({ last: timingsOf(watch) })
    }, wait)
  }

  /** The turn's stopwatch is done: sent once, and kept as the last record. */
  private record(watch: Watch): void {
    if (watch.recorded) return
    watch.recorded = true
    const timings = timingsOf(watch)
    this.update({ last: timings })
    void this.api.timings(timings).catch(() => {})
  }

  /** Once nothing is left to play and no stream brings more, the speech is over: recorded. */
  private settle(): void {
    if (this.streaming || this.player?.playing) return
    this.update({ speaking: false })
    const speech = this.speech
    this.speech = null
    if (speech) this.record(speech)
  }

  private update(change: Partial<VoiceState>): void {
    const next = { ...this.state, ...change }
    if (next.speaking === this.state.speaking && next.last === this.state.last) return
    this.state = next
    for (const listener of this.listeners) listener()
  }
}

/** The page's audio, at `sampleRate` when it is known and the browser takes it. */
function openContext(sampleRate: number | null): AudioContext {
  if (sampleRate !== null) {
    try {
      return new AudioContext({ sampleRate })
    } catch {
      // a rate this browser does not open a context at: its own rate, resampled
    }
  }
  return new AudioContext()
}

/** Whether the page may use the microphone: asked already, refused, or to be asked. */
export async function permission(): Promise<PermissionState | 'unknown'> {
  try {
    return (await navigator.permissions.query({ name: 'microphone' as PermissionName })).state
  } catch {
    return 'unknown'
  }
}
