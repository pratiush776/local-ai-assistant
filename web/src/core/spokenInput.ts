import type { VoiceFinal } from './capture'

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

/** Only user-supplied name candidates already in this conversation. */
export function recentNames(text: string): string[] {
  const candidates = text.slice(-1500).match(/\b[A-Z][a-z]{2,24}(?:['-][A-Z][a-z]+)?\b/g) ?? []
  const common = /^(?:Show|Remind|Actually|Please|Okay|Cancel|What|Where|When|How|Who|Can|Could|Just|Today|Yesterday|Tomorrow|The|That|This|Yes|You|Set|Now|Add|Call|Move|Open|Tell|Thanks|Send|Don|Let)$/
  return [...new Set(candidates.reverse().filter(word => !common.test(word)))].slice(0, 8)
}

export function reviewPrompt(result: VoiceFinal, pending: boolean) {
  if (pending) return 'Check the request above before continuing.'
  if (result.review === 'name') return 'Did I hear the name right?'
  if (result.review === 'time') return 'Did I hear the time right?'
  if (result.review === 'number') return 'Did I get the number right?'
  if (result.review === 'negation') return 'Could you check what you want me to do?'
  if (result.review) return 'Did I hear that right?'
  return 'Review your message'
}

/** Show only the replacement words on the button. The original stays editable. */
export function suggestedWords(original: string, suggestion: string) {
  const before = original.trim().split(/\s+/)
  const after = suggestion.trim().split(/\s+/)
  let start = 0
  while (start < after.length && before[start] === after[start]) start++
  let end = 0
  while (end < Math.min(before.length, after.length) - start &&
    before.at(-1 - end) === after.at(-1 - end)) end++
  return after.slice(start, after.length - end).join(' ') || suggestion
}

export function needsReview(final: VoiceFinal, options: { review?: boolean; pending: boolean; draft: boolean }) {
  return !!(options.review || options.pending || options.draft || final.review)
}
