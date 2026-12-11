/**
 * The sender as a row shows it: the name of `Name <address>`, or the address when the
 * sender has no name.
 */
export function senderName(sender: string): string {
  const parts = /^(.*)<([^<>]*)>\s*$/.exec(sender)
  if (!parts) return sender.trim()
  const name = parts[1].trim().replace(/^"(.*)"$/, '$1').trim()
  return name || parts[2].trim() || sender.trim()
}

/** The first line of a message with words on it, as a folded message shows it. */
export function firstLine(text: string): string {
  return (
    text
      .split('\n')
      .map((line) => line.trim())
      .find((line) => line !== '') ?? ''
  )
}

/**
 * A message's place in its conversation, counted from its oldest message (0), of the
 * `count` messages listed newest first: a newer message arriving on top leaves it the same.
 */
export const placeOf = (count: number, index: number) => count - 1 - index

/**
 * The places of the messages that fold, decided once as a conversation opens: the older
 * read ones. The newest and every unread one are open, and so is any message that arrives
 * later.
 */
export function foldingAtOpen(messages: readonly { unread: boolean }[]): ReadonlySet<number> {
  const places = new Set<number>()
  messages.forEach((message, index) => {
    if (index > 0 && !message.unread) places.add(placeOf(messages.length, index))
  })
  return places
}

/**
 * How the message at `place` is drawn: `open` (it never folds), or one that folds, `folded`
 * now or opened. `folding` is decided as the conversation opened (foldingAtOpen); `folded`
 * is what is folded now.
 */
export function foldOf(
  folding: ReadonlySet<number>,
  folded: ReadonlySet<number>,
  place: number,
): 'open' | 'folded' | 'opened' {
  if (!folding.has(place)) return 'open'
  return folded.has(place) ? 'folded' : 'opened'
}

/** `folded` with the message at `place` opened if it was folded, folded if it was opened. */
export function toggleFold(folded: ReadonlySet<number>, place: number): ReadonlySet<number> {
  const next = new Set(folded)
  if (!next.delete(place)) next.add(place)
  return next
}

/** The ids the focus is handed to when Mail changes what it shows; a row by its position. */
export const MAIL_BACK_ID = 'mail-back'
export const mailRowId = (pos: number) => `mail-row-${pos}`
