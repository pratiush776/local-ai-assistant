import { isVoiceOff, type Api } from './api'
import type { VoiceLane } from './beat'
import { waitForInput } from './microphone'
import { Player } from './player'
import { readSpeech, samplesOf, type SpeechAudio } from './speech'
import { timingsOf, type Marks, type VoiceTimings } from './stopwatch'
import type { TurnEvent } from './types'
import { encodeWav, joinSamples } from './wav'

/** The shortest hold that is a message. */
const SHORTEST_HOLD_MS = 300

/** How much sound from before a press a warm microphone keeps, to start the clip with. */
const PREROLL_MS = 200

/** A warm microphone closes after this long without a press: from its last warm call or release. */
const WARM_IDLE_MS = 5000

/** A piece that starts later than this after the one before it ended is late. */
const LATE_MS = 10

/** The microphone's samples come through this module (public/tap-worklet.js). */
const TAP_URL = '/tap-worklet.js'

/**
 * How the microphone is opened. The browser's noise suppression is tuned for calls and eats
 * the starts of words, so it is asked off; echo cancellation and gain are the browser's.
 */
export const MICROPHONE: MediaTrackConstraints = { channelCount: 1, noiseSuppression: false }

/**
 * How a press of the microphone began: capturing; the person was asked for the microphone
 * and allowed it (nothing is captured on that press); it was refused; it could not be
 * opened; or the hold was over before the microphone came.
 */
export type PressResult = 'capturing' | 'granted' | 'denied' | 'failed' | 'released'

// A short tap enables hands-free. A hold that missed the sound must never act as a tap.
export type Clip = { kind: 'clip'; wav: Blob } | { kind: 'short' } | { kind: 'missed' } | { kind: 'none' }

/**
 * The open microphone: the stream and the nodes it runs through. Its blocks go to one place
 * at a time: while it is held, to the clip; while it is warm and nobody holds it, to the
 * pre-roll, which keeps only its last `PREROLL_MS`.
 */
interface Microphone {
  stream: MediaStream
  source: MediaStreamAudioSourceNode
  tap: AudioWorkletNode
  /** What the browser applied of `noiseSuppression`. */
  noiseSuppression: boolean | undefined
  /** Opened by a press (closed at its release) or by a warm-up (kept warm after it). */
  opened: 'press' | 'warm-up'
  held: boolean
  /** The clip while held; the pre-roll while not. */
  blocks: Float32Array[]
  /** The samples in `blocks`. */
  samples: number
  /** Told on the first block of a hold that started with no sound in hand. */
  heard: (() => void) | null
}

/** A spoken message's stopwatch, until its record is made; `chat` once its turn is followed. */
interface Watch extends Marks {
  recorded: boolean
  chat?: string
}

/**
 * The state the screens draw from: a spoken answer is playing (or on its way), and the last
 * record of the chat on screen (none on the new-chat screen, and none once a new message
 * starts).
 */
export interface VoiceState {
  speaking: boolean
  last: VoiceTimings | null
}

/**
 * The page's voice: the microphone held to talk, and the spoken answer played as it comes.
 * One `AudioContext` serves both; it is made or woken on a press, a gesture, which also
 * wakes the output device.
 *
 * Where the pointer can hover, the microphone is opened before the press (`warm`), so the
 * start of what is said is not lost to its opening: a warm microphone keeps the last
 * `PREROLL_MS` of sound in the page, and a press starts the clip with it. It closes (`cool`)
 * when the pointer leaves, and by itself after `WARM_IDLE_MS` without a press. A press on a
 * cold microphone opens it then; it closes again at the release.
 *
 * Speech is a side channel beside the chat's live turn: a spoken message's stream opens its
 * speech once the backend has the message (`follow`), and only while its chat is on screen
 * (`enter`). `stopSpeaking` silences it at once and ignores whatever of its stream comes
 * late. The speech comes in pieces, each scheduled where the one before it ends; a later
 * piece of a sentence that starts late is a break (the sound ran dry), a sentence's first
 * piece that starts late a pause (the next sentence was not ready). Each spoken turn's
 * stopwatch shows at its first sound, and is sent to the backend when its speech has
 * finished playing or is stopped, so its breaks are counted. It is the screens' last record
 * only while the chat it measured is on screen: it goes when that chat leaves the screen,
 * another enters, or a new message starts (a press, or any message sent: `sent`). The
 * sample line of Settings (`preview`) plays the same way, untimed.
 *
 * A clip's words or the sample line refused because voice is not switched on and ready
 * (`voice_off`) is no error: `off` is told, so the page reads again what voice can do.
 */
export class Voice {
  private readonly api: Api
  private readonly off: () => void
  private readonly listeners = new Set<() => void>()
  private state: VoiceState = { speaking: false, last: null }
  private context: AudioContext | null = null
  private player: Player | null = null
  private tapReady: Promise<void> | null = null
  /** A browser stream already recording while its worklet is still loading. */
  private stopOpening: (() => void) | null = null
  /** The open microphone, held or warm. */
  private microphone: Microphone | null = null
  /** A warm-up under way: the microphone it opens, or null when it opened none. */
  private warming: Promise<Microphone | null> | null = null
  /** Which warm-up is the current one; a cool moves it on, so one under way closes what it opens. */
  private warmups = 0
  private idle: ReturnType<typeof setTimeout> | undefined
  /** The page's permission for the microphone, asked once for warm-ups; null where it can not be asked. */
  private access: Promise<PermissionStatus | null> | null = null
  private status: PermissionStatus | null = null
  /** The microphone the hold captures into, from its start until its release takes the clip. */
  private capturing: Microphone | null = null
  /** Told only if this hold loses its device before release. */
  private interrupted?: (reason: 'muted' | 'ended') => void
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
  /** Told once the speech playing or on its way is over: it finished playing, or was stopped. */
  private over: (() => void) | null = null
  /** The chat whose last message had its answer read aloud: what Splash says there of a job is read aloud too. */
  private aloud: string | null = null
  /** The lane of the spoken turn playing or on its way: told when each message's words start to sound. */
  private lane: VoiceLane | null = null

  constructor(api: Api, off: () => void) {
    this.api = api
    this.off = off
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  current = (): VoiceState => this.state

  /** The chat `threadId` is on screen: another chat's record goes. */
  enter(threadId: string): void {
    if (this.chat !== threadId) this.update({ last: null })
    this.chat = threadId
  }

  /**
   * A message is sent from the screen, spoken or typed: the record of the turn before it
   * goes, and its chat's jobs are read aloud again only if its answer is (`follow`).
   */
  sent(): void {
    this.aloud = null
    this.update({ last: null })
  }

  /** The chat `threadId` left the screen: its speech stops, and its record goes. */
  leave(threadId: string): void {
    if (this.chat !== threadId) return
    this.chat = null
    this.stopSpeaking()
    this.update({ last: null })
  }

  /** A private chat owns its microphone and output device for exactly one visit. */
  dispose(): void {
    this.discard()
    this.stopSpeaking()
    this.listeners.clear()
    void this.context?.close().catch(() => {})
  }

  /**
   * A press may come (the pointer is over the microphone button, or it has focus): where the
   * page may already use the microphone, it is opened now and its last `PREROLL_MS` kept.
   * Nothing is asked of the person: without that permission this does nothing. A hover is
   * not a gesture, so the context may stay suspended until a press wakes it. Warming a warm
   * microphone renews its idle time.
   */
  warm(sampleRate: number | null): void {
    if (this.holding !== 0 || (this.status && this.status.state !== 'granted')) return
    this.restartIdle()
    if (this.microphone || this.warming) return
    const warmup = ++this.warmups
    const warming = this.openWarm(sampleRate, warmup)
    this.warming = warming
    void warming.then((microphone) => {
      if (this.warming === warming) this.warming = null
      if (microphone && warmup === this.warmups) this.microphone = microphone
      else if (microphone) stop(microphone)
    })
  }

  /** The warm microphone closes, its pre-roll dropped, unless it is held. */
  cool(): void {
    if (this.holding !== 0) return
    this.shut()
  }

  /**
   * The microphone is pressed: the context is made or woken. A warm microphone starts the
   * clip at once with its pre-roll; a warm-up still under way is waited for; otherwise the
   * microphone is opened now. The context is made at `sampleRate`, the backend's speech's,
   * when it is known, so its pieces play without being resampled one by one. `listening` is
   * told when the clip starts. The person is asked for the microphone the first time; that
   * press captures nothing.
   */
  press(listening: () => void, sampleRate: number | null, interrupted?: (reason: 'muted' | 'ended') => void): Promise<PressResult> {
    this.stopSpeaking()
    this.update({ last: null })
    clearTimeout(this.idle)
    this.presses += 1
    const press = this.presses
    this.holding = press
    this.interrupted = interrupted
    this.watch = { press: performance.now(), recorded: false }
    const watch = this.watch
    const context = this.wake(sampleRate)
    const held = () => this.holding === press
    if (this.microphone) {
      this.starting = Promise.resolve(this.hold(this.microphone, watch, true, listening))
    } else if (this.warming) {
      this.starting = this.warming.then((microphone) => {
        if (!held()) return 'released'
        if (microphone && microphone === this.microphone) return this.hold(microphone, watch, false, listening)
        return this.open(context, press, watch, listening)
      })
    } else {
      this.starting = this.open(context, press, watch, listening)
    }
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
    this.update({ last: null })
    this.watch = { press: performance.now(), recorded: true }
    this.wake(sampleRate)
  }

  /**
   * The microphone is let go: the clip it captured, encoded. A microphone that was warm at
   * the press stays warm for `WARM_IDLE_MS`; one opened by the press closes.
   */
  async release(): Promise<Clip> {
    // Source state can change just before the browser delivers its mute event.
    if (this.capturing?.stream.getAudioTracks()[0]?.muted) {
      this.discard()
      return { kind: 'missed' }
    }
    const released = performance.now()
    this.holding = 0
    this.interrupted = undefined
    // A device acquired for this press can close before audio setup settles.
    if (this.stopOpening && !this.warming) this.shut()
    const started = await this.starting
    // The hold's own microphone, kept apart: a cool may have closed it meanwhile (the
    // pointer leaving as it lets go), and its clip is still this hold's.
    const microphone = this.capturing
    this.capturing = null
    const clip = microphone?.blocks ?? []
    if (microphone && microphone === this.microphone && microphone.opened === 'press') {
      this.shut()
    } else {
      if (microphone) this.unhold(microphone)
      this.restartIdle()
    }
    if (started !== 'capturing' && started !== 'released') return { kind: 'none' }
    const watch = this.watch
    if (!watch) return { kind: 'none' }
    if (released - watch.press < SHORTEST_HOLD_MS) return { kind: 'short' }
    if (!microphone || clip.length === 0) return { kind: 'missed' }
    watch.release = released
    const rate = microphone.source.context.sampleRate
    return { kind: 'clip', wav: new Blob([encodeWav(joinSamples(clip), rate)], { type: 'audio/wav' }) }
  }

  /** The hold was broken off (the window lost focus, the pointer was taken): nothing is kept. */
  discard(): void {
    this.holding = 0
    this.interrupted = undefined
    this.watch = null
    this.capturing = null
    this.shut()
  }

  /**
   * The words of a clip; empty when none were heard or they could not be had; null when
   * voice is not switched on and ready (`off` is told).
   */
  async transcribe(wav: Blob): Promise<string | null> {
    const watch = this.watch
    try {
      const heard = await this.api.transcribe(wav)
      if (heard === 'voice_off') {
        this.off()
        return null
      }
      const { text, ms } = heard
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
   * the chat is on screen from here (its screen may not have entered it yet). The backend
   * is told when the answer finished playing or was stopped: a picture or a video asked
   * for in the chat starts after it. What Splash says in this chat of a job that ended is
   * read aloud too (`speakJob`), until a message there is sent and not answered aloud.
   * `lane` is told when the first piece of each message's words starts to sound, and when
   * no more sound is coming: the speech ended, was stopped, or is not played at all.
   */
  follow(threadId: string, lane: VoiceLane): (event: TurnEvent, clientId: string) => void {
    this.chat = threadId
    this.aloud = threadId
    const watch = this.watch
    if (watch) watch.chat = threadId
    return (event, clientId) => {
      if (!watch || watch !== this.watch) {
        lane.off() // another press took over
        return
      }
      if (event.event === 'turn') {
        if (this.chat === threadId) {
          const over = () => void this.api.speechPlayed(threadId, clientId).catch(() => {})
          void this.play((signal) => this.api.speech(threadId, clientId, signal), watch, over, lane)
        } else {
          lane.off()
        }
      }
      if (event.event === 'delta' && watch.firstText === undefined) watch.firstText = performance.now()
    }
  }

  /**
   * Plays the sample line in the voice Settings has: what is being said stops, the context
   * is made or woken (the click is the gesture), and the sample plays as a spoken answer
   * does. A new sample, a press or `stopSpeaking` ends it. It keeps no stopwatch.
   */
  preview(sampleRate: number | null): Promise<void> {
    this.stopSpeaking()
    this.wake(sampleRate)
    return this.play(async (signal) => {
      const res = await this.api.preview(signal)
      if (await isVoiceOff(res)) this.off()
      return res
    }, null)
  }

  /**
   * What Splash says of the job `jobId` that ended in the chat `threadId`, read aloud: only
   * while that chat is on screen, its last message's answer was read aloud (`follow`), and
   * nothing is being said. The backend refuses it while a turn runs there or it was read
   * aloud already; nothing is then played.
   */
  speakJob(threadId: string, jobId: string): void {
    if (this.chat !== threadId || this.aloud !== threadId || this.state.speaking) return
    void this.play((signal) => this.api.jobSpeech(jobId, signal), null)
  }

  /** Silences the spoken answer at once, and closes its stream; its stopwatch is recorded. */
  stopSpeaking(): void {
    this.generation += 1
    this.abort?.abort()
    this.abort = null
    this.streaming = false
    this.player?.stop()
    this.lane?.off()
    this.lane = null
    this.update({ speaking: false })
    this.ended()
  }

  /** The speech is over: the backend is told, if it asked, and its stopwatch is recorded. */
  private ended(): void {
    const over = this.over
    this.over = null
    over?.()
    const speech = this.speech
    this.speech = null
    if (speech) this.record(speech)
  }

  private wake(sampleRate: number | null): AudioContext {
    this.context ??= openContext(sampleRate)
    // Not waited for: without a gesture it may not resolve until one comes.
    void this.context.resume().catch(() => {})
    this.player ??= new Player(this.context, () => this.settle())
    return this.context
  }

  /** The cooling clock starts again: the warm microphone closes `WARM_IDLE_MS` from now. */
  private restartIdle(): void {
    clearTimeout(this.idle)
    this.idle = setTimeout(() => this.cool(), WARM_IDLE_MS)
  }

  /**
   * Whether the page may already use the microphone. The permission is asked of the browser
   * once; its state then follows the person's choices by itself.
   */
  private async granted(): Promise<boolean> {
    this.access ??= Promise.resolve()
      .then(() => navigator.permissions.query({ name: 'microphone' as PermissionName }))
      .then((status) => (this.status = status))
      .catch(() => null)
    return (await this.access)?.state === 'granted'
  }

  /** Opens the microphone ahead of a press, when the page may already use it. */
  private async openWarm(sampleRate: number | null, warmup: number): Promise<Microphone | null> {
    if (!(await this.granted()) || warmup !== this.warmups) return null
    const context = this.wake(sampleRate)
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: MICROPHONE })
    } catch {
      return null
    }
    if (warmup !== this.warmups || !(await this.loadTap(context, stream)) || warmup !== this.warmups) {
      stopTracks(stream)
      return null
    }
    return this.connect(context, stream, 'warm-up')
  }

  /** Opens the microphone for the press `press`, which holds it from its first sound. */
  private async open(context: AudioContext, press: number, watch: Watch, listening: () => void): Promise<PressResult> {
    const held = () => this.holding === press
    const asked = await permission()
    if (this.watch !== watch) return 'released'
    if (asked === 'denied') return 'denied'
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: MICROPHONE })
    } catch (error) {
      const refused = error instanceof DOMException && ['NotAllowedError', 'SecurityError'].includes(error.name)
      return refused ? 'denied' : 'failed'
    }
    if (asked === 'prompt') {
      stopTracks(stream)
      return 'granted'
    }
    if (!held()) {
      stopTracks(stream)
      return 'released'
    }
    if (!(await this.loadTap(context, stream))) {
      stopTracks(stream)
      return 'failed'
    }
    if (!held()) {
      stopTracks(stream)
      return 'released'
    }
    const microphone = this.connect(context, stream, 'press')
    if (!microphone) return 'failed'
    microphone.held = true
    this.microphone = microphone
    this.capturing = microphone
    Object.assign(watch, { warm: false, prerollMs: 0, noiseSuppression: microphone.noiseSuppression })
    microphone.heard = () => {
      watch.capture = performance.now()
      listening()
    }
    return 'capturing'
  }

  private async loadTap(context: AudioContext, stream: MediaStream): Promise<boolean> {
    const controller = new AbortController()
    const stop = () => {
      controller.abort()
      stopTracks(stream)
    }
    this.stopOpening = stop
    try {
      this.tapReady ??= context.audioWorklet.addModule(TAP_URL)
      await this.tapReady
      const track = stream.getAudioTracks()[0]
      if (track?.muted) await waitForInput(track, controller.signal)
      return true
    } catch {
      this.tapReady = null
      return false
    } finally {
      if (this.stopOpening === stop) this.stopOpening = null
    }
  }

  /** Runs `stream` through the tap: its blocks go to the clip or to the pre-roll. */
  private connect(context: AudioContext, stream: MediaStream, opened: Microphone['opened']): Microphone | null {
    // The device can disappear while the browser is still loading the worklet.
    const track = stream.getAudioTracks()[0]
    if (!track || track.readyState === 'ended' || track.muted) {
      stopTracks(stream)
      return null
    }
    let source: MediaStreamAudioSourceNode
    let tap: AudioWorkletNode
    try {
      source = context.createMediaStreamSource(stream)
      tap = new AudioWorkletNode(context, 'splash-tap')
      source.connect(tap)
      tap.connect(context.destination) // pulled by the graph; its output is silence
    } catch {
      stopTracks(stream)
      return null
    }
    const microphone: Microphone = {
      stream,
      source,
      tap,
      noiseSuppression: track.getSettings().noiseSuppression,
      opened,
      held: false,
      blocks: [],
      samples: 0,
      heard: null,
    }
    const keep = Math.round((PREROLL_MS / 1000) * context.sampleRate)
    tap.port.onmessage = (message: MessageEvent<Float32Array>) => {
      const block = message.data
      microphone.blocks.push(block)
      microphone.samples += block.length
      if (microphone.held) {
        const heard = microphone.heard
        microphone.heard = null
        heard?.()
        return
      }
      while (microphone.samples - microphone.blocks[0].length >= keep) {
        microphone.samples -= microphone.blocks.shift()!.length
      }
      if (microphone.samples > keep) {
        microphone.blocks[0] = microphone.blocks[0].subarray(microphone.samples - keep)
        microphone.samples = keep
      }
    }
    // Once input is live, even a temporary interruption can split a
    // sentence. Drop pre-roll and any held clip. Never resume it silently.
    const lost = (reason: 'muted' | 'ended') => {
      if (this.microphone !== microphone) return
      if (this.capturing !== microphone) return this.shut()
      const interrupted = this.interrupted
      this.discard()
      interrupted?.(reason)
    }
    track.addEventListener('mute', () => lost('muted'), { once: true })
    track.addEventListener('ended', () => lost('ended'), { once: true })
    return microphone
  }

  /**
   * The press starts the clip on an open microphone: with its pre-roll, and from the press
   * on. `warm` when it was open at the press.
   */
  private hold(microphone: Microphone, watch: Watch, warm: boolean, listening: () => void): PressResult {
    microphone.held = true
    this.capturing = microphone
    const rate = microphone.source.context.sampleRate
    Object.assign(watch, {
      warm,
      prerollMs: (microphone.samples / rate) * 1000,
      noiseSuppression: microphone.noiseSuppression,
    })
    // With sound in hand the clip starts at the press; else (the context was still
    // suspended) at its first block.
    if (microphone.samples > 0) watch.capture = performance.now()
    else microphone.heard = () => (watch.capture = performance.now())
    listening()
    return 'capturing'
  }

  /** Nobody holds the microphone: it keeps a fresh pre-roll. */
  private unhold(microphone: Microphone): void {
    microphone.held = false
    microphone.heard = null
    microphone.blocks = []
    microphone.samples = 0
  }

  /** Closes the microphone, held or warm, and any warm-up under way. */
  private shut(): void {
    clearTimeout(this.idle)
    this.warmups += 1
    this.warming = null
    this.stopOpening?.()
    this.stopOpening = null
    const microphone = this.microphone
    this.microphone = null
    if (microphone) stop(microphone)
  }

  private async play(
    request: (signal: AbortSignal) => Promise<Response>,
    watch: Watch | null,
    over: (() => void) | null = null,
    lane: VoiceLane | null = null,
  ): Promise<void> {
    this.stopSpeaking()
    const generation = this.generation
    const abort = new AbortController()
    this.abort = abort
    this.speech = watch
    this.over = over
    this.lane = lane
    this.streaming = true
    this.update({ speaking: true })
    try {
      const res = await request(abort.signal)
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
    // Nothing more will sound: what waits for it waits no longer.
    this.lane?.off()
    this.lane = null
    this.settle()
  }

  /**
   * Schedules a piece; for a spoken turn, times it, and tells its lane when the first piece
   * of a message's words starts to sound.
   */
  private hear(audio: SpeechAudio, watch: Watch | null): void {
    const context = this.context
    if (!context || !this.player) return
    const ended = this.player.endsAt
    const at = this.player.play(samplesOf(audio.pcm), audio.sample_rate)
    if (audio.event_id !== undefined) this.lane?.sound(audio.event_id, Math.max(0, (at - context.currentTime) * 1000))
    if (watch) this.time(audio, watch, context, ended, at)
  }

  /** A piece's place in the stopwatch: the first sound, or how late it came after the one before. */
  private time(audio: SpeechAudio, watch: Watch, context: AudioContext, ended: number, at: number): void {
    if (watch.firstAudio !== undefined) {
      const lateMs = (at - ended) * 1000
      if (lateMs <= LATE_MS) return
      if (audio.text === '') {
        watch.gaps = (watch.gaps ?? 0) + 1 // the sound ran dry inside a sentence
        watch.firstGapPiece ??= audio.seq
      } else {
        watch.waits = (watch.waits ?? 0) + 1 // the next sentence was not ready
      }
      watch.longestGapMs = Math.max(watch.longestGapMs ?? 0, lateMs)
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
      waits: 0,
      longestGapMs: 0,
      outputLatencyMs: context.outputLatency ? context.outputLatency * 1000 : undefined,
    })
    // The line shows at the first sound, while its chat is still on screen; the record is
    // made when the speech is over.
    setTimeout(() => {
      if (!watch.recorded && watch.chat === this.chat) this.update({ last: timingsOf(watch) })
    }, wait)
  }

  /** The turn's stopwatch is done: sent once, and kept as the last record while its chat is on screen. */
  private record(watch: Watch): void {
    if (watch.recorded) return
    watch.recorded = true
    const timings = timingsOf(watch)
    if (watch.chat === this.chat) this.update({ last: timings })
    void this.api.timings(timings).catch(() => {})
  }

  /** Once nothing is left to play and no stream brings more, the speech is over: recorded. */
  private settle(): void {
    if (this.streaming || this.player?.playing) return
    this.update({ speaking: false })
    this.ended()
  }

  private update(change: Partial<VoiceState>): void {
    const next = { ...this.state, ...change }
    if (next.speaking === this.state.speaking && next.last === this.state.last) return
    this.state = next
    for (const listener of this.listeners) listener()
  }
}

function stopTracks(stream: MediaStream): void {
  stream.getTracks().forEach((track) => track.stop())
}

/** Lets the microphone go: its tracks stop, so the browser's microphone light goes off. */
function stop(microphone: Microphone): void {
  microphone.tap.port.onmessage = null
  microphone.source.disconnect()
  microphone.tap.disconnect()
  stopTracks(microphone.stream)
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
