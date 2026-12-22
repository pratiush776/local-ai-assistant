import type { StopCode } from './types'

export interface Ending {
  line: string
  /** Whether "Try again" is offered (on the chat's last turn only). */
  retry: boolean
}

const noAnswer: Ending = { line: "I couldn't answer just now. Your Mac may be busy.", retry: true }

/** The sentence under a turn for each way it can end; `null` shows no line. */
export const ENDINGS: Record<StopCode, Ending | null> = {
  cancelled: { line: 'You stopped this answer.', retry: true },
  cut_off: { line: 'This answer was cut off before it finished.', retry: true },
  time: { line: 'This took too long, so I stopped.', retry: true },
  repeat: { line: 'I got stuck repeating a step, so I stopped.', retry: true },
  empty: noAnswer,
  model_error: noAnswer,
  model_in_use: {
    line: 'Another Splash on this Mac is using the model. Close it, then try again.',
    retry: true,
  },
  model_missing: { line: "My model isn't on this Mac, so I can't answer.", retry: true },
  context_overflow: {
    line: 'This chat has grown too long for me to read. Start a new chat and ask again.',
    retry: false,
  },
  busy: { line: "I'm still finishing something else in this chat.", retry: true },
  max_steps: null,
  working_room: null,
  // The question card says it.
  needs_decision: null,
  taken_back: null,
  unsupported: { line: "I can't see pictures yet.", retry: false },
}

/**
 * The ending for a turn's `stopped`, in the backend's own words (`sentence`) where it wrote
 * them. A code this table does not know reads as `model_error`.
 */
export function endingFor(stopped: string | null, sentence: string | null = null): Ending | null {
  if (stopped === null) return null
  const ending = Object.hasOwn(ENDINGS, stopped) ? ENDINGS[stopped as StopCode] : ENDINGS.model_error
  return ending && sentence ? { ...ending, line: sentence } : ending
}
