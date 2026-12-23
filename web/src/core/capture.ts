import type { Api } from './api'
import { waitForInput } from './microphone'
import { joinSamples } from './wav'

export interface VoiceFinal {
  text: string
  /** The words begin with those of the turn before, which was put back in front (`reopen`). */
  reopened?: boolean
  ms: number
  error: null | 'silence' | 'failed'
  endpoint_ms?: number
  /** Clearly speech, and its words certain: no cough or laugh that was heard as a word. */
  clear?: boolean
  /** When it began to be heard, on the page's clock (`performance.now`). */
  began?: number
  // Measured on the page, including the local loopback trip.
  first_partial_ms?: number
  interrupt_ms?: number
}

export interface ListenResult {
  hearing: boolean
  candidate: boolean
  pending: boolean
  partial: string
  /** The words at the start of `partial` that the decoding before it had too: they will hardly change. */
  certain: string
  /** `partial` begins with the words of the turn before, put back in front (`reopen`). */
  reopened: boolean
  final: VoiceFinal | null
}

/**
 * How long a pause ends a hands-free turn (web/API.md): `open` while the message it makes
 * can be taken back, so a short one does; `closed` when it can not.
 */
export type Patience = 'open' | 'closed'

export type MicError = 'muted' | 'ended' | 'failed' | 'offline'
type Opened = 'on' | 'denied' | 'failed' | 'stopped'

export const MICROPHONE: MediaTrackConstraints = {
  channelCount: 1,
  noiseSuppression: false,
  echoCancellation: true,
}

/** One device per gesture. A short tap passes its already opening device to hands-free. */
export class Capture {
  private readonly controller = new AbortController()
  private opening?: Promise<Opened>
  private stream?: MediaStream
  private context?: AudioContext
  private source?: MediaStreamAudioSourceNode
  private tap?: AudioWorkletNode
  private flushed?: (acknowledged: boolean) => void
  private watchdog?: ReturnType<typeof setTimeout>
  private blocks = 0

  receive?: (samples: Float32Array) => void
  lost?: (reason: MicError) => void

  get rate() { return this.context?.sampleRate ?? 0 }
  get settings() { return this.stream?.getAudioTracks()[0]?.getSettings() }
  get usable() {
    const track = this.stream?.getAudioTracks()[0]
    return !!track && !track.muted && track.readyState !== 'ended' && this.context?.state === 'running'
  }

  start(): Promise<Opened> {
    return (this.opening ??= this.open())
  }

  private async open(): Promise<Opened> {
    const signal = this.controller.signal
    if (signal.aborted) return 'stopped'
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: MICROPHONE })
      if (signal.aborted) {
        this.close()
        return 'stopped'
      }
      const context = (this.context = new AudioContext())
      // WebKit may leave resume pending indefinitely. Only bound setup once
      // permission has been granted and we own a live microphone.
      const deadline = new Promise<void>((resolve, reject) => {
        this.watchdog = setTimeout(() => reject(new Error('Audio setup stalled')), 10000)
        signal.addEventListener('abort', () => resolve(), { once: true })
      })
      await Promise.race([context.resume(), deadline])
      if (signal.aborted) return 'stopped'
      await Promise.race([context.audioWorklet.addModule('/tap-worklet.js'), deadline])
      clearTimeout(this.watchdog)
      if (signal.aborted) return 'stopped'
      const track = this.stream.getAudioTracks()[0]
      if (track?.muted) await waitForInput(track, signal)
      if (signal.aborted) return 'stopped'
      if (!this.usable || this.stream.active === false) throw new Error('No input')
      this.source = context.createMediaStreamSource(this.stream)
      this.tap = new AudioWorkletNode(context, 'splash-tap')
      const lost = (reason: MicError) => {
        if (signal.aborted) return
        const notify = this.lost
        this.close()
        notify?.(reason)
      }
      // A live track can outlast its audio render thread. Quiet rooms still
      // emit a block every 16 ms, including during the first few seconds.
      const arm = () => {
        clearTimeout(this.watchdog)
        this.watchdog = setTimeout(() => lost('failed'), 5000)
      }
      arm()
      context.onstatechange = () => {
        if (context.state !== 'running') lost('failed')
      }
      this.tap.port.onmessage = ({ data }) => {
        if (signal.aborted) return
        if (data === 'flushed') this.flushed?.(true)
        else if (data instanceof Float32Array && data.length) {
          this.blocks++
          arm()
          this.receive?.(data)
        }
      }
      this.source.connect(this.tap)
      this.tap.connect(context.destination) // the tap's output stays silent
      track.addEventListener('mute', () => lost('muted'), { once: true, signal })
      track.addEventListener('ended', () => lost('ended'), { once: true, signal })
      this.tap.onprocessorerror = () => lost('failed')
      return 'on'
    } catch (error) {
      if (signal.aborted) return 'stopped'
      this.close()
      return error instanceof DOMException && ['NotAllowedError', 'SecurityError'].includes(error.name)
        ? 'denied' : 'failed'
    }
  }

  /** Keep a short post-roll and wait for samples already on their way from the worklet. */
  async flush(): Promise<boolean> {
    if (!this.tap || !this.usable) return false
    const before = this.blocks
    return new Promise<boolean>((resolve) => {
      const finish = (acknowledged: boolean) => {
        clearTimeout(tail)
        clearTimeout(limit)
        this.flushed = undefined
        // An acknowledgement alone can arrive from an idle render thread.
        resolve(acknowledged && this.blocks > before && this.usable)
      }
      let limit: ReturnType<typeof setTimeout>
      const tail = setTimeout(() => {
        limit = setTimeout(() => finish(false), 1200)
        try { this.tap?.port.postMessage('flush') } catch { finish(false) }
      }, 85)
      this.flushed = finish
    })
  }

  close(): void {
    this.controller.abort()
    clearTimeout(this.watchdog)
    this.flushed?.(false)
    if (this.context) this.context.onstatechange = null
    this.receive = this.lost = undefined
    if (this.tap) {
      this.tap.port.onmessage = null
      this.tap.onprocessorerror = null
      this.tap.disconnect()
      this.tap.port.close?.()
      this.tap = undefined
    }
    this.source?.disconnect()
    this.source = undefined
    this.stream?.getTracks().forEach((track) => track.stop())
    this.stream = undefined
    void this.context?.close?.().catch(() => {})
    this.context = undefined
  }
}

/** Whether the microphone may be used, asked for on this press; it is closed again. */
export async function mayListen(): Promise<boolean> {
  const device = new Capture()
  const started = await device.start()
  device.close()
  return started === 'on'
}

const RATE = 16000
const HOP = 1024 // two 32 ms detector frames per request
const TAPS = 32
const PHASES = 64

/** Anti-alias before decimation. Carry both sample history and fractional phase
 * between packets so 44.1 kHz devices do not gain or lose time at a boundary. */
export class SpeechResampler {
  private readonly step: number
  private readonly filters: Float32Array[]
  private tail: Float32Array = new Float32Array(TAPS)
  private next = 0

  constructor(rate: number) {
    this.step = rate / RATE
    const cutoff = 0.9 * Math.min(1, RATE / rate)
    this.filters = Array.from({ length: PHASES }, (_, p) => {
      const kernel = Float32Array.from({ length: TAPS }, (_, i) => {
        const x = i - (TAPS / 2 - 1) - p / PHASES
        const sinc = x === 0 ? cutoff : Math.sin(Math.PI * cutoff * x) / (Math.PI * x)
        return sinc * (0.5 - 0.5 * Math.cos((2 * Math.PI * i) / (TAPS - 1)))
      })
      const sum = kernel.reduce((a, b) => a + b, 0)
      return kernel.map(x => x / sum)
    })
  }

  convert(block: Float32Array): Int16Array {
    const out = new Int16Array(Math.ceil(block.length / this.step) + 1)
    const input = joinSamples([this.tail, block])
    let used = 0
    while (this.next < block.length) {
      const at = Math.floor(this.next)
      const filter = this.filters[Math.floor((this.next - at) * PHASES)]
      let value = 0
      if (this.step === 1) value = block[at]
      else for (let i = 0; i < TAPS; i++) value += filter[i] * input[at + i]
      out[used++] = Math.max(-32768, Math.min(32767, Math.round(value * 32768)))
      this.next += this.step
    }
    this.next -= block.length
    this.tail = input.slice(-TAPS)
    return out.subarray(0, used)
  }
}

/**
 * One ordered stream to the local detector. Results can arrive while the next
 * utterance is being captured. Stop cancels pending I/O as well as collected
 * sound. A long transport stall fails closed instead of sending a partial turn.
 */
export class ListenStream {
  private readonly api: Pick<Api, 'listen' | 'closeListen'>
  private readonly id = crypto.randomUUID()
  private readonly mode: 'hold' | 'handsfree'
  private readonly resample: SpeechResampler
  private readonly controller = new AbortController()
  private readonly result: (value: ListenResult) => void
  private readonly failed: (error: unknown) => void
  private readonly patience?: () => Patience
  private reopening = false
  private sequence = 0
  private pending: Int16Array = new Int16Array(0)
  private sending = false
  private flushing = false
  private polling?: ReturnType<typeof setTimeout>
  private timeout?: ReturnType<typeof setTimeout>

  constructor(
    api: Pick<Api, 'listen' | 'closeListen'>,
    mode: 'hold' | 'handsfree',
    rate: number,
    result: (value: ListenResult) => void,
    failed: (error: unknown) => void,
    patience?: () => Patience,
  ) {
    this.api = api
    this.mode = mode
    this.resample = new SpeechResampler(rate)
    this.result = result
    this.failed = failed
    this.patience = patience
  }

  /** The person goes on with the turn that ended last: told with the next packet. */
  reopen(): void {
    this.reopening = true
  }

  feed(samples: Float32Array): void {
    if (this.controller.signal.aborted) return
    const incoming = this.resample.convert(samples)
    const next = new Int16Array(this.pending.length + incoming.length)
    next.set(this.pending)
    next.set(incoming, this.pending.length)
    this.pending = next
    if (this.pending.length > 3 * RATE) {
      this.fail(new Error('Detector stalled'))
      return
    }
    void this.send()
  }

  finish(): void {
    if (this.controller.signal.aborted || this.flushing) return
    this.flushing = true
    void this.send()
  }

  private async send(poll = false): Promise<void> {
    const signal = this.controller.signal
    if (signal.aborted || this.sending || (!poll && !this.flushing && this.pending.length < HOP)) return
    this.sending = true
    const pcm = this.pending.slice(0, 6 * HOP)
    this.pending = this.pending.slice(pcm.length)
    const last = this.flushing && !this.pending.length
    if (last) this.flushing = false
    const turn = { patience: this.patience?.(), reopen: this.reopening }
    this.reopening = false
    this.timeout = setTimeout(() => this.fail(new Error('No response')), 6000)
    try {
      const update = await this.api.listen(this.id, this.sequence++, this.mode, pcm.buffer, last, signal, turn)
      if (signal.aborted) return
      clearTimeout(this.timeout)
      this.sending = false
      this.result(update)
      if (signal.aborted) return
      if (this.mode === 'hold' && (last || poll) && !update.final) {
        this.polling = setTimeout(() => void this.send(true), 45)
      } else void this.send()
    } catch (error) {
      if (!signal.aborted) this.fail(error)
    }
  }

  private fail(error: unknown) {
    if (this.controller.signal.aborted) return
    this.close()
    this.failed(error)
  }

  close(): void {
    if (this.controller.signal.aborted) return
    clearTimeout(this.polling)
    clearTimeout(this.timeout)
    this.controller.abort()
    this.pending = new Int16Array(0)
    if (this.sequence) void this.api.closeListen(this.id).catch(() => {})
  }
}
