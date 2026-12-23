import type { Noted } from './types'

/** How often a chat is read again while what was said in it is being noted, in ms. */
export const NOTING_POLL_MS = 1500

/**
 * What a message changed in the notes, in one line: the notes it gave, and how many older
 * ones it took out. Never the words that went: they may be what the person wanted gone.
 */
export function notedLine({ lines, out }: Noted): string {
  if (lines.length === 0) return 'Taken out of your notes'
  const went = out === 0 ? [] : [out === 1 ? 'an older note taken out' : `${out} older notes taken out`]
  return `Noted: ${[...lines, ...went].join(' · ')}`
}
