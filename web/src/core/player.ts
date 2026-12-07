/** What the player needs of an `AudioContext`. */
export type PlayerContext = Pick<
  BaseAudioContext,
  'currentTime' | 'createBuffer' | 'createBufferSource' | 'destination'
>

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

  constructor(context: PlayerContext, drained: () => void) {
    this.context = context
    this.drained = drained
  }

  /** The context time the last piece scheduled ends at (0 when none is). */
  get endsAt(): number {
    return this.queuedUntil
  }

  /** Something is playing or waits its turn to. */
  get playing(): boolean {
    return this.sources.size > 0
  }

  /** Schedules `samples` at their own `sampleRate`; returns the context time they start at. */
  play(samples: Float32Array, sampleRate: number): number {
    const buffer = this.context.createBuffer(1, samples.length, sampleRate)
    buffer.getChannelData(0).set(samples)
    const source = this.context.createBufferSource()
    source.buffer = buffer
    source.connect(this.context.destination)
    const at = Math.max(this.context.currentTime, this.queuedUntil)
    source.start(at)
    this.queuedUntil = at + buffer.duration
    this.sources.add(source)
    source.onended = () => {
      this.sources.delete(source)
      if (this.sources.size === 0) this.drained()
    }
    return at
  }

  /** Silences everything scheduled and forgets it. */
  stop(): void {
    for (const source of this.sources) {
      source.onended = null
      source.stop()
    }
    this.sources.clear()
    this.queuedUntil = 0
  }
}
