import type { TurnEvent } from './types'

/** The longest a response's screen change and words wait for their sound. */
export const SYNC_BOUND_MS = 1200

/**
 * The longest a `show` waits to see whether its step's line (`early`) follows it: the
 * backend sends the line right after the show, so the two land together.
 */
export const LINE_GRACE_MS = 100

/** What a spoken turn's voice says: the sound of a message's words starts at `at` (ms, `Date.now`), or no more sound is coming. */
export type Cue = { kind: 'sound'; id: number; at: number } | { kind: 'off' }

/**
 * The voice of one spoken turn, as the page plays it: when the first piece of each
 * message's words starts to sound (the speech stream's `event_id`), and when nothing more
 * will sound (the stream ended, could not be opened, or was stopped). A listener that
 * comes later is told what was said before it.
 */
export class VoiceLane {
  private readonly cues: Cue[] = []
  private readonly listeners = new Set<(cue: Cue) => void>()
  private over = false

  /** The first piece of the words of the message `id` starts to sound in `inMs`. */
  sound(id: number, inMs: number): void {
    if (this.over) return
    this.tell({ kind: 'sound', id, at: Date.now() + inMs })
  }

  /** No more sound is coming for this turn. */
  off(): void {
    if (this.over) return
    this.over = true
    this.tell({ kind: 'off' })
  }

  subscribe(listener: (cue: Cue) => void): () => void {
    for (const cue of this.cues) listener(cue)
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  private tell(cue: Cue): void {
    this.cues.push(cue)
    for (const listener of [...this.listeners]) listener(cue)
  }
}

/**
 * What the events held wait for: a `show`, whether its step's line follows it (`line`);
 * or the sound of the words of the message `id` (`sound`), which a first text gives up
 * when a step follows it (`text`: it was words on the way to a step, not the answer).
 */
type Wait =
  | { kind: 'line'; since: number; until: number }
  | { kind: 'sound'; id: number; until: number; text: boolean }

/**
 * How a live turn's events reach the screen so that a response's screen change, its words
 * and their sound start on one beat. Events are taken in order and given out in order.
 */
export interface Beat {
  /** The turn's words are spoken, and their sound may still come. */
  voice: boolean
  /** The events held, in order. */
  held: TurnEvent[]
  wait: Wait | null
  /** No text has come since the turn's start or since its last step began. */
  fresh: boolean
  /**
   * A step's line stands as the answer and nothing has happened since: the text that takes
   * its place is said after it, not held. Once another step begins, the text after it is
   * the answer's first again (`fresh`).
   */
  standing: boolean
  /** When the first piece of each message's words starts to sound, as the voice told it. */
  sounds: { id: number; at: number }[]
}

/** The events given out, and the beat after them. */
export interface Given {
  beat: Beat
  out: TurnEvent[]
}

export function openBeat(voice: boolean): Beat {
  return { voice, held: [], wait: null, fresh: true, standing: false, sounds: [] }
}

/** What the beat knows of the stream after `event`, whether it is held or not. */
function after(beat: Beat, event: TurnEvent): Beat {
  switch (event.event) {
    case 'early':
      return { ...beat, standing: true, fresh: false }
    case 'delta':
      if (event.data.ending || event.data.text.trim() === '') return beat
      return { ...beat, standing: false, fresh: false }
    case 'tool_call':
      return { ...beat, fresh: true, standing: false }
    default:
      return beat
  }
}

/** Everything held is given out, with `more` after it. */
function release(beat: Beat, more: TurnEvent[] = []): Given {
  return { beat: { ...beat, held: [], wait: null }, out: [...beat.held, ...more] }
}

/** Takes `event` with nothing held. */
function place(beat: Beat, event: TurnEvent, now: number): Given {
  const next = after(beat, event)
  const hold = (wait: Wait): Given => due({ ...next, held: [event], wait }, now)
  const sound = (text: boolean) => hold({ kind: 'sound', id: event.id, until: now + SYNC_BOUND_MS, text })
  if (event.event === 'show') return hold({ kind: 'line', since: now, until: now + LINE_GRACE_MS })
  if (event.event === 'early' && beat.voice) return sound(false)
  if (
    event.event === 'delta' &&
    beat.voice &&
    !event.data.ending &&
    event.data.text.trim() !== '' &&
    beat.fresh &&
    !beat.standing
  ) {
    return sound(true)
  }
  return { beat: next, out: [event] }
}

/**
 * Takes the next event of the stream. A `show` waits for its step's line, at most
 * `LINE_GRACE_MS`; any other event after it gives it out at once. A show and its line
 * then wait, when the turn is spoken, for the sound of that line, at most `SYNC_BOUND_MS`
 * from the show; so does a spoken turn's line with no show before it, and its first text
 * after its start or a step's start, unless a step's line stands. A first text held is
 * given out at once when a step or a question follows it. Events behind what is held
 * wait behind it, and `done` gives out everything.
 */
export function admit(beat: Beat, event: TurnEvent, now: number): Given {
  const wait = beat.wait
  if (wait === null) return place(beat, event, now)
  if (event.event === 'done') return release(beat, [event])
  if (wait.kind === 'line') {
    if (event.event !== 'early') {
      const shown = release(beat)
      const placed = place(shown.beat, event, now)
      return { beat: placed.beat, out: [...shown.out, ...placed.out] }
    }
    const next = { ...after(beat, event), held: [...beat.held, event] }
    if (!beat.voice) return release(next)
    return due({ ...next, wait: { kind: 'sound', id: event.id, until: wait.since + SYNC_BOUND_MS, text: false } }, now)
  }
  if (wait.text && (event.event === 'tool_call' || event.event === 'decision')) {
    return release(after(beat, event), [event])
  }
  return { beat: { ...after(beat, event), held: [...beat.held, event] }, out: [] }
}

/** When the sound waited for starts: the first piece of those words or of any later ones. */
function soundAt(beat: Beat, id: number): number | undefined {
  const later = beat.sounds.filter((sound) => sound.id >= id).map((sound) => sound.at)
  return later.length > 0 ? Math.min(...later) : undefined
}

/** Gives out what is held once what it waits for has come, or its bound has passed. */
export function due(beat: Beat, now: number): Given {
  const wait = beat.wait
  if (wait === null) return { beat, out: [] }
  if (now >= wait.until) return release(beat)
  if (wait.kind === 'sound') {
    const at = soundAt(beat, wait.id)
    if (at !== undefined && now >= at) return release(beat)
  }
  return { beat, out: [] }
}

/** When `due` is next to be asked, or `null` when nothing is held. */
export function nextAt(beat: Beat): number | null {
  const wait = beat.wait
  if (wait === null) return null
  if (wait.kind === 'line') return wait.until
  const at = soundAt(beat, wait.id)
  return at === undefined ? wait.until : Math.min(at, wait.until)
}

/** The voice told when the words of the message `id` start to sound. */
export function heard(beat: Beat, id: number, at: number, now: number): Given {
  return due({ ...beat, sounds: [...beat.sounds, { id, at }] }, now)
}

/** No more sound is coming: nothing waits for it. */
export function silent(beat: Beat): Given {
  return release({ ...beat, voice: false })
}

/** Everything held is given out now (the stream broke, or the turn was left). */
export function flush(beat: Beat): Given {
  return release(beat)
}

/**
 * Drives a `Beat` for one reading of a turn's stream: it takes each event (`admit`), and
 * gives out what is due to `release`, in order, at once or when its sound or its bound
 * comes. `voice`: the lane of the turn's spoken answer, or `null` for a turn not spoken.
 */
export class BeatGate {
  private beat: Beat
  private timer: ReturnType<typeof setTimeout> | undefined
  private readonly unsubscribe: () => void
  private readonly release: (events: TurnEvent[]) => void

  constructor(voice: VoiceLane | null, release: (events: TurnEvent[]) => void) {
    this.release = release
    this.beat = openBeat(voice !== null)
    this.unsubscribe =
      voice?.subscribe((cue) =>
        this.take(cue.kind === 'off' ? silent(this.beat) : heard(this.beat, cue.id, cue.at, Date.now())),
      ) ?? (() => {})
  }

  admit(event: TurnEvent): void {
    this.take(admit(this.beat, event, Date.now()))
  }

  /** The reading is over: what is held is given out, and nothing more is waited for. */
  close(): void {
    this.unsubscribe()
    clearTimeout(this.timer)
    this.take(flush(this.beat))
    clearTimeout(this.timer)
  }

  private take(step: Given): void {
    this.beat = step.beat
    clearTimeout(this.timer)
    const at = nextAt(step.beat)
    if (at !== null) {
      this.timer = setTimeout(() => this.take(due(this.beat, Date.now())), Math.max(0, at - Date.now()))
    }
    if (step.out.length > 0) this.release(step.out)
  }
}
