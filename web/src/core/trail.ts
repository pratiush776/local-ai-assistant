import { appName } from './apps'
import { countByKind } from './calendar'
import type { ShownList, ShownPart, Step } from './types'

/**
 * The words of a turn's line (components/Trail.tsx): the summary of what Splash did, and
 * what Open opens again.
 */

/** The words for an item of each kind, one and many. */
const NOUNS: Record<string, [string, string]> = {
  mail: ['email', 'emails'],
  draft: ['draft', 'drafts'],
  reminder: ['reminder', 'reminders'],
  event: ['event', 'events'],
  memory: ['memory', 'memories'],
  person: ['person', 'people'],
  file: ['file', 'files'],
}
const ITEM: [string, string] = ['item', 'items']

/** "an email", "a reminder". */
const one = (noun: string) => `${/^[aeiou]/.test(noun) ? 'an' : 'a'} ${noun}`

/** The kind of the items of an app's lists, where it holds one kind. */
const APP_KINDS: Record<string, string> = { mail: 'mail', reminders: 'reminder', calendar: 'event', clock: 'reminder' }

/**
 * What a list or an item shown says it was: the item open ("Opened an email"), else how
 * many rows of which kind ("Showed 6 emails"; "items" when the kinds differ, but events and
 * reminders all still held are each counted, "Showed 2 events and 1 reminder"; by its app's
 * kind when none of its rows is held any more), else the app ("Opened Calendar").
 */
function shownWords({ show, count }: ShownPart): string {
  if (show.open !== null) return `Opened ${one((NOUNS[show.open.kind] ?? ITEM)[0])}`
  if (count === 0) return `Opened ${appName(show.app)}`
  const kinds = new Set(show.rows.map((row) => row.ref.kind))
  const mixed = kinds.size === 2 && kinds.has('event') && kinds.has('reminder')
  if (mixed && show.rows.length === count) return `Showed ${countByKind(show.rows)}`
  if (kinds.size === 0 && APP_KINDS[show.app]) kinds.add(APP_KINDS[show.app])
  const [single, many] = kinds.size === 1 ? (NOUNS[[...kinds][0]] ?? ITEM) : ITEM
  return `Showed ${count} ${count === 1 ? single : many}`
}

/**
 * The summary of what Splash did in a turn, written from its steps and what it showed: the
 * most important first, which is what it showed last (`shownWords`), else the line of its
 * last step done (else of its last step); then how many steps, when there is more than one.
 */
export function summaryOf(steps: Step[], shown: ShownPart | undefined): string {
  const lead = shown
    ? shownWords(shown)
    : ([...steps].reverse().find((step) => step.ok) ?? steps.at(-1))?.line
  const count = steps.length > 1 ? `${steps.length} steps` : null
  return [lead, count].filter(Boolean).join(' · ')
}

/** The words a shown list or item is opened again by: the list's own, else the app's name. */
export const openWords = (show: ShownList) => (show.what ? show.what.label : appName(show.app))
