import type { SpokenReplies } from './types'

/** The choices of Settings' spoken replies, in the order they are offered. */
export const SPOKEN_REPLIES: readonly SpokenReplies[] = ['spoken', 'always', 'never']

/**
 * Whether a message's answer is read aloud: by Settings' spoken replies, for a message
 * that was `spoken` (held to talk) or typed. The words of a spoken message are sent either
 * way; "never" only keeps its answer silent.
 */
export function speaksReply(choice: SpokenReplies, spoken: boolean): boolean {
  if (choice === 'always') return true
  if (choice === 'never') return false
  return spoken
}
