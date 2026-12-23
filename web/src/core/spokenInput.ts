import { stretchesAfter, type Stretch } from './pasted'

/** What stands in the message field. */
export interface MessageDraft {
  text: string
  voiceInput: boolean
  /** Which of `text` was pasted. */
  pasted: readonly Stretch[]
}

export const EMPTY_DRAFT: MessageDraft = { text: '', voiceInput: false, pasted: [] }

/** A reviewed or retried recording stays voice unless mixed with a typed draft. */
export function mergeDraft(previous: MessageDraft, added: MessageDraft): MessageDraft {
  const kept = previous.text.trimEnd()
  const text = [kept, added.text].filter(Boolean).join(' ')
  const moved = text.length - added.text.length
  return {
    text,
    voiceInput: added.voiceInput && (!previous.text.trim() || previous.voiceInput),
    pasted: [
      ...stretchesAfter(previous.text, previous.pasted, kept, false),
      ...added.pasted.map(({ from, to }) => ({ from: from + moved, to: to + moved })),
    ],
  }
}

/** The words wait to be read over: the person asked for that, or a draft is open. */
export function needsReview(options: { review?: boolean; draft: boolean }) {
  return !!(options.review || options.draft)
}
