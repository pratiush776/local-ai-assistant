import type { Look } from './looks'
import type { Source } from './types'

/**
 * A marker the model wrote after a sentence it took from a source: its source tag `[S2]`,
 * or several in one pair of brackets, `[S2, S7]` (read loosely: `[S2, 7]` too), and the
 * spaces before it, which go with it. One followed by `(` is a link's text (`[S2](url)`).
 * A bare number in brackets (`[2]`) is no marker: it is the answer's own text.
 */
const MARKER = /\s*\[S(\d+(?:\s*,\s*S?\d+)*)\](?!\()/g

/** A marker still being written at the end of the text: `[S`, `[S1`, `[S12, S`. */
const MARKER_BEGUN = /\s*\[S(?:\d[\dS,\s]*)?$/

/** The model's numbers of a marker's inside ("2, S7"). */
const numbersOf = (inside: string): number[] =>
  inside.split(',').map((each) => Number(each.trim().replace(/^S/, '')))

/** The punctuation that ends a sentence or a clause. */
const CLOSING = /^[.,;:!?…]+/

/**
 * `text` cut at its markers: the words between them, and each marker as the model's numbers
 * it holds, in order. The model writes a marker before the sentence's punctuation
 * ("trailhead [S7]."), and the number is drawn after it ("trailhead.¹"): punctuation right
 * after a marker, or after a run of them, moves in front of the run. Words are never empty.
 */
export function splitMarkers(text: string): (string | number[])[] {
  const pieces: (string | number[])[] = []
  let from = 0
  for (const match of text.matchAll(MARKER)) {
    if (match.index > from) pieces.push(text.slice(from, match.index))
    pieces.push(numbersOf(match[1]))
    from = match.index + match[0].length
  }
  if (from < text.length) pieces.push(text.slice(from))
  return punctuationFirst(pieces)
}

/** `pieces` with the punctuation that opens the words after a run of markers moved in front of the run. */
function punctuationFirst(pieces: (string | number[])[]): (string | number[])[] {
  const out: (string | number[])[] = []
  for (const piece of pieces) {
    const closing = typeof piece === 'string' && out.length > 0 && typeof out.at(-1) !== 'string' ? CLOSING.exec(piece) : null
    if (closing === null) {
      out.push(piece)
      continue
    }
    let start = out.length
    while (start > 0 && typeof out[start - 1] !== 'string') start -= 1
    const before = out[start - 1]
    if (typeof before === 'string') out[start - 1] = before + closing[0]
    else out.splice(start, 0, closing[0])
    const rest = (piece as string).slice(closing[0].length)
    if (rest !== '') out.push(rest)
  }
  return out
}

/** `text` without a marker begun at its end: the answer is still being written. */
export const withoutBegunMarker = (text: string): string => text.replace(MARKER_BEGUN, '')

/** A fence that opens or closes a code block. */
const FENCE = /^ {0,3}(`{3,}|~{3,})/

/** A code span: a run of backticks, its code, and the same run again. */
const CODE_SPAN = /(`+)[\s\S]*?\1/g

/**
 * The answer's Markdown without its markers, for Copy: code blocks and code spans keep
 * theirs, and a link's text (`[2](url)`) is no marker.
 */
export function withoutMarkers(text: string): string {
  let fence: string | null = null
  return text
    .split('\n')
    .map((line) => {
      const opens = FENCE.exec(line)
      if (fence !== null) {
        if (opens && opens[1][0] === fence[0] && opens[1].length >= fence.length) fence = null
        return line
      }
      if (opens) {
        fence = opens[1]
        return line
      }
      let out = ''
      let from = 0
      for (const span of line.matchAll(CODE_SPAN)) {
        out += line.slice(from, span.index).replace(MARKER, '') + span[0]
        from = span.index + span[0].length
      }
      return out + line.slice(from).replace(MARKER, '')
    })
    .join('\n')
}

/** The sources the answer cites, in the order it first cites them: the first ones of its list. */
export const citedOf = (sources: readonly Source[]): Source[] => sources.filter((source) => source.cited)

/**
 * The number the page shows for each of the model's numbers the answer cites: the source's
 * place among the cited ones, from 1. A source read and not cited has none.
 */
export const displayNumbers = (sources: readonly Source[]): Map<number, number> =>
  new Map(citedOf(sources).map((source, index) => [source.n, index + 1]))

/**
 * The most tags shown under an answer while the rest are folded: from the `wide` switch up,
 * and under it. Past them the rest fold behind a last tag, "+N".
 */
export const TAGS_WIDE = 3
export const TAGS_NARROW = 2

/** How many of an answer's tags fold behind "+N" where `most` of them show: those after the first `most`. */
export const tagsFolded = (sources: readonly Source[], most: number): number => Math.max(0, sources.length - most)

/**
 * The tags drawn under an answer: all of them when the folded ones are `open`, else the
 * first `TAGS_WIDE` (the page hides those past `TAGS_NARROW` under the `wide` switch). The
 * cited ones come first, so they are the last to fold.
 */
export const tagsShown = (sources: readonly Source[], open: boolean): readonly Source[] =>
  open ? sources : sources.slice(0, TAGS_WIDE)

/** How the "+N" tag is read out: "3 more sources", "1 more source". */
export const moreLabel = (folded: number): string => `${folded} more ${folded === 1 ? 'source' : 'sources'}`

/** The label in front of the tags: "Sources" when the answer cites any of them, else "Read". */
export const tagsLabel = (sources: readonly Source[]): string => (sources.some((source) => source.cited) ? 'Sources' : 'Read')

/**
 * How a source is read out, on its marker, its tag and its panel: a cited one by its page
 * number (`number`) and its name, "Source 1: Mark's email"; one read and not cited by its
 * name, "Read: trails.example.org".
 */
export const sourceLabel = (source: Source, number: number | undefined): string =>
  number === undefined ? `Read: ${source.name}` : `Source ${number}: ${source.name}`

/** Whether a source has a passage to show: not on a turn recorded without one (`text` empty or missing). */
export const hasPassage = (source: Source): boolean => typeof source.text === 'string' && source.text.trim() !== ''

/**
 * The Open control of a source's panel: its words and where it goes, an item in the chat's
 * island or a web page in a new tab (its host shown beside it); `null` for none.
 */
export type SourceOpen =
  | { label: 'Open in Mail' | 'Open in Knowledge'; look: Look }
  | { label: 'Open page'; url: string; host: string }
  | null

/** The kinds of item Knowledge holds. */
const KNOWLEDGE: ReadonlySet<string> = new Set(['memory', 'person', 'file'])

/**
 * Where `source` opens from its panel: an email in Mail, at that conversation; a memory, a
 * person or a file in Knowledge, at that item; a web page at its address, when it is one of
 * the web (`http`, `https`). Anything else (a past chat, an item gone) has no Open.
 */
export function sourceOpen(source: Source): SourceOpen {
  const { ref, url } = source
  if (ref?.kind === 'mail') {
    return { label: 'Open in Mail', look: { app: 'mail', list: { tab: null }, open: { ref, pos: null } } }
  }
  if (ref && KNOWLEDGE.has(ref.kind)) {
    return { label: 'Open in Knowledge', look: { app: 'knowledge', list: { tab: null }, open: { ref, pos: null } } }
  }
  if (url === null || !/^https?:\/\//i.test(url)) return null
  try {
    return { label: 'Open page', url, host: new URL(url).hostname }
  } catch {
    return null // an address no browser opens
  }
}
