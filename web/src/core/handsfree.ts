import { Capture, ListenStream, type ListenResult, type MicError, type Patience, type VoiceFinal } from './capture'
import type { OpenMessage } from './live'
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
/** How long before a sound began Splash's own words can still be what the microphone hears. */
const ECHO_MS = 2000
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
  /** The message the person goes on with: its words and those heard since. */
  goesOn: string | null
  /** Playback on a device without confirmed acoustic echo cancellation. */
  protected: boolean
}

/** This many certain words are worth a second reading while the person speaks. */
const READ_WORDS = 4

interface Handler {
  heard: (final: VoiceFinal) => void
  /** What is certain of the message being said, for the model to read along: "" once speech begins, then its first words. */
  saying?: (words: string) => void
  interrupted?: (reason: MicError) => void
  onBarge?: () => void
}

/** A message the person goes on with, from the first word heard until its whole is sent. */
interface GoingOn {
  readonly message: OpenMessage
  /**
   * Its words in front of those whose sound the listener still keeps; undefined when it
   * keeps none of them, so the two parts are joined as text.
   */
  readonly before?: string
  /** Its words so far. */
  text: string
  /** The backend has answered: it was taken back. */
  taken: boolean
  /** What was heard while the backend had not answered. */
  readonly waiting: VoiceFinal[]
  /** Its whole has been given to be sent. */
  given: boolean
}

const EMPTY: Details = { partial: '', pending: false, goesOn: null, protected: false }

const joined = (...parts: string[]) => parts.filter(Boolean).join(' ')

/** Words alone, in small letters, one space between two. */
export function normalized(text: string): string {
  return text.toLocaleLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()
}

// Only the whole utterance is classified. "Um, wait", "no", "stop" and
// other short spoken corrections must still be able to interrupt.
const NON_SPEECH = /^(?:(?:ahe+m+|u+h+|u+m+|e+r+m*|h+m+|m+m+|a+h+|cough(?:s|ing)?|sneez(?:e|es|ing)|throat clearing|clears throat|breathing|noise|silence|inaudible)(?: |$))+$/u
const CORRECTION = /^(?:no|yes|stop|pause|wait|cancel|repeat|hold on|go on|go back)$/u

// At rest, normal words like “silence” are valid requests. Ignore only a
// single hesitation, never an answer or part of a phrase.
export function idleFiller(text: string): boolean {
  return /^(?:u+h+|u+m+|e+r+m*|h+m+|m+m+)$/u.test(normalized(text))
}

function matchesPlayback(words: string, playback: string): boolean {
  return !!words && !!playback && (' ' + normalized(playback) + ' ').includes(' ' + words + ' ')
}

/** The page owns one hands-free visit. It can follow the initial transition
 * into chat. Changing chats, cancellation and late API results cannot splice
 * one person's unfinished phrase into the next turn.
 *
 * A message sent from it stays open until its answer reaches the person (`OpenMessage`).
 * Sound heard in that time holds the answer back; the first real word takes the message
 * back, and what is said is its rest: one message, sent whole. Its earlier part is put in
 * front of what the listener hears (`reopen`), or joined as text when the listener does
 * not have it any more. A message taken back is never lost: when no more words come, it is
 * sent again as it was. */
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
  /** The message sent last from this visit. */
  private message?: OpenMessage
  private going?: GoingOn
  /** The words of the turn whose sound the listener keeps. */
  private kept?: string
  private beginning?: number
  private interrupted?: number
  private partialAt?: number
  /** How much of this turn was given to be read along (`READ_WORDS` at the second time). */
  private readAlong?: number
  private legacyQueue = Promise.resolve()
  private legacyPending = 0
  private legacyBytes = 0

  /** Whether the next message can be taken back: the page says so for the listener's patience. */
  patience: Patience = 'closed'

  attach(
    heard: Handler['heard'], interrupted?: Handler['interrupted'], onBarge?: Handler['onBarge'],
    saying?: Handler['saying'],
  ): () => void {
    const handler = { heard, interrupted, onBarge, saying }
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
    if (this.pausedAt === undefined) this.playback = this.sounded(voice)
    const words = normalized(partial)
    if (words && this.noise(words)) {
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

  /** What Splash said that the microphone can have heard, in the turn being heard. */
  private sounded(voice: Voice): string {
    const now = performance.now()
    return voice.spokenWords(now - (this.beginning ?? now) + ECHO_MS)
  }

  /** No words of the person's: a cough, a hesitation, or Splash's own sentence through the speaker. */
  private noise(words: string): boolean {
    return !words || NON_SPEECH.test(words) || (matchesPlayback(words, this.playback) && !CORRECTION.test(words))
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
    const { candidate, hearing, partial, certain, reopened, pending, final } = update
    const now = performance.now()
    if (candidate || hearing) this.beginning ??= now
    if (voice.playing && candidate) this.playback = this.sounded(voice)
    voice.duck(voice.playing && !this.value.protected && candidate && !hearing)
    if (partial) this.partialAt ??= now
    if (hearing && !this.value.protected) this.checkSpeech(partial)
    else if (pending) this.limitPause()
    this.set(hearing ? 'hearing' : 'listening', { ...this.value, partial, pending })
    if (hearing && !this.value.protected && !this.noise(normalized(partial))) this.goOn()
    if (hearing && partial) this.grow(partial, reopened)
    if (hearing) this.readOn(certain)
    if (final) this.accept(final)
    else if (!hearing && !pending && !candidate) this.clearTurn()
  }

  /**
   * Has the message being said read along, at most twice: when speech begins, and at its
   * first certain words. Not one that waits for the person's own send, that may go on the
   * one before, or that may be Splash's own voice.
   */
  private readOn(certain: string): void {
    if (this.patience !== 'open' || this.going || this.message?.open || this.value.protected) return
    const many = certain && certain.split(/\s+/).length >= READ_WORDS ? READ_WORDS : 0
    if (this.readAlong !== undefined && many <= this.readAlong) return
    this.readAlong = many
    this.handler?.saying?.(many ? certain : '')
  }

  /** The person goes on with the message sent last, which their words reached in time: it is taken back. */
  private goOn(): void {
    const message = this.message
    if (!message?.open) return
    this.message = undefined
    const { kept } = this
    const going: GoingOn = {
      message,
      before: kept && message.text.endsWith(kept) ? message.text.slice(0, -kept.length).trim() : undefined,
      text: message.text,
      taken: false,
      waiting: [],
      given: false,
    }
    this.going = going
    message.grow(message.text)
    this.set(this.state, { ...this.value, goesOn: message.text })
    const answer = message.takeBack()
    this.voice?.stopSpeaking()
    this.resume()
    void answer.then(taken => this.answered(going, taken))
  }

  private answered(going: GoingOn, taken: boolean): void {
    if (this.going !== going) return
    if (taken) {
      going.taken = true
      // Only while the rest is being heard, and it is the first thing heard since.
      if (this.state === 'hearing' && !this.value.pending && !going.waiting.length && going.before !== undefined)
        this.wire?.reopen()
      for (const final of going.waiting) this.give(going, final)
      return
    }
    this.going = undefined
    this.set(this.state, { ...this.value, goesOn: null })
    for (const final of going.waiting) if (!final.error) this.handler?.heard(final)
  }

  /** What is heard now is drawn as the rest of the message. */
  private grow(partial: string, reopened: boolean): void {
    const going = this.going
    if (!going) return
    const text = reopened && going.before !== undefined && !going.given
      ? joined(going.before, partial) : joined(going.text, partial)
    going.message.grow(text)
    this.set(this.state, { ...this.value, goesOn: text })
  }

  /** The words a pause ended, or none (`error`), for the message gone on with: it is given whole to be sent. */
  private give(going: GoingOn, final: VoiceFinal): void {
    // Said after the whole was given and before it was sent: the page that sends it adds this to it.
    const added = going.given
    if (added && final.error) return
    if (!final.error) {
      going.text = final.reopened && !added
        ? joined(going.before ?? '', final.text) : joined(going.text, final.text)
    }
    going.given = true
    going.message.grow(going.text)
    this.set(this.state, { ...this.value, goesOn: going.text })
    this.handler?.heard(added ? final : { ...final, text: going.text, error: null })
  }

  /** The message given last was sent: the person may go on with it. */
  readonly sent = (message: OpenMessage): void => {
    if (!this.voice) return message.close()
    this.message = message
    this.going?.message.letGo() // its whole went to another chat: nothing of it is left in this one
    this.going = undefined
    this.set(this.state, { ...this.value, goesOn: null })
  }

  /** The whole given last is not sent as a message of this visit: nothing is drawn of it. */
  letGo(): void {
    if (!this.going?.given) return
    this.going.message.letGo()
    this.going = undefined
    this.set(this.state, { ...this.value, goesOn: null })
  }

  private accept(final: VoiceFinal): void {
    const noise = !!final.error || this.noise(normalized(final.text))
    if (!noise) this.goOn()
    this.kept = noise ? undefined : final.text
    const speaking = this.voice?.current().speaking
    const overlap = speaking || !!this.playback || this.pausedAt !== undefined || !!this.message?.open
    if (noise && overlap && !this.going) {
      this.clearTurn()
      return
    }
    if (speaking) this.interrupt()
    const first = this.partialAt !== undefined && this.beginning !== undefined
      ? Math.round(this.partialAt - this.beginning) : undefined
    const interrupt = this.interrupted
    const going = this.going
    const heard = { ...final, began: this.beginning, first_partial_ms: first, interrupt_ms: interrupt }
    if (going && noise) heard.error ??= 'silence'
    if (!going) this.handler?.heard(heard)
    else if (going.taken) this.give(going, heard)
    else going.waiting.push(heard)
    this.clearTurn()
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
      this.accept({ ...result, error: result.text ? null : 'silence' })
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

  /** Abandon a partial or pending phrase, with the message it goes on, without reopening the microphone. */
  cancel(): void {
    this.going?.message.letGo()
    this.going = undefined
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
      }, () => this.patience)
    } else this.legacy = new Endpointer(device.rate)
    if (this.state !== 'off') this.set('listening', EMPTY)
  }

  private clearTurn(): void {
    this.resume()
    this.expired = false
    this.playback = ''
    this.beginning = this.partialAt = this.interrupted = this.readAlong = undefined
  }

  private reset(): void {
    this.voice?.duck(false)
    this.wire?.close()
    this.wire = this.legacy = this.initialBlocks = undefined
    this.clearTurn()
    // What was going on stands as the message it was: nobody hears its rest.
    this.going?.message.sendAgain()
    this.going = undefined
    this.message?.close()
    this.message = undefined
    this.kept = undefined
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
      this.value.protected !== value.protected || this.value.goesOn !== value.goesOn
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
