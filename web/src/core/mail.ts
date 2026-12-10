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

/** The ids the focus is handed to when Mail changes what it shows; a row by its position. */
export const MAIL_BACK_ID = 'mail-back'
export const mailRowId = (pos: number) => `mail-row-${pos}`
