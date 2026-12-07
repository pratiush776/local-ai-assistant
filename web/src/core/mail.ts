import type { MailView } from './types'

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

/**
 * The list was shown from a page of Gmail's the backend kept (Gmail gave it before the
 * list was made), so the backend may be asking Gmail for it again behind the person.
 */
export function fromKeptPage(view: MailView): boolean {
  return view.fetched_at !== null && Date.parse(view.fetched_at) < Date.parse(view.as_of)
}

/** How long after a list from a kept page is shown the chat is read again, in ms. */
export const KEPT_REREAD_MS = 1500

/** The ids the focus is handed to when Mail changes what it shows. */
export const MAIL_BACK_ID = 'mail-back'
export const mailRowId = (n: number) => `mail-row-${n}`
