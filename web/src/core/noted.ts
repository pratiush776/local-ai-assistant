import type { Noted } from './types'

/** How often a chat is read again while what was said in it is being noted, in ms. */
export const NOTING_POLL_MS = 1500

/**
 * What a message changed in the notes, in one line: the notes it gave, what it left open,
 * and how many older ones it took out or settled. Never the words that went: they may be
 * what the person wanted gone.
 */
export function notedLine({ lines, open, out, settled }: Noted): string {
  const parts: string[] = []
  if (lines.length > 0) parts.push(`Noted: ${lines.join(' · ')}`)
  if (open.length > 0) parts.push(`Still open: ${open.join(' · ')}`)
  if (out > 0) {
    parts.push(parts.length === 0 ? 'Taken out of your notes'
      : out === 1 ? 'an older note taken out' : `${out} older notes taken out`)
  }
  if (settled > 0) {
    const one = parts.length === 0 ? 'One thing' : 'one thing'
    parts.push(`${settled === 1 ? one : `${settled} things`} no longer open`)
  }
  return parts.join(' · ')
}
