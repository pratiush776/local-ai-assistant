import type { OwnerNote } from './meeting'

/** How many of what is still open stand on Today until the rest is asked for. */
export const OPEN_SHOWN = 5

export interface OpenRow {
  note: OwnerNote
  /** Ticked off here. */
  done: boolean
}

/** A row ticked off here, or put back and not read again yet. */
export interface HeldRow extends OpenRow {
  /** The rows under it when it was ticked, by id. */
  under: string[]
  /** Its change is out: a second press waits for it. */
  busy: boolean
}

/**
 * What is still open, as drawn: the open ones of the notes as last read, in their order,
 * and those ticked here (`held`, by id) as they were ticked, each at its place, whether or
 * not they were read.
 */
export function openRows(notes: OwnerNote[], held: ReadonlyMap<string, HeldRow>): OpenRow[] {
  const rows = notes.filter((note) => note.kind === 'open').map((note): OpenRow => {
    const kept = held.get(note.id)
    return kept?.done ? { note: kept.note, done: true } : { note, done: false }
  })
  const placeOf = (id: string) => rows.findIndex((row) => row.note.id === id)
  for (const [id, { note, done, under }] of held) {
    if (placeOf(id) >= 0) continue
    const next = under.map(placeOf).find((place) => place >= 0) ?? rows.length
    rows.splice(next, 0, { note, done })
  }
  return rows
}

/** The person's first message of a chat about something still open. The backend knows its beginning. */
export const talkAbout = (text: string) => `Let's talk about this: ${text.trim().replace(/\.+$/, '')}.`
