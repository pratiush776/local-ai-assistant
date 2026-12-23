interface MessageDraft {
  text: string
  voiceInput: boolean
}

/** A reviewed or retried recording stays voice unless mixed with a typed draft. */
export function mergeDraft(previous: MessageDraft, added: MessageDraft): MessageDraft {
  return {
    text: [previous.text.trimEnd(), added.text].filter(Boolean).join(' '),
    voiceInput: added.voiceInput && (!previous.text.trim() || previous.voiceInput),
  }
}

/** The words wait to be read over: the person asked for that, or a draft is open. */
export function needsReview(options: { review?: boolean; draft: boolean }) {
  return !!(options.review || options.draft)
}
