import type { Look } from './looks'

export const PROFILE = ['desktop-profile']
export const OWNER = ['owner']
export const MEETING = ['meeting']
export const ABOUT_TAB = 'about-me'

export interface OwnerNote {
  id: string
  kind: Heading
  text: string
  source: string
  state: 'saved'
  revision: number
  turn_id?: string | null
  memory_id?: string | null
  /** When it was told, ISO 8601. */
  observed_at: string | null
  spaces?: string[]
}

export interface NoteChange {
  action: 'edit' | 'forget' | 'link' | 'done' | 'undone'
  revision: number
  text?: string
  space_id?: string
}

export function aboutMe(look: Look | null) {
  return look?.app === 'knowledge' && 'tab' in look.list && look.list.tab === ABOUT_TAB
}

/** The kinds of line on the first meeting's paper, in its order; the name stands alone, large. */
export const HEADINGS = {
  name: null, mind: 'On your mind', day: 'Your days', way: 'How to talk to you', also: 'Also',
  open: 'Still open',
} as const
export type Heading = keyof typeof HEADINGS

export interface MeetingLine {
  id: number
  heading: Heading
  text: string
}

/** The first meeting as the backend has it (web/API.md). */
export interface Meeting {
  state: 'new' | 'talking' | 'done' | 'skipped'
  thread_id: string | null
  hello: string | null
  lines: MeetingLine[]
  missing: Heading[]
  closing: boolean
  question: string | null
  writing: boolean
}

/** How often the paper is read again while its notes are written, in ms. */
export const NOTES_POLL_MS = 1000
/** How long the question waits for the notes of the answer before it, in ms. */
export const NOTES_WAIT_MS = 8000

/** A line as drawn: `still` when it stood there already, `new` as it writes itself in, `gone` on its way out. */
export interface DrawnLine extends MeetingLine {
  is: 'still' | 'new' | 'gone'
}

/**
 * What the paper draws once its lines are `lines`: a new one, or one whose words changed,
 * writes itself in, and one no longer there stays, on its way out, at its place. The same
 * `drawn` when nothing changed.
 */
export function redrawn(drawn: DrawnLine[], lines: MeetingLine[]): DrawnLine[] {
  const now = new Map(lines.map(line => [line.id, line]))
  const next = drawn.map((line): DrawnLine => {
    const there = now.get(line.id)
    now.delete(line.id)
    if (!there) return line.is === 'gone' ? line : { ...line, is: 'gone' }
    return line.is !== 'gone' && there.text === line.text && there.heading === line.heading ? line : { ...there, is: 'new' }
  })
  if (now.size === 0 && next.every((line, at) => line === drawn[at])) return drawn
  return [...next, ...[...now.values()].map((line): DrawnLine => ({ ...line, is: 'new' }))]
}

/** The lines under their headings, in the paper's order; a heading with none is left out. */
export function underHeadings<L extends MeetingLine>(lines: L[]): { heading: Heading; lines: L[] }[] {
  return (Object.keys(HEADINGS) as Heading[])
    .map(heading => ({ heading, lines: lines.filter(line => line.heading === heading) }))
    .filter(section => section.lines.length > 0)
}

/** The lines the question is about: other lines make it another question. */
export const keepId = (lines: MeetingLine[]) =>
  'keep ' + JSON.stringify(lines.map(({ id, heading, text }) => [id, heading, text]))
