import { countByKind } from './calendar'
import type { Ref } from './types'

/** The most rows an app's list ever holds: past them, a search finds the rest. */
export const LIST_CEILING = 200

/**
 * A new list asked for and not in yet: a tab pressed (`tab`) or a search made (`tab` is
 * `null`). `run` names the wait, which goes on while presses follow each other.
 */
export interface ListAsk {
  run: number
  tab: string | null
}

/** How long a new list may take before the list says it is on its way, in ms. */
export const ASKING_SHOWN_MS = 150

/** The quiet row under the tabs while a new list is on its way. */
export function askingLine(ask: ListAsk): string {
  return ask.tab === null ? 'Searching…' : 'Loading…'
}

/** What the polite live region says while a new list is on its way (`label`: the tab's). */
export function askingSaid(ask: ListAsk, label: string | undefined): string {
  return ask.tab === null ? 'Searching…' : `Loading ${label ?? ''}`.trim()
}

/** What a list of each app holds, one and several. */
const NOUNS: Record<string, [string, string]> = {
  mail: ['email', 'emails'],
  reminders: ['reminder', 'reminders'],
  knowledge: ['item', 'items'],
}

/**
 * What a polite live region says once a batch of `rows` of `app` has loaded; Calendar's are
 * counted by kind ("20 more events and 5 more reminders loaded").
 */
export function loadedLine(app: string, rows: readonly { ref: Ref }[]): string {
  if (app === 'calendar') return `${countByKind(rows, 'more ')} loaded`
  const count = rows.length
  const [one, several] = NOUNS[app] ?? ['row', 'rows']
  return `${count} more ${count === 1 ? one : several} loaded`
}

/** The quiet line that closes a list stopped at the ceiling; Mail's says how to find the rest. */
export function ceilingLine(app: string): string {
  const line = `That's the first ${LIST_CEILING}.`
  return app === 'mail' ? `${line} Search to find older ones.` : line
}

/** A list stopped at the ceiling: it holds `LIST_CEILING` rows and loads no more. */
export function atCeiling(rows: number, more: boolean): boolean {
  return !more && rows >= LIST_CEILING
}
