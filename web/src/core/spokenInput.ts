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

export function reviewPrompt(pending: boolean) {
  return pending ? 'Check the request above before continuing.' : 'Review your message'
}

/** The words wait to be read over: the person asked for that, or a question or a draft is open. */
export function needsReview(options: { review?: boolean; pending: boolean; draft: boolean }) {
  return !!(options.review || options.pending || options.draft)
}
