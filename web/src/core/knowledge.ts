import { REFUSED_LINE } from './apps'
import { sameRef, type ListName, type Look } from './looks'
import type { AppTab, KnowledgeKind, Ref } from './types'

/*
 * Knowledge, what Splash keeps about the person (web/API.md, "The island's apps"): its
 * words, the way back through items opened by links, and the foot of a memory opened,
 * where it is corrected or erased. Drawn by components/KnowledgeApp.tsx.
 */

/** The label over a Knowledge item opened, by its kind. */
export const KIND_LABEL: Record<KnowledgeKind, string> = { memory: 'Memory', person: 'Person', file: 'File' }

/** The search box's name and placeholder. */
export const SEARCH_WORDS = 'Search people, memories and files'

/** How long the search box waits after the last change to its words before it searches, in ms. */
export const SEARCH_PAUSE_MS = 300

/** The list holds nothing: a search, All (every kind Splash keeps), and each tab of one kind. */
export const NOTHING_MATCHES = 'Nothing matches.'
export const NOTHING_KEPT = "Splash hasn't kept anything yet."
const NOTHING_ON_TAB: Record<string, string> = {
  memories: 'No memories yet.',
  people: 'No people yet.',
  files: 'No files yet.',
}

/** The line of an empty list: a search's, else its tab's (`tab`; All, or not known yet, says nothing is kept). */
export function emptyLine(searched: boolean, tab: string | null): string {
  if (searched) return NOTHING_MATCHES
  return (tab !== null && NOTHING_ON_TAB[tab]) || NOTHING_KEPT
}

/** The tab of files, where a file added is at the top as it is on All. */
const FILES_TAB = 'files'

/**
 * The list Knowledge shows once the person added a file from `list`: All (`first`, the
 * app's first tab), where the file's row is at the top, when the file is not on `list`
 * (a search, Memories, People); `null` to stay, on All or Files.
 */
export function listAfterAdding(list: ListName, first: string | undefined): ListName | null {
  if (first === undefined || 'shown' in list) return null
  if ('tab' in list && (list.tab === null || list.tab === first || list.tab === FILES_TAB)) return null
  return { tab: first }
}

/**
 * The tab clearing the search box goes back to: the one the person searched from
 * (`from`), else the app's first, All; `null` while no search is on the list (nothing
 * changes).
 */
export function tabAfterSearch(list: ListName, tabs: readonly AppTab[]): string | null {
  if (!('q' in list)) return null
  return (tabs.find((tab) => tab.id === list.from) ?? tabs[0])?.id ?? null
}

/** A memory's chat that was deleted, in place of the chat. */
export const DELETED_CHAT = 'From a chat that was deleted'

/** The confirm that takes the foot's place before a memory is erased. */
export const ERASE_QUESTION = 'Erase this memory?'
export const ERASE_LINE =
  'Splash will stop using it and will not learn it again from that chat. The chat itself stays.'

/** The ids the focus is handed to as Knowledge changes what it shows: a row by its position, a link by its item. */
export const KNOWLEDGE_BACK_ID = 'knowledge-back'
export const ITEM_HEADING_ID = 'item-heading'
export const knowledgeRowId = (pos: number) => `knowledge-row-${pos}`
export const knowledgeLinkId = (ref: Ref) => `knowledge-link-${ref.kind}-${ref.id}`

/** The most characters a memory's words may have (web/API.md). */
export const MOST_MEMORY_CHARS = 2000

/** The control that adds a file, on the search box's row. */
export const ADD_FILE = 'Add a file'

/** The kinds of file Knowledge takes, by the end of their name (web/API.md, as the backend's `FILE_KINDS`). */
export const FILE_KINDS: readonly string[] = ['.pdf', '.md', '.txt']

/** How often Knowledge's list is read again while a file in it is being read, in ms. */
export const READING_POLL_MS = 2000

/** Whether a file in `rows` is being read (its `progress` is not null): the list is read again until none is. */
export const stillReading = (rows: readonly object[]): boolean =>
  rows.some((row) => 'progress' in row && row.progress !== null && row.progress !== undefined)

/**
 * The line in the island that says why a file was not added, by the refusal's word
 * (web/API.md; `null` when the backend was not reached): a kind it does not read, too big,
 * empty, already there, the two refusals of any hand change, and anything else.
 */
export function refusedFile(word: string | null): string {
  switch (word) {
    case 'type':
      return "Splash can't read that kind of file."
    case 'too_big':
      return 'That file is too big.'
    case 'empty':
      return 'That file is empty.'
    case 'exists':
      return 'That file is already here.'
    case 'busy':
    case 'away':
      return REFUSED_LINE[word]
    default:
      return "Couldn't add that file."
  }
}

/** The files of `before` being read that are in `after` and no longer are: their reading has ended. */
export function readingEnded<R extends { ref: Ref; progress: unknown }>(before: readonly R[], after: readonly R[]): R[] {
  const reading = new Set(before.filter((row) => stillReading([row])).map((row) => `${row.ref.kind}:${row.ref.id}`))
  return after.filter((row) => row.ref.kind === 'file' && reading.has(`${row.ref.kind}:${row.ref.id}`) && !stillReading([row]))
}

/**
 * What is said, politely and once, of a file whose reading has ended, from its subtitle
 * opened (`Added <day> · <state>`, web/API.md): ready, or could not be read; `null` for
 * any other state (held for the person's review, replaced) or none.
 */
export function readingEndedLine(name: string, subtitle: string | null | undefined): string | null {
  const state = subtitle?.split(' · ').at(-1)
  if (state === 'Ready') return `${name} is ready.`
  if (state === 'Could not be read') return `${name} could not be read.`
  return null
}

/** The calendar day of `at` in `timeZone`, as "2026-12-09". */
function dayOf(at: Date, timeZone?: string): string {
  return new Intl.DateTimeFormat('en-CA', { year: 'numeric', month: '2-digit', day: '2-digit', timeZone }).format(at)
}

/**
 * A row's date in the short form the board writes: "Today", "Yesterday", or the day and
 * the month ("Dec 9"; with its year when it is not this year's), in the device's language
 * and time zone (the two are the device's when left out).
 */
export function shortDate(iso: string, now: Date, locale?: string, timeZone?: string): string {
  const at = new Date(iso)
  const day = dayOf(at, timeZone)
  if (day === dayOf(now, timeZone)) return 'Today'
  if (day === dayOf(new Date(now.getTime() - 86_400_000), timeZone)) return 'Yesterday'
  const thisYear = day.slice(0, 4) === dayOf(now, timeZone).slice(0, 4)
  return new Intl.DateTimeFormat(locale, {
    month: 'short',
    day: 'numeric',
    year: thisYear ? undefined : 'numeric',
    timeZone,
  }).format(at)
}

/** The day of a memory's chat, for "A chat on November 14". */
export function chatDay(iso: string, locale?: string, timeZone?: string): string {
  return new Intl.DateTimeFormat(locale, { month: 'long', day: 'numeric', timeZone }).format(new Date(iso))
}

/** How much of a file being read is done, from 0 to 1; `null` while its size is not known (`of` is 0). */
export function progressShare(progress: { done: number; of: number }): number | null {
  if (progress.of <= 0) return null
  return Math.min(1, Math.max(0, progress.done / progress.of))
}

/**
 * Calls `act` with the last value given, once `ms` have passed with no other: the search
 * box's words, searched after a pause in typing. `now` calls it at once with the value
 * waiting, if one is; `cancel` drops it.
 */
export function debounce<T>(act: (value: T) => void, ms: number) {
  let timer: ReturnType<typeof setTimeout> | null = null
  let waiting: { value: T } | null = null
  const cancel = () => {
    if (timer !== null) clearTimeout(timer)
    timer = null
    waiting = null
  }
  const now = () => {
    const due = waiting
    cancel()
    if (due) act(due.value)
  }
  return {
    call(value: T) {
      if (timer !== null) clearTimeout(timer)
      waiting = { value }
      timer = setTimeout(now, ms)
    },
    now,
    cancel,
  }
}

/**
 * The look after a link of the item open on `look` was followed to `ref`: that item opens,
 * and the one it was opened from joins the way back, named after it (`from`, its title).
 */
export function followed(look: Look, ref: Ref, from: string): Look {
  if (look.open === null) return { ...look, open: { ref, pos: null, trail: [] } }
  const { trail = [], ...here } = look.open
  return { ...look, open: { ref, pos: null, trail: [...trail, { ...here, title: from }] } }
}

/** The look one step back from the item open on `look`: the item it was opened from, or the list. */
export function stepBack(look: Look): Look {
  const trail = look.open?.trail ?? []
  const last = trail.at(-1)
  if (!last) return { ...look, open: null }
  return { ...look, open: { ref: last.ref, pos: last.pos, trail: trail.slice(0, -1) } }
}

/** The name of the way back from the item open on `look`: the item it was opened from; `null` at the list's. */
export function backName(look: Look): string | null {
  return look.open?.trail?.at(-1)?.title ?? null
}

/**
 * The look after the item open on `look` was erased: one step back, and the item is out of
 * the way back too (it may have been opened before, by another link).
 */
export function afterErase(look: Look): Look {
  const erased = look.open?.ref
  let back = stepBack(look)
  while (erased && back.open !== null && sameRef(back.open.ref, erased)) back = stepBack(back)
  if (!erased || back.open === null) return back
  const trail = (back.open.trail ?? []).filter((crumb) => !sameRef(crumb.ref, erased))
  return { ...back, open: { ...back.open, trail } }
}

/** How a correction or an erase was taken: made, or not, with the line that says why (`null`: none) and whether the foot closes. */
export type ChangeOutcome = { done: true } | { done: false; line: string | null; close: boolean }

/**
 * The foot of a memory opened: its actions (with the line of the last change refused, or
 * none), the text field of a correction, or the confirm before an erase. `saving` while
 * the change is sent.
 */
export type Foot =
  | { mode: 'actions'; line: string | null }
  | { mode: 'correcting'; draft: string; line: string | null; saving: boolean }
  | { mode: 'erasing'; line: string | null; saving: boolean }

export const FOOT_AT_START: Foot = { mode: 'actions', line: null }

export type FootEvent =
  /** "Correct": the field opens holding the memory's words. */
  | { type: 'correct'; text: string }
  | { type: 'edit'; draft: string }
  /** "Erase": the confirm takes the foot's place. */
  | { type: 'erase' }
  /** "Cancel", "Keep it", or Escape. */
  | { type: 'cancel' }
  /** "Save", or the confirm's "Erase". */
  | { type: 'send' }
  | { type: 'answer'; outcome: ChangeOutcome }

/** The foot after `event`. */
export function footAfter(foot: Foot, event: FootEvent): Foot {
  switch (event.type) {
    case 'correct':
      return foot.mode === 'actions' ? { mode: 'correcting', draft: event.text, line: null, saving: false } : foot
    case 'edit':
      return foot.mode === 'correcting' && !foot.saving ? { ...foot, draft: event.draft } : foot
    case 'erase':
      return foot.mode === 'actions' ? { mode: 'erasing', line: null, saving: false } : foot
    case 'cancel':
      return foot.mode !== 'actions' && foot.saving ? foot : FOOT_AT_START
    case 'send':
      return foot.mode !== 'actions' && !foot.saving ? { ...foot, line: null, saving: true } : foot
    case 'answer': {
      const { outcome } = event
      if (outcome.done || outcome.close) return { mode: 'actions', line: outcome.done ? null : outcome.line }
      return foot.mode === 'actions' ? foot : { ...foot, line: outcome.line, saving: false }
    }
  }
}

/**
 * Why a correction or an erase of a memory was not made, as the line under the field or
 * the confirm, by the refusal's word (web/API.md; `null` when the backend was not
 * reached): words the backend can not take (`text`: none, or too many, by what was
 * `sent`), the memory's own words again (the field closes, saying nothing), words another
 * memory says, the memory changed meanwhile (the foot closes: the memory is read again),
 * the three refusals of any hand change, and anything else.
 */
export function refusedChange(action: 'correct' | 'erase', word: string | null, sent: string): ChangeOutcome {
  const line = (said: string, close = false): ChangeOutcome => ({ done: false, line: said, close })
  switch (word) {
    case 'text':
      return line(sent.trim().length > MOST_MEMORY_CHARS ? 'That is too long.' : 'Write what Splash should remember.')
    case 'unchanged':
      return { done: false, line: null, close: true }
    case 'exists':
      return line('Splash already remembers that.')
    case 'changed':
      return line('This memory just changed. Look at it again.', true)
    case 'waiting':
    case 'busy':
    case 'away':
      return line(REFUSED_LINE[word])
    default:
      return line(action === 'correct' ? "Couldn't save that just now." : "Couldn't erase that just now.")
  }
}
