/**
 * The stopwatch of a spoken turn, as it is sent to the backend (`/v0/voice/timings`): ms on
 * the page's clock, from the release of the microphone unless named otherwise. Only what was
 * measured is there.
 */
export interface VoiceTimings {
  press_to_capture_ms?: number
  held_ms?: number
  release_to_words_ms?: number
  stt_ms?: number
  release_to_first_text_ms?: number
  release_to_first_audio_ms?: number
  release_to_first_sound_ms?: number
  first_synth_ms?: number
  first_sentence_chars?: number
  /** The length of sound of the first piece. */
  first_piece_ms?: number
  /** Times the sound ran dry before its next piece came. */
  gaps?: number
  output_latency_ms?: number
}

/** The moments of a spoken turn, by `performance.now()`, and what the backend measured. */
export interface Marks {
  press: number
  /** The first samples came from the microphone. */
  capture?: number
  release?: number
  /** The words came back from the backend. */
  words?: number
  /** The backend's time in speech-to-text. */
  sttMs?: number
  /** The answer's first text arrived. */
  firstText?: number
  /** The first piece of speech arrived. */
  firstAudio?: number
  /** The first piece starts to sound (its scheduled start). */
  firstSound?: number
  firstSynthMs?: number
  firstSentenceChars?: number
  firstPieceMs?: number
  /** Pieces that started later than the one before them ended: the sound ran dry. */
  gaps?: number
  outputLatencyMs?: number
}

const since = (from: number | undefined, to: number | undefined) =>
  from === undefined || to === undefined ? undefined : Math.round(to - from)

/** The record of a spoken turn's marks; what was not measured is left out. */
export function timingsOf(marks: Marks): VoiceTimings {
  const { press, release } = marks
  const record: VoiceTimings = {
    press_to_capture_ms: since(press, marks.capture),
    held_ms: since(press, release),
    release_to_words_ms: since(release, marks.words),
    stt_ms: marks.sttMs,
    release_to_first_text_ms: since(release, marks.firstText),
    release_to_first_audio_ms: since(release, marks.firstAudio),
    release_to_first_sound_ms: since(release, marks.firstSound),
    first_synth_ms: marks.firstSynthMs,
    first_sentence_chars: marks.firstSentenceChars,
    first_piece_ms: marks.firstPieceMs,
    gaps: marks.gaps,
    output_latency_ms: marks.outputLatencyMs === undefined ? undefined : Math.round(marks.outputLatencyMs),
  }
  return Object.fromEntries(
    Object.entries(record).filter(([, value]) => value !== undefined),
  ) as VoiceTimings
}

const seconds = (ms: number) => `${(ms / 1000).toFixed(1)} s`

/**
 * The record as one line, in seconds, and the gaps when there were any:
 * `words 0.2 s · first text 0.9 s · first sound 1.6 s · 2 gaps`.
 */
export function timingsLine(timings: VoiceTimings): string {
  const parts: [string, number | undefined][] = [
    ['words', timings.release_to_words_ms],
    ['first text', timings.release_to_first_text_ms],
    ['first sound', timings.release_to_first_sound_ms],
  ]
  const line = parts
    .filter((part): part is [string, number] => part[1] !== undefined)
    .map(([name, ms]) => `${name} ${seconds(ms)}`)
  const gaps = timings.gaps ?? 0
  if (gaps > 0) line.push(`${gaps} ${gaps === 1 ? 'gap' : 'gaps'}`)
  return line.join(' · ')
}
