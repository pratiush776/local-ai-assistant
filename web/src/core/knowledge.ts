import { APP_CLOSE_ID, APP_SWITCHER_ID, appName, REFUSED_LINE } from './apps'
import type { ChangeOutcome } from './hand'
import { sameRef, type ListName, type Look } from './looks'
import type { AppTab, FileText, KnowledgeKind, Ref } from './types'

/*
 * Knowledge, what Splash keeps about the person (web/API.md, "The island's apps"): its
 * words, the way back through items opened by links, and the lines of the foot of a
 * memory opened, where it is corrected or erased (the foot's steps: core/hand.ts). Drawn
 * by components/KnowledgeApp.tsx.
 */

/** The label over a Knowledge item opened, by its kind. */
export const KIND_LABEL: Record<KnowledgeKind, string> = { memory: 'Memory', person: 'Person', file: 'File', space: 'Space' }

/** The search box's name and placeholder. */
export const SEARCH_WORDS = 'Search people, memories and files'

/** How long the search box waits after the last change to its words before it searches, in ms. */
export const SEARCH_PAUSE_MS = 300

/** The list holds nothing: a search, All (every kind Splash keeps), and each tab of one kind. */
export const NOTHING_MATCHES = 'Nothing matches.'
export const NOTHING_KEPT = "Splash hasn't kept anything yet."
const NOTHING_ON_TAB: Record<string, string> = {
  spaces: 'No spaces yet.',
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
 * opened (`Added <day>`, then ` · <state>` when it is not ready, web/API.md): ready, or
 * could not be read; `null` for any other state (held for the person's review, replaced)
 * or no subtitle.
 */
export function readingEndedLine(name: string, subtitle: string | null | undefined): string | null {
  if (subtitle === null || subtitle === undefined) return null
  const parts = subtitle.split(' · ')
  const state = parts.length > 1 ? parts.at(-1) : 'Ready'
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

/**
 * The day something was told, in words: "Today", "Yesterday", the weekday for two to six
 * days ago, else "December 12", with its year when it is not this year's; in the device's
 * language and time zone, as `shortDate`.
 */
export function dayTold(iso: string, now: Date, locale?: string, timeZone?: string): string {
  const at = new Date(iso)
  const [day, today] = [dayOf(at, timeZone), dayOf(now, timeZone)]
  const ago = (Date.parse(today) - Date.parse(day)) / 86_400_000
  if (ago === 0) return 'Today'
  if (ago === 1) return 'Yesterday'
  if (ago > 1 && ago < 7) return new Intl.DateTimeFormat(locale, { weekday: 'long', timeZone }).format(at)
  return new Intl.DateTimeFormat(locale, {
    month: 'long',
    day: 'numeric',
    year: day.slice(0, 4) === today.slice(0, 4) ? undefined : 'numeric',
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

/*
 * An item opened (web/DESIGN.md, "Knowledge's pages"): the trail, its header, its cards and
 * its foot, and the screens of a choice that take its place.
 */

/** The trail's name, for a screen reader. */
export const TRAIL_LABEL = 'Where you are'

/** A step of the trail that goes back: its words, and where it goes. */
export interface TrailStep {
  label: string
  onGo: () => void
}

/** A step of the trail before the item open: its words, the look it goes back to, and where the focus goes there. */
export interface TrailStop {
  label: string
  to: Look
  focus: string
}

/**
 * The trail's steps before the Knowledge item open on `look`: Knowledge (back to its first
 * tab, All); the list the first item was opened from, none when that is All (its tab's
 * label from `tabs`, the search's words, or `shown`, the name of the list the assistant
 * showed); and each item come through by a link, by its title. Back on the list, the focus
 * is on the row that was opened (else the close button; on a list it was not opened from,
 * the app's name); back on an item, on the link that was followed from it.
 */
export function trailBefore(look: Look, tabs: readonly AppTab[], shown: string | null): TrailStop[] {
  const here = look.open
  if (look.app !== 'knowledge' || here === null) return []
  const crumbs = here.trail ?? []
  const first = crumbs[0] ?? here
  const row = first.pos !== null ? knowledgeRowId(first.pos) : APP_CLOSE_ID
  const all = tabs[0]?.id ?? null
  const { list } = look
  const onAll = 'tab' in list && (list.tab === null || list.tab === all)
  const stops: TrailStop[] = [
    { label: appName(look.app), to: { ...look, list: { tab: all }, open: null }, focus: onAll ? row : APP_SWITCHER_ID },
  ]
  const named =
    'q' in list ? list.q : 'shown' in list ? shown : onAll ? null : (tabs.find((tab) => tab.id === list.tab)?.label ?? null)
  if (named !== null) stops.push({ label: named, to: { ...look, open: null }, focus: row })
  crumbs.forEach((crumb, at) =>
    stops.push({
      label: crumb.title,
      to: { ...look, open: { ref: crumb.ref, pos: crumb.pos, trail: crumbs.slice(0, at) } },
      focus: knowledgeLinkId((crumbs[at + 1] ?? here).ref),
    }),
  )
  return stops
}

/** The screens of a choice, by the step that names them at the end of the trail. */
export const SCREEN_NAME = {
  add: 'Add knowledge',
  spaces: 'Spaces',
  make: 'New space',
  edit: 'Edit',
  text: 'Text',
} as const
export type ScreenKind = keyof typeof SCREEN_NAME

/** The name of a screen of a choice, which takes the focus as it opens. */
export const SCREEN_HEADING_ID = 'screen-heading'

/** The control each screen is opened from, which takes the focus back as the screen closes. */
export const OPENER_ID: Record<ScreenKind, string> = {
  add: 'knowledge-add',
  spaces: 'knowledge-spaces',
  make: 'knowledge-new-space',
  edit: 'space-edit',
  text: 'knowledge-read-all',
}

/** The Undo in the place of a thing taken out of the space open. */
export const UNDO_ID = 'knowledge-undo'

/** The most rows a card shows before "Show all n". */
export const CARD_ROWS = 5

/** How much of a file's text its page shows, in characters (web/API.md, `limit`). */
export const FILE_START_CHARS = 600

/** The card of a file's text. */
export const IN_THE_FILE = 'In the file'

/**
 * The line of the card of a file's text in place of the text, by the refusal's word
 * (web/API.md; `null` when the backend was not reached): the file's state, or anything else.
 */
export function noTextLine(word: string | null): string {
  if (word === 'being_read') return 'Being read'
  if (word === 'not_read') return 'Could not be read'
  return "Couldn't read the text just now."
}

/** The card's line for a file read with no words in it (an image alone). */
export const NO_TEXT = 'No text in this file.'

/** The line at the end of a file's text cut at its most (web/API.md). */
export const CUT_LINE = 'Cut here. The original has the rest.'

/**
 * The state of the file `subtitle` belongs to, as its page gives it ("Added …, · <state>"
 * when it is not ready): a file's text is asked for again only when this changes.
 */
export function fileState(subtitle: string | null): string {
  const parts = (subtitle ?? '').split(' · ')
  return parts.length > 1 ? (parts.at(-1) ?? 'Ready') : 'Ready'
}

/**
 * How a file's text is asked for and kept on the page: its first `limit` characters
 * (`null`: whole), by the file and its state, never read again while the file is as it
 * was (no refetch on focus or on drawing again), and a refusal not tried again.
 */
export function fileTextQuery(
  fileText: (id: string, limit?: number) => Promise<FileText>,
  file: { ref: Ref; subtitle: string | null },
  limit: number | null,
) {
  return {
    queryKey: ['file-text', file.ref.id, fileState(file.subtitle), limit] as const,
    queryFn: () => fileText(file.ref.id, limit ?? undefined),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnMount: false,
    retry: false,
  }
}

/** A file's text as its paragraphs: the runs of words between blank lines. */
export function paragraphs(text: string): string[] {
  return text
    .split(/\n\s*\n/)
    .map((each) => each.trim())
    .filter((each) => each !== '')
}

/**
 * A space's line on a page and on the screen of a thing's spaces: its row's line (web/API.md:
 * `Archived`, how many things it holds, what it is for) up to how many things it holds.
 */
export function spaceLine(line: string): string {
  const parts = line.split(' · ')
  const at = parts.findIndex((part) => /^(Nothing filed|1 thing|\d+ things)$/.test(part))
  return at === -1 ? line : parts.slice(0, at + 1).join(' · ')
}
