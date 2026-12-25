import { ApiError } from './api'
import { REFUSED_LINE } from './apps'
import type { Decision, Outcome, Part, Undo } from './types'

/** A change of a turn, asked about or made at once, with what became of it. */
interface Changed {
  change: Decision
  outcome: Outcome
  undo: Undo
}

/** The change `part` is about; `null` for a part of any other kind. */
export function changeOf(part: Part): Changed | null {
  if (part.type === 'change') return part
  return part.type === 'decision' ? { change: part.decision, outcome: part.outcome, undo: part.undo } : null
}

/**
 * `parts` with what the receipt of the change `requestId` offers from now on. The same array
 * when none of them is that change, or when it says so already.
 */
export function withUndo(parts: Part[], requestId: string, undo: Undo): Part[] {
  const says = (part: Part) => {
    const changed = changeOf(part)
    return changed?.change.request_id === requestId && changed.undo !== undo
  }
  if (!parts.some(says)) return parts
  return parts.map((part) =>
    (part.type === 'change' || part.type === 'decision') && says(part) ? { ...part, undo } : part,
  )
}

/** A press on a receipt's Undo: how the receipt is drawn since, and the line under it. */
export interface UndoPress {
  undo: Undo
  line: string | null
}

/**
 * What a receipt offers, as drawn: pressed, it is undone at once and stays so, also while the
 * chat as read is from before the press; else what the chat says.
 */
export const drawnUndo = (undo: Undo, press: UndoPress | undefined): Undo => (press?.undo === 'done' ? 'done' : undo)

/** What the route answered a press: back as it was, or left as it is, with the line that says why. */
export const answeredPress = (undo: 'done' | null, line: string): UndoPress => ({
  undo,
  line: undo === 'done' ? null : line,
})

/** A press refused or failed: the receipt keeps its Undo, and a line says why. */
export function failedPress(error: unknown): UndoPress {
  const word = error instanceof ApiError && error.status === 409 ? error.error : null
  return {
    undo: 'open',
    line: word === 'busy' || word === 'away' ? REFUSED_LINE[word] : "Couldn't undo that just now.",
  }
}
