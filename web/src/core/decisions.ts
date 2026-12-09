import type { Decision, Outcome, Part } from './types'

/** The questions that a later one corrects: every `replaces` among the turns drawn. */
export function replacedIds(turns: readonly Part[][]): Set<string> {
  const ids = new Set<string>()
  for (const parts of turns) {
    for (const part of parts) {
      if (part.type === 'decision' && part.decision.replaces !== null) {
        ids.add(part.decision.replaces)
      }
    }
  }
  return ids
}

/**
 * A turn's parts in order, each question with the outcome it is drawn with. A question
 * still `waiting` in a turn that is no longer the chat's last was left: a message was sent
 * instead. One that a later question names in `replaces` was corrected: `replaced`.
 */
export function shownParts(parts: Part[], last: boolean, replaced: ReadonlySet<string>): Part[] {
  return parts.map((part) => {
    if (part.type !== 'decision') return part
    const unanswered = part.outcome === 'waiting' || part.outcome === 'left'
    if (unanswered && replaced.has(part.decision.request_id)) {
      return { ...part, outcome: 'replaced' }
    }
    if (part.outcome === 'waiting' && !last) return { ...part, outcome: 'left' }
    return part
  })
}

/** The question waiting for an answer among parts as drawn (`shownParts`), if there is one. */
export function waitingDecision(parts: Part[]): Decision | undefined {
  for (const part of parts) {
    if (part.type === 'decision' && part.outcome === 'waiting') return part.decision
  }
  return undefined
}

/** What a turn's copy button copies: its text parts, a blank line between two. */
export function copyText(parts: Part[]): string {
  return parts
    .flatMap((part) => (part.type === 'text' ? [part.text] : []))
    .join('\n\n')
}

/** A card that asks to make something that is then made as a job: a picture or a video. */
export const asksForMedia = (decision: Decision): boolean => decision.kind === 'picture' || decision.kind === 'video'

/**
 * A picture or a video started on a yes (outcome `done`): nothing is drawn in its card's
 * place, as the job's tile that follows is its receipt. Any other outcome keeps its line.
 */
export const mediaStarted = (part: Part): boolean =>
  part.type === 'decision' && part.outcome === 'done' && asksForMedia(part.decision)

/**
 * The one line that takes an answered card's place (web/API.md, the Outcome table): `done`
 * a tick, the words and the values; `quiet` a muted line; `alert` a circled "!" and the
 * sentence.
 */
export type Receipt =
  | { look: 'done'; words: string; values: string }
  | { look: 'quiet' | 'alert'; words: string }

const UNCERTAIN =
  'This may not have happened: Splash stopped while doing it. Check before asking again.'

/** The receipt for a question's outcome; `null` while it is still a card. */
export function receiptOf(decision: Decision, outcome: Outcome): Receipt | null {
  switch (outcome) {
    case 'waiting':
    case 'doing':
      return null
    case 'done':
      return {
        look: 'done',
        words: decision.done,
        values: decision.rows.map((row) => row.value).join(', '),
      }
    case 'failed':
      return { look: 'alert', words: `${decision.failed}.` }
    case 'uncertain':
      return { look: 'alert', words: UNCERTAIN }
    case 'declined':
      return { look: 'quiet', words: `${decision.not_done}.` }
    case 'left':
      return { look: 'quiet', words: `${decision.not_done}: you sent a message instead.` }
    case 'replaced':
      return { look: 'quiet', words: `${decision.not_done}: you changed it.` }
  }
}
