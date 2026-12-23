import { isVoiceOff, type Api } from './api'
import type { VoiceLane } from './beat'
import { Capture, ListenStream, type MicError, type VoiceFinal } from './capture'
import { LATE_MS, Player } from './player'
import { readSpeech, samplesOf, type SpeechAudio } from './speech'
import { timingsOf, type Marks, type VoiceTimings } from './stopwatch'
import type { TurnEvent } from './types'
import { encodeWav, joinSamples } from './wav'

/** The shortest hold that is a message. */
const SHORTEST_HOLD_MS = 300

/**
 * How a press of the microphone began: capturing; the person was asked for the microphone
 * and allowed it (nothing is captured on that press); it was refused; it could not be
 * opened; or the hold was over before the microphone came.
 */
export type PressResult = 'capturing' | 'granted' | 'denied' | 'failed' | 'released'

export type Clip =
  | { kind: 'transcript'; final: VoiceFinal }
  | { kind: 'clip'; wav: Blob }
  | { kind: 'short' | 'missed' | 'none' }

interface Hold {
  device: Capture
  blocks: Float32Array[]
  watch: Watch
  started: Promise<PressResult>
  wire?: ListenStream
  finish?: (final: VoiceFinal | null) => void
  released?: boolean
  tapped?: boolean
  partialAt?: number
  // Keep only startup audio for compatibility if the detector could not load.
  acknowledged?: boolean
  fallback?: boolean
  bytes: number
}

/** This much of an answer's sound is an answer heard: its message is not taken back. */
export const HEARD_MS = 1000

/** Delay after which a tap that wasn't transferred to hands-free lets go of the device. */
const TAP_GRACE_MS = 150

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
  /** Playback has started. Excludes model wait, tentative interruptions and underruns. */
  audible: boolean
  partial: string
  last: VoiceTimings | null
}

/**
 * The page's voice: the microphone held to talk, and the spoken answer played as it comes.
 * Output runs at the voice's rate. Capture runs at the device rate, independent
 * of the engine selected for playback. Only an explicit gesture starts capture.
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
  private state: VoiceState = { speaking: false, audible: false, partial: '', last: null }
  private context: AudioContext | null = null
  private player: Player | null = null
  private paused = false
  private onset?: number
  private onsetTimer?: ReturnType<typeof setTimeout>
  private hold?: Hold
  private tap?: Hold
  private tapTimer?: ReturnType<typeof setTimeout>
  private readonly recentWords: { at: number; text: string }[] = []
  /** Kept by the hands-free session during its visit only. */
  session?: { cancel: () => void; stop: () => void }
  private watch: Watch | null = null
  /** The stopwatch of the speech playing or on its way, recorded when it is over. */
  private speech: Watch | null = null
  /** The chat on screen: only its speech plays. */
  private chat: string | null = null
  private visit = 0
  /** Which speech stream is the current one; a stop moves it on. */
  private generation = 0
  private outputOwner: string | null = null
  private abort: AbortController | null = null
  private streaming = false
  /** Told once the speech playing or on its way is over: it finished playing, or was stopped. */
  private over: (() => void) | null = null
  /** The chat whose last message had its answer read aloud: what Splash says there of a job is read aloud too. */
  private aloud: string | null = null
  /** The lane of the spoken turn playing or on its way: told when each message's words start to sound. */
  private lane: VoiceLane | null = null
  /** The spoken turn playing or on its way until a second of it has sounded, and its pieces on the output clock. */
  private unheard: { lane: VoiceLane; pieces: { at: number; seconds: number }[] } | null = null
  private heardTimer?: ReturnType<typeof setTimeout>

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
    this.visit++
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
  leave(threadId: string, ifStillGone = false): void {
    if (ifStillGone) {
      // React can synchronously clean up and remount the same route. In that
      // case the chat never left, and stopping it would lose the first reply.
      const visit = this.visit
      queueMicrotask(() => {
        if (visit === this.visit || this.chat !== threadId) this.leave(threadId)
      })
      return
    }
    // A different chat can enter in the same commit. Retire only the old
    // stream, never the new visit's watch, audio or microphone.
    if (this.chat !== threadId) {
      if (this.outputOwner === threadId) this.silence()
      if (this.watch?.chat === threadId) this.watch = null
      if (this.aloud === threadId) this.aloud = null
      return
    }
    this.chat = this.aloud = null
    this.session?.stop()
    this.discard()
    this.stopSpeaking()
    this.update({ last: null })
  }

  /** A private chat owns its microphone and output device for exactly one visit. */
  dispose(): void {
    this.session?.stop()
    this.discard()
    this.stopSpeaking()
    this.listeners.clear()
    void this.context?.close().catch(() => {})
  }

  viewing(threadId: string): boolean {
    return this.chat === threadId
  }

  canContinue(threadId: string): boolean {
    return this.chat === threadId && this.aloud === threadId
  }

  /** The audio watch is per turn, including hands-free and reviewed turns. */
  spoken(final: VoiceFinal, sampleRate: number | null): void {
    this.stopSpeaking()
    const now = performance.now()
    // The pause that ended a hands-free utterance is part of the wait, too.
    const release = now - final.ms - (final.endpoint_ms ?? 0)
    this.watch = {
      press: release, release, words: now, recorded: false, sttMs: final.ms,
      firstPartialMs: final.first_partial_ms, endpointMs: final.endpoint_ms, interruptMs: final.interrupt_ms,
    }
    this.update({ last: null })
    this.wake(sampleRate)
  }

  /** Session-specific transport, including the private session header when applicable. */
  get transport() { return this.api }

  get playing() { return this.player?.playing === true }

  duck(active: boolean): void { this.player?.duck(active) }

  /** Capture has its own context. Freeze only the output clock, so existing
   * sources and new packets retain their exact positions, even mid-word. */
  pauseOutput(pause: boolean): void {
    const context = this.context
    if (!context || pause === this.paused) return
    if (pause) {
      if (!this.playing || !context.suspend) return
      this.paused = true
      clearTimeout(this.onsetTimer)
      clearTimeout(this.heardTimer)
      this.update({ audible: false })
      const generation = this.generation
      void context.suspend().then(() => {
        // A very fast final may arrive before WebKit acknowledges suspend.
        if (!this.paused && context.state === 'suspended') void context.resume().catch(() => {})
      }).catch(() => {
        if (generation === this.generation) this.pauseOutput(false)
      })
    } else {
      this.paused = false
      void context.resume().catch(() => {})
      this.markAudible()
      this.markHeard()
    }
  }

  echo(samples: Float32Array, rate: number): boolean {
    return this.player?.echo(samples, rate) === true
  }

  /** The sentences that sounded in the last `ms`, whole: one lasts until the next begins. */
  spokenWords(ms: number): string {
    const time = this.context?.currentTime ?? 0
    const begun = this.recentWords.filter(item => item.at <= time)
    return begun.filter((_, i) => i + 1 === begun.length || begun[i + 1].at > time - ms / 1000)
      .map(item => item.text).join(' ')
  }

  unavailable(): void { this.off() }

  /** One request across the tap/hold threshold, preserving the first sound of a tap. */
  takeTap(): { device: Capture; blocks: Float32Array[] } {
    const tap = this.tap
    this.tap = undefined
    clearTimeout(this.tapTimer)
    return tap ?? { device: new Capture(), blocks: [] }
  }

  /**
   * `at` is when the person pressed, by the event's own time (`release`: when they let go).
   * The page can be late to both, and opening the sound takes it a while in between: by the
   * page's own clock a click on a busy Mac looks like a hold with nothing said.
   */
  press(
    at: number, listening: () => void, sampleRate: number | null, interrupted?: (reason: MicError) => void,
    streaming = false,
  ): Promise<PressResult> {
    this.discard()
    this.stopSpeaking()
    this.update({ last: null })
    const watch = { press: at, recorded: false } as Watch
    this.watch = watch
    this.wake(sampleRate)
    const device = new Capture()
    const hold: Hold = { device, blocks: [], watch, bytes: 0, started: Promise.resolve('released') }
    this.hold = hold
    const lost = (reason: MicError) => {
      if (this.hold !== hold) return
      this.discard()
      interrupted?.(reason)
    }
    device.lost = lost
    device.receive = block => {
      if (this.hold !== hold || hold.tapped) return
      if (watch.capture === undefined) {
        watch.capture = performance.now()
        if (!hold.released) listening()
      }
      // Stage only the tap interval before choosing hold vs hands-free.
      if (!hold.acknowledged) {
        hold.bytes += block.length * 2
        // Never send only a prefix or suffix of a turn to the legacy endpoint.
        if (hold.bytes + 44 > 10 * 1024 * 1024) return lost('failed')
        hold.blocks.push(block)
      }
      if (hold.wire) hold.wire.feed(block)
      else if (streaming && !hold.fallback && performance.now() - watch.press >= SHORTEST_HOLD_MS)
        this.streamHold(hold, lost)
    }
    hold.started = this.openHold(hold)
    return hold.started
  }

  private async openHold(hold: Hold): Promise<PressResult> {
    const asked = await permission()
    if (this.hold !== hold) return 'released'
    if (asked === 'denied') return 'denied'
    const started = await hold.device.start()
    if (this.hold !== hold || started === 'stopped') return 'released'
    if (started !== 'on') return started
    // A tap already completed before the permission dialog returned retains
    // its explicit hands-free intent. Never infer a long hold from dialog time.
    if (asked === 'prompt' && !hold.tapped) {
      hold.device.close()
      return 'granted'
    }
    Object.assign(hold.watch, { warm: false, prerollMs: 0, noiseSuppression: hold.device.settings?.noiseSuppression })
    return 'capturing'
  }

  private streamHold(hold: Hold, lost: (reason: MicError) => void): void {
    hold.wire = new ListenStream(this.api, 'hold', hold.device.rate, value => {
      if (hold !== this.hold) return
      hold.acknowledged = true
      hold.blocks.length = 0
      if (value.partial) hold.partialAt ??= performance.now()
      this.update({ partial: value.partial })
      if (value.final) hold.finish?.(value.final)
    }, error => {
      if (hold !== this.hold) return
      if (error instanceof Error && error.message === 'unavailable' && !hold.acknowledged) {
        hold.wire = undefined
        hold.fallback = true
        hold.finish?.(null)
        return
      }
      if (error instanceof Error && error.message === 'voice_off') this.off()
      lost('offline')
    })
    for (const block of hold.blocks) hold.wire.feed(block)
  }

  /** Wake playback without a fresh microphone capture, e.g. typing or resuming a turn. */
  preparePlayback(sampleRate: number | null): void {
    this.stopSpeaking()
    this.update({ last: null })
    this.watch = { press: performance.now(), recorded: true }
    this.wake(sampleRate)
  }

  async release(at: number): Promise<Clip> {
    const hold = this.hold
    if (!hold || hold.released) return { kind: 'none' }
    hold.released = true
    const { watch, device } = hold
    const tap = hold.tapped = at - watch.press < SHORTEST_HOLD_MS
    // A page late to the release may have begun to send a click's sound as a hold's.
    if (tap) hold.wire?.close()
    else if (watch.capture === undefined) device.close()
    const started = await hold.started
    if (this.hold !== hold) return { kind: 'none' }
    if (started !== 'capturing' && started !== 'released') {
      this.discard()
      return { kind: 'none' }
    }
    if (tap && started === 'capturing') {
      this.tap = hold
      this.hold = undefined
      this.tapTimer = setTimeout(() => {
        if (this.tap === hold) this.discard()
      }, TAP_GRACE_MS)
      return { kind: 'short' }
    }
    if (!device.usable) {
      this.discard()
      return { kind: 'missed' }
    }
    watch.release = at
    const flushed = await device.flush()
    if (this.hold !== hold) return { kind: 'none' }
    const rate = device.rate
    const usable = device.usable
    device.close()
    if (!flushed || !usable || watch.capture === undefined) {
      this.discard()
      return { kind: 'missed' }
    }
    const fallback = (): Clip => {
      this.hold = undefined
      return { kind: 'clip', wav: new Blob([encodeWav(joinSamples(hold.blocks), rate)], { type: 'audio/wav' }) }
    }
    const wire = hold.wire
    if (!wire) return fallback()
    const answer = new Promise<VoiceFinal | null>(resolve => { hold.finish = resolve })
    const timeout = setTimeout(() => hold.finish?.(null), 30000)
    wire.finish()
    const final = await answer
    clearTimeout(timeout)
    wire.close()
    if (hold !== this.hold) return { kind: 'none' }
    if (hold.fallback) return fallback()
    this.hold = undefined
    this.update({ partial: '' })
    if (!final) return { kind: 'transcript', final: { text: '', error: 'failed', ms: 0 } }
    watch.sttMs = final.ms
    watch.words = performance.now()
    if (hold.partialAt !== undefined) watch.firstPartialMs = Math.round(hold.partialAt - watch.capture)
    watch.endpointMs = final.endpoint_ms
    return { kind: 'transcript', final: { ...final, began: watch.capture, first_partial_ms: watch.firstPartialMs } }
  }

  /** Cancellation invalidates every outstanding partial, final and device request. */
  discard(): void {
    clearTimeout(this.tapTimer)
    const hold = this.hold ?? this.tap
    this.hold = this.tap = undefined
    if (!hold) return
    hold.device.close()
    hold.wire?.close()
    hold.finish?.(null)
    this.watch = null
    this.update({ partial: '' })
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
   * `lane` is told when the first piece of each message's words starts to sound, when a
   * second of the answer has sounded (`HEARD_MS`; the end of a shorter one), and when no
   * more sound is coming: the speech ended, was stopped, or is not played at all.
   */
  follow(threadId: string, lane: VoiceLane): (event: TurnEvent, clientId: string) => void {
    this.chat = threadId
    this.aloud = threadId
    const watch = this.watch
    if (watch) watch.chat = threadId
    return (event, clientId) => {
      if (!watch || watch !== this.watch) {
        lane.silent() // another press took over
        return
      }
      if (event.event === 'tool_call') watch.firstTool ??= performance.now()
      if (event.event === 'tool_result') watch.toolResult ??= performance.now()
      if (event.event === 'turn') {
        watch.agentStarted ??= performance.now()
        if (this.chat === threadId) {
          const over = () => void this.api.speechPlayed(threadId, clientId).catch(() => {})
          void this.play((signal) => this.api.speech(threadId, clientId, signal), watch, over, lane)
        } else {
          lane.silent()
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
  preview(sampleRate: number | null, playful = false): Promise<void> {
    this.stopSpeaking()
    this.wake(sampleRate)
    return this.play(async (signal) => {
      const res = await this.api.preview(signal, playful)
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
    if (!this.canContinue(threadId) || this.state.speaking) return
    void this.play((signal) => this.api.jobSpeech(jobId, signal), null)
  }

  /**
   * What Splash says to an answer to the waiting question `requestId` that does not count:
   * the question once more, or that it takes a press.
   */
  askAgain(threadId: string, requestId: string): void {
    if (this.chat !== threadId) return
    void this.play((signal) => this.api.questionSpeech(threadId, requestId, signal), null)
  }

  /** A line of the first meeting's own, read aloud in its chat `threadId` while that is on screen. */
  speakMeeting(threadId: string, line: 'hello' | 'question'): void {
    if (this.chat !== threadId) return
    void this.play((signal) => this.api.meetingSpeech(line, signal), null)
  }

  /** Silences the spoken answer at once, and closes its stream; its stopwatch is recorded. */
  stopSpeaking(): void {
    this.watch = null
    this.silence()
  }

  private silence(): void {
    this.generation += 1
    this.abort?.abort()
    this.abort = null
    this.streaming = false
    this.answered()
    this.player?.stop()
    clearTimeout(this.onsetTimer)
    this.onset = undefined
    this.pauseOutput(false)
    this.recentWords.length = 0
    this.lane?.off()
    this.lane = null
    this.update({ speaking: false, audible: false })
    this.ended()
  }

  /** The speech is over: the backend is told, if it asked, and its stopwatch is recorded. */
  private ended(): void {
    this.outputOwner = null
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

  private async play(
    request: (signal: AbortSignal) => Promise<Response>,
    watch: Watch | null,
    over: (() => void) | null = null,
    lane: VoiceLane | null = null,
  ): Promise<void> {
    this.silence()
    this.outputOwner = watch?.chat ?? this.chat
    const generation = this.generation
    const abort = new AbortController()
    this.abort = abort
    this.speech = watch
    this.over = over
    this.lane = lane
    this.unheard = lane && { lane, pieces: [] }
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
    const at = this.player.play(samplesOf(audio.pcm), audio.sample_rate, audio.synth_ms, !!audio.text)
    if (audio.text) {
      this.recentWords.push({ at, text: audio.text })
      if (this.recentWords.length > 64) this.recentWords.shift()
    }
    if (audio.event_id !== undefined) this.lane?.sound(audio.event_id, Math.max(0, (at - context.currentTime) * 1000))
    this.unheard?.pieces.push({ at, seconds: audio.audio_ms / 1000 })
    this.markHeard()
    if (watch) this.time(audio, watch, context, ended, at)
    // A late source can arrive before the previous onended is dispatched.
    // Don't show speech or resume during the new reserve.
    if (this.onset === undefined || (at > ended && at > context.currentTime)) {
      clearTimeout(this.onsetTimer)
      this.update({ audible: false })
      this.onset = at
      this.markAudible()
    }
  }

  /** Wait for scheduled playback, including any reversible interruption
   * during the initial lead. A cancelled stream must never light up again. */
  private markAudible(): void {
    if (this.paused || this.onset === undefined || !this.context) return
    const wait = Math.max(0, (this.onset - this.context.currentTime) * 1000)
    const scheduled = performance.now() + wait
    const started = () => {
      const watch = this.speech
      if (watch && watch.firstSound === undefined) {
        watch.firstSound = scheduled
        if (!watch.recorded && watch.chat === this.chat) this.update({ last: timingsOf(watch) })
      }
      this.update({ audible: true })
    }
    if (wait > 0) this.onsetTimer = setTimeout(started, wait)
    else started()
  }

  /** Tells the lane once a second of the answer has sounded; the time it is held back does not count. */
  private markHeard(): void {
    clearTimeout(this.heardTimer)
    if (this.paused || !this.unheard || !this.context) return
    let left = HEARD_MS / 1000
    for (const { at, seconds } of this.unheard.pieces) {
      if (seconds < left) {
        left -= seconds
        continue
      }
      const wait = (at + left - this.context.currentTime) * 1000
      if (wait > 0) this.heardTimer = setTimeout(() => this.answered(), wait)
      else this.answered()
      return
    }
  }

  /** The lane is told that the answer has been heard, or that none of it was. */
  private answered(): void {
    clearTimeout(this.heardTimer)
    const unheard = this.unheard
    this.unheard = null
    const now = this.context?.currentTime ?? 0
    unheard?.lane.heard(unheard.pieces.some(piece => piece.at < now))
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
    Object.assign(watch, {
      firstAudio: performance.now(),
      firstSynthMs: audio.synth_ms,
      firstSentenceChars: audio.text.length,
      firstPieceMs: audio.audio_ms,
      gaps: 0,
      waits: 0,
      longestGapMs: 0,
      outputLatencyMs: context.outputLatency ? context.outputLatency * 1000 : undefined,
    })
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
    if (this.player?.playing) return
    clearTimeout(this.onsetTimer)
    this.onset = undefined
    this.update({ audible: false })
    if (this.streaming) return
    this.recentWords.length = 0
    this.answered()
    this.update({ speaking: false })
    this.ended()
  }

  private update(change: Partial<VoiceState>): void {
    const next = { ...this.state, ...change }
    if (next.speaking === this.state.speaking && next.audible === this.state.audible &&
        next.last === this.state.last && next.partial === this.state.partial) return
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
