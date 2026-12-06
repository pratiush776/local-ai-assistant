import type { Api } from './api'
import type { View, ViewAction, ViewResult } from './types'

/**
 * The chat's Mail view as the page knows it newest: of the chat as read (or as a click's
 * answer wrote it) and the view its live turn last sent, the higher version. On a tie the
 * live turn's is taken: it arrived after the read the live turn started from. A live turn
 * that closed Mail (`null`) did so after that read too: there is no view.
 */
export function newestView(
  read: View | null | undefined,
  live: View | null | undefined,
): View | null {
  if (live === undefined) return read ?? null
  if (live === null || !read) return live
  return live.version >= read.version ? live : read
}

/**
 * The rows and the tabs wait while a question is about one of the rows, or while a turn
 * runs in the chat.
 */
export function rowsLocked(view: View, running: boolean): boolean {
  return view.asking !== null || running
}

/**
 * What the page does after a click: draw the view it answered with (`null`: Mail is
 * closed and the island goes), read the chat again (the click named an older view),
 * nothing (a turn runs or a question waits), or say the click could not be done.
 */
export type ClickOutcome =
  | { kind: 'view'; view: View | null }
  | { kind: 'reread' }
  | { kind: 'none' }
  | { kind: 'error' }

/** A click made on a view: everything but `start`. */
export type ViewClick = Exclude<ViewAction, { action: 'start' }>

/**
 * Sends a click made on `view` to the backend. A row is not opened and a tab is not
 * switched while the rows wait (`rowsLocked`): nothing is sent.
 */
export async function clickView(
  api: Pick<Api, 'view'>,
  threadId: string,
  view: View,
  click: ViewClick,
  running: boolean,
): Promise<ClickOutcome> {
  if ((click.action === 'open' || click.action === 'tab') && rowsLocked(view, running)) {
    return { kind: 'none' }
  }
  return outcomeOf(await api.view(threadId, click, view.version))
}

/** Opens Mail in a chat that has no view yet: `start`, sent with no version. */
export async function startMail(api: Pick<Api, 'view'>, threadId: string): Promise<ClickOutcome> {
  return outcomeOf(await api.view(threadId, { action: 'start' }, null))
}

/**
 * Closes Mail in a chat the person has left, when the page shows a view there (`view`);
 * `null` when it shows none and nothing was sent. Best effort: a refusal leaves the chat's
 * view as it is.
 */
export async function closeLeftMail(
  api: Pick<Api, 'view'>,
  threadId: string,
  view: View | null,
): Promise<ClickOutcome | null> {
  return view === null ? null : clickView(api, threadId, view, { action: 'close' }, false)
}

function outcomeOf(result: ViewResult): ClickOutcome {
  switch (result.kind) {
    case 'view':
      return { kind: 'view', view: result.view }
    case 'stale':
      return { kind: 'reread' }
    case 'busy':
      return { kind: 'none' }
    case 'failed':
      return { kind: 'error' }
  }
}

/** The one line that says a click failed: an email that did not open, or Mail itself. */
export function failureLine(action: ViewAction['action']): string {
  return action === 'open' ? "Couldn't open that email." : 'Could not reach Mail.'
}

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

/** The ids the focus is handed to when the island changes what it shows. */
export const MAIL_CLOSE_ID = 'close-mail'
export const MAIL_BACK_ID = 'mail-back'
export const mailRowId = (n: number) => `mail-row-${n}`
