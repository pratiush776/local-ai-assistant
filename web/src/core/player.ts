/** What the player needs of an `AudioContext`. */
export type PlayerContext = Pick<
  BaseAudioContext,
  'currentTime' | 'createBuffer' | 'createBufferSource' | 'destination'
> & Partial<Pick<BaseAudioContext, 'createGain'>>

/**
 * Plays the pieces of a spoken answer back to back, as they come: each is scheduled to
 * start where the one before it ends, or at once when nothing is playing. `stop` silences
 * all of them at once. `drained` is told when the last one scheduled has finished.
 */
export class Player {
  private readonly context: PlayerContext
  private readonly drained: () => void
  private readonly sources = new Set<AudioBufferSourceNode>()
  private queuedUntil = 0
  private readonly gain?: GainNode
  private ducked = false
  private reference: { at: number; samples: Float32Array; rate: number }[] = []

  constructor(context: PlayerContext, drained: () => void) {
    this.context = context
    this.drained = drained
    this.gain = context.createGain?.()
    this.gain?.connect(context.destination)
  }

  /** The context time the last piece scheduled ends at (0 when none is). */
  get endsAt(): number {
    return this.queuedUntil
  }

  /** Something is playing or waits its turn to. */
  get playing(): boolean {
    return this.sources.size > 0
  }

  /** A slow first packet can leave little headroom for the next one. Give
   * it up to 80 ms once, then schedule every sample contiguously. */
  play(samples: Float32Array, sampleRate: number, synthMs = 0): number {
    const buffer = this.context.createBuffer(1, samples.length, sampleRate)
    const output = buffer.getChannelData(0)
    output.set(samples)
    if (this.queuedUntil && this.context.currentTime - this.queuedUntil > 0.01) {
      // A late continuation can start at full amplitude after silence. Ease
      // that edge only; fading every packet makes uninterrupted speech pulse.
      const ramp = Math.min(samples.length, Math.ceil(sampleRate * 0.003))
      for (let i = 0; i < ramp; i++) output[i] *= i / ramp
    }
    const source = this.context.createBufferSource()
    source.buffer = buffer
    source.connect(this.gain ?? this.context.destination)
    const lead = !this.queuedUntil && synthMs > 0
      ? Math.max(0, Math.min(0.08, synthMs / 1000 + 0.08 - buffer.duration)) : 0
    const at = Math.max(this.context.currentTime + lead, this.queuedUntil)
    source.start(at)
    this.reference.push({ at, samples, rate: sampleRate })
    this.queuedUntil = at + buffer.duration
    this.sources.add(source)
    source.onended = () => {
      this.sources.delete(source)
      this.reference = this.reference.filter(item =>
        item.at + item.samples.length / item.rate > this.context.currentTime - 0.3)
      if (this.sources.size === 0) {
        this.reference = []
        this.drained()
      }
    }
    return at
  }

  /** A brief reduction while the speech detector checks a possible interruption. */
  duck(active: boolean) {
    if (!this.gain || this.ducked === active) return
    this.ducked = active
    this.gain.gain.setTargetAtTime(active ? 0.7 : 1, this.context.currentTime, 0.015)
  }

  /** Extra protection on top of device echo cancellation. Compare the input to
   * what was scheduled at the speaker over plausible output-to-input delays.
   * Use a normalized product to catch a quiet copy of louder playback, too. */
  echo(samples: Float32Array, rate: number): boolean {
    const n = Math.min(96, Math.floor(samples.length * 4000 / rate))
    if (n < 48) return false
    const start = this.context.currentTime - samples.length / rate
    const input = Float32Array.from({ length: n }, (_, i) => samples[Math.round(i * rate / 4000)])
    const energy = input.reduce((sum, x) => sum + x * x, 0)
    if (energy < 1e-6) return false
    for (const ref of this.reference) {
      if (ref.at > start) break
      const at = Math.round((start - ref.at) * 4000)
      const lower = Math.max(0, at - 1200)
      const upper = Math.min(at, Math.floor(ref.samples.length * 4000 / ref.rate) - n)
      for (let j = lower; j <= upper; j++) {
        let cross = 0
        let power = 0
        for (let k = 0; k < n; k++) {
          const y = ref.samples[Math.round((j + k) * ref.rate / 4000)]
          cross += input[k] * y
          power += y * y
        }
        if (power > 1e-6 && cross * cross > 0.54 * energy * power) return true
      }
    }
    return false
  }

  /** Silences everything scheduled and forgets it. */
  stop(): void {
    for (const source of this.sources) {
      source.onended = null
      source.stop()
    }
    this.sources.clear()
    this.queuedUntil = 0
    this.reference = []
    this.duck(false)
  }
}
