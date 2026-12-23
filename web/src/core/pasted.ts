/** A piece of a text that was pasted, `[from, to)` in the text's own units. */
export interface Stretch {
  readonly from: number
  readonly to: number
}

/** Whether `at` falls between the two halves of one character (an emoji). */
const halves = (text: string, at: number) =>
  /[\uD800-\uDBFF]/.test(text.charAt(at - 1)) && /[\uDC00-\uDFFF]/.test(text.charAt(at))

/**
 * The pasted stretches of a text after one edit: `before` with its `stretches` became
 * `after`, and `pasted` says whether the edit was a paste. What the edit put in is what is
 * left between the two texts' common beginning and common end.
 */
export function stretchesAfter(
  before: string,
  stretches: readonly Stretch[],
  after: string,
  pasted: boolean,
): Stretch[] {
  const shorter = Math.min(before.length, after.length)
  let start = 0
  while (start < shorter && before[start] === after[start]) start++
  if (halves(before, start) || halves(after, start)) start--
  let kept = 0
  while (kept < shorter - start && before.at(-1 - kept) === after.at(-1 - kept)) kept++
  if (halves(before, before.length - kept) || halves(after, after.length - kept)) kept--

  const end = before.length - kept
  const moved = after.length - before.length
  const pieces = stretches.flatMap(({ from, to }) => [
    { from, to: Math.min(to, start) },
    { from: Math.max(from, end) + moved, to: to + moved },
  ])
  if (pasted) pieces.push({ from: start, to: after.length - kept })

  const joined: Stretch[] = []
  for (const piece of pieces.filter(({ from, to }) => from < to).sort((a, b) => a.from - b.from)) {
    const last = joined.at(-1)
    if (last?.to === piece.from) joined[joined.length - 1] = { from: last.from, to: piece.to }
    else joined.push(piece)
  }
  return joined
}

/** The pasted pieces as they stand in the text, without white space around them. */
export const pastedPieces = (text: string, stretches: readonly Stretch[]): string[] =>
  stretches.map(({ from, to }) => text.slice(from, to).trim()).filter(Boolean)

const PASTES = ['insertFromPaste', 'insertFromDrop', 'insertFromPasteAsQuotation']

/** Whether an input event put in something pasted or dropped. */
export const isPaste = (event: Event): boolean => PASTES.includes((event as InputEvent).inputType)
