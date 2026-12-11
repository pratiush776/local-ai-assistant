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

/** The ids the focus is handed to when Mail changes what it shows; a row by its position. */
export const MAIL_BACK_ID = 'mail-back'
export const mailRowId = (pos: number) => `mail-row-${pos}`
