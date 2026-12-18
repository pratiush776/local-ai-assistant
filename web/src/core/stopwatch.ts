/**
 * The stopwatch of a spoken turn, as it is sent to the backend (`/v0/voice/timings`): ms on
 * the page's clock, from the release of the microphone unless named otherwise. Only what was
 * measured is there.
 */
export interface VoiceTimings {
  /** The microphone was already open at the press. */
  warm?: boolean
  /** How much sound from before the press is in the clip. */
  preroll_ms?: number
  /** Whether the browser applied its noise suppression to the microphone. */
  noise_suppression?: boolean
  press_to_capture_ms?: number
  held_ms?: number
  release_to_words_ms?: number
  release_to_agent_ms?: number
  release_to_tool_ms?: number
  release_to_result_ms?: number
  first_partial_ms?: number
  endpoint_ms?: number
  interrupt_ms?: number
  stt_ms?: number
  release_to_first_text_ms?: number
  release_to_first_audio_ms?: number
  release_to_first_sound_ms?: number
  first_synth_ms?: number
  first_sentence_chars?: number
  /** The length of sound of the first piece. */
  first_piece_ms?: number
  /** Times the sound ran dry inside a sentence: a break. */
  gaps?: number
  /** Times the sound had ended before a new sentence's first piece came: a pause. */
  waits?: number
  /** The longest lateness of a piece, of either kind. */
  longest_gap_ms?: number
  /** The `seq` of the first piece that came late inside a sentence. */
  first_gap_piece?: number
  output_latency_ms?: number
}

/** The moments of a spoken turn, by `performance.now()`, and what the backend measured. */
export interface Marks {
  press: number
  /** The microphone was already open at the press. */
  warm?: boolean
  /** How much sound from before the press is in the clip. */
  prerollMs?: number
  /** What the browser applied of the microphone's noise suppression. */
  noiseSuppression?: boolean
  /** The first samples of the clip came from the microphone. */
  capture?: number
  release?: number
  /** The words came back from the backend. */
  words?: number
  /** The backend's time in speech-to-text. */
  sttMs?: number
  agentStarted?: number
  firstTool?: number
  toolResult?: number
  firstPartialMs?: number
  endpointMs?: number
  interruptMs?: number
  /** The answer's first text arrived. */
  firstText?: number
  /** The first piece of speech arrived. */
  firstAudio?: number
  /** The first piece starts to sound (its scheduled start). */
  firstSound?: number
  firstSynthMs?: number
  firstSentenceChars?: number
  firstPieceMs?: number
  /** Later pieces of a sentence that started late: the sound ran dry inside it. */
  gaps?: number
  /** First pieces of a sentence that started late: a pause between sentences. */
  waits?: number
  /** The longest lateness of a piece, of either kind. */
  longestGapMs?: number
  /** The `seq` of the first later piece of a sentence that started late. */
  firstGapPiece?: number
  outputLatencyMs?: number
}

const since = (from: number | undefined, to: number | undefined) =>
  from === undefined || to === undefined ? undefined : Math.round(to - from)

const whole = (ms: number | undefined) => (ms === undefined ? undefined : Math.round(ms))

/** The record of a spoken turn's marks; what was not measured is left out. */
export function timingsOf(marks: Marks): VoiceTimings {
  const { press, release } = marks
  const record: VoiceTimings = {
    warm: marks.warm,
    preroll_ms: whole(marks.prerollMs),
    noise_suppression: marks.noiseSuppression,
    press_to_capture_ms: since(press, marks.capture),
    held_ms: since(press, release),
    release_to_words_ms: since(release, marks.words),
    stt_ms: marks.sttMs,
    release_to_agent_ms: since(release, marks.agentStarted),
    release_to_tool_ms: since(release, marks.firstTool),
    release_to_result_ms: since(release, marks.toolResult),
    first_partial_ms: whole(marks.firstPartialMs),
    endpoint_ms: whole(marks.endpointMs),
    interrupt_ms: whole(marks.interruptMs),
    release_to_first_text_ms: since(release, marks.firstText),
    release_to_first_audio_ms: since(release, marks.firstAudio),
    release_to_first_sound_ms: since(release, marks.firstSound),
    first_synth_ms: marks.firstSynthMs,
    first_sentence_chars: marks.firstSentenceChars,
    first_piece_ms: marks.firstPieceMs,
    gaps: marks.gaps,
    waits: marks.waits,
    longest_gap_ms: whole(marks.longestGapMs),
    first_gap_piece: marks.firstGapPiece,
    output_latency_ms: whole(marks.outputLatencyMs),
  }
  return Object.fromEntries(
    Object.entries(record).filter(([, value]) => value !== undefined),
  ) as VoiceTimings
}

const seconds = (ms: number) => `${(ms / 1000).toFixed(1)} s`

/**
 * The record as one line, in seconds, and the breaks (the sound ran dry inside a sentence)
 * when there were any: `words 0.2 s · first text 0.9 s · first sound 1.6 s · 2 breaks`.
 * Pauses between sentences are recorded, not shown.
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
  const breaks = timings.gaps ?? 0
  if (breaks > 0) line.push(`${breaks} ${breaks === 1 ? 'break' : 'breaks'}`)
  return line.join(' · ')
}
