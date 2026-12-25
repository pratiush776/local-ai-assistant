import type { TurnEvent } from './types'

/** The longest a response's words wait for their sound. */
export const SYNC_BOUND_MS = 1200

/**
 * What a spoken turn's voice says: the sound of a message's words starts at `at` (ms,
 * `Date.now`); no more sound is coming; or a second of the answer has been heard (all of a
 * shorter one), with `any` false when none of it was or will be.
 */
export type Cue = { kind: 'sound'; id: number; at: number } | { kind: 'off' } | { kind: 'heard'; any: boolean }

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
  private answered = false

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

  /** A second of the answer has been heard, or all there is of it; `any` false: nothing was or will be. Told once. */
  heard(any: boolean): void {
    if (this.answered) return
    this.answered = true
    this.tell({ kind: 'heard', any })
  }

  /** The answer is not played at all. */
  silent(): void {
    this.off()
    this.heard(false)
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

/** The events held wait for the sound of the words of the message `id`, at most until `until`. */
interface Wait {
  id: number
  until: number
}

/**
 * How a live turn's events reach the screen so that a response's words and their sound
 * start on one beat. Events are taken in order and given out in order.
 */
export interface Beat {
  /** The turn's words are spoken, and their sound may still come. */
  voice: boolean
  /** The events held, in order. */
  held: TurnEvent[]
  wait: Wait | null
  /** No text has come since the turn's start or since a step was last named or began. */
  fresh: boolean
  /** When the first piece of each message's words starts to sound, as the voice told it. */
  sounds: { id: number; at: number }[]
}

/** The events given out, and the beat after them. */
export interface Given {
  beat: Beat
  out: TurnEvent[]
}

export function openBeat(voice: boolean): Beat {
  return { voice, held: [], wait: null, fresh: true, sounds: [] }
}

/** What the beat knows of the stream after `event`, whether it is held or not. */
function after(beat: Beat, event: TurnEvent): Beat {
  switch (event.event) {
    case 'delta':
      if (event.data.ending || event.data.text.trim() === '') return beat
      return { ...beat, fresh: false }
    case 'naming':
    case 'tool_call':
      return { ...beat, fresh: true }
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
  if (event.event === 'delta' && beat.voice && !event.data.ending && event.data.text.trim() !== '' && beat.fresh) {
    return due({ ...next, held: [event], wait: { id: event.id, until: now + SYNC_BOUND_MS } }, now)
  }
  return { beat: next, out: [event] }
}

/**
 * Takes the next event of the stream. The first text of a spoken turn, and its first after
 * a step was named or began, waits for its sound, at most `SYNC_BOUND_MS`. A step that is
 * named or begins, a question, or a change made, gives it out at once: it was words on the
 * way there, not the answer. Any other event waits behind it, and `done` gives out everything.
 */
export function admit(beat: Beat, event: TurnEvent, now: number): Given {
  if (beat.wait === null) return place(beat, event, now)
  switch (event.event) {
    case 'naming':
    case 'tool_call':
    case 'decision':
    case 'change':
    case 'done':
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
  const at = soundAt(beat, wait.id)
  if (at !== undefined && now >= at) return release(beat)
  return { beat, out: [] }
}

/** When `due` is next to be asked, or `null` when nothing is held. */
export function nextAt(beat: Beat): number | null {
  const wait = beat.wait
  if (wait === null) return null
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
      voice?.subscribe((cue) => {
        if (cue.kind === 'off') this.take(silent(this.beat))
        if (cue.kind === 'sound') this.take(heard(this.beat, cue.id, cue.at, Date.now()))
      }) ?? (() => {})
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
