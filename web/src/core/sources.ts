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

/**
 * `text` cut at its markers: the words between them, and each marker as the model's numbers
 * it holds, in order. Words are never empty.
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
  return pieces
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

/** The most tags shown under an answer before the rest fold behind "+N more". */
export const TAGS_SHOWN = 4

/** How many of an answer's tags fold behind "+N more": those after the first `TAGS_SHOWN`. */
export const tagsFolded = (sources: readonly Source[]): number => Math.max(0, sources.length - TAGS_SHOWN)

/**
 * The tags drawn under an answer: all of them when the folded ones are `open`, else the
 * first `TAGS_SHOWN`. The cited ones come first, so they are the last to fold.
 */
export const tagsShown = (sources: readonly Source[], open: boolean): readonly Source[] =>
  open ? sources : sources.slice(0, TAGS_SHOWN)

/** The label in front of the tags: "Sources" when the answer cites any of them, else "Read". */
export const tagsLabel = (sources: readonly Source[]): string => (sources.some((source) => source.cited) ? 'Sources' : 'Read')

/** Where a press on a source goes: an item in the chat's island, a web page in a new tab, or nowhere. */
export type SourceTarget = { look: Look } | { url: string } | null

/** The kinds of item Knowledge holds. */
const KNOWLEDGE: ReadonlySet<string> = new Set(['memory', 'person', 'file'])

/**
 * Where `source` opens: an email in Mail, at that conversation; a memory, a person or a
 * file in Knowledge, at that item; a web page at its address, when it is one of the web
 * (`http`, `https`). Anything else (a past chat, an item gone) is only named.
 */
export function sourceTarget(source: Source): SourceTarget {
  const { ref, url } = source
  if (ref?.kind === 'mail') return { look: { app: 'mail', list: { tab: null }, open: { ref, pos: null } } }
  if (ref && KNOWLEDGE.has(ref.kind)) return { look: { app: 'knowledge', list: { tab: null }, open: { ref, pos: null } } }
  if (url !== null && /^https?:\/\//i.test(url)) return { url }
  return null
}
