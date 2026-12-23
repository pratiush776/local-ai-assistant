import { pastedPieces, stretchesAfter, type Stretch } from './pasted'

/** What stands in the message field. */
export interface MessageDraft {
  text: string
  voiceInput: boolean
  /** Which of `text` was pasted. */
  pasted: readonly Stretch[]
  /** Every text pasted since the field was last sent: Undo brings one back that was taken out, and does not say that it was pasted. */
  clips: readonly string[]
}

export const EMPTY_DRAFT: MessageDraft = { text: '', voiceInput: false, pasted: [], clips: [] }

/** The draft once the person has edited the field, by pasting (`paste`) or not. */
export function editDraft(draft: MessageDraft, text: string, paste: boolean): MessageDraft {
  const clip = paste ? pastedPieces(text, stretchesAfter(draft.text, [], text, true)) : []
  return {
    text,
    voiceInput: false,
    pasted: stretchesAfter(draft.text, draft.pasted, text, paste),
    clips: [...draft.clips, ...clip],
  }
}

/** The texts pasted into the draft, each as it stands in it. */
export function pastedInto({ text, pasted, clips }: MessageDraft): string[] {
  return [...new Set([...pastedPieces(text, pasted), ...clips.filter(clip => text.includes(clip))])]
}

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
    clips: [...previous.clips, ...added.clips],
  }
}

/** The words wait to be read over: the person asked for that, or a draft is open. */
export function needsReview(options: { review?: boolean; draft: boolean }) {
  return !!(options.review || options.draft)
}
