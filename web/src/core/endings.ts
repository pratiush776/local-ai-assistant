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
  context_overflow: {
    line: 'This chat has grown too long for me to read. Start a new chat and ask again.',
    retry: false,
  },
  needs_decision: { line: "I can't change things yet, only look them up.", retry: false },
  busy: { line: "I'm still finishing something else in this chat.", retry: true },
  max_steps: null,
  working_room: null,
}

/** The ending for a turn's `stopped`. A code this table does not know reads as `model_error`. */
export function endingFor(stopped: string | null): Ending | null {
  if (stopped === null) return null
  return Object.hasOwn(ENDINGS, stopped) ? ENDINGS[stopped as StopCode] : ENDINGS.model_error
}
