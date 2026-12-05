import type { Api } from './api'
import type { View, ViewAction } from './types'

/**
 * The chat's Mail view as the page knows it newest: of the chat as read (or as a click's
 * answer wrote it) and the view its live turn last sent, the higher version. On a tie the
 * live turn's is taken: it arrived after the read the live turn started from.
 */
export function newestView(read: View | null | undefined, live: View | undefined): View | null {
  if (!live) return read ?? null
  if (!read) return live
  return live.version >= read.version ? live : read
}

/** The rows wait while a question is about one of them, or while a turn runs in the chat. */
export function rowsLocked(view: View, running: boolean): boolean {
  return view.asking !== null || running
}

/**
 * What the page does after a click: draw the view it answered with, read the chat again
 * (the click named an older view), nothing (a turn runs or a question waits), or say the
 * email could not be opened.
 */
export type ClickOutcome =
  | { kind: 'view'; view: View }
  | { kind: 'reread' }
  | { kind: 'none' }
  | { kind: 'error' }

/**
 * Sends a click made on `view` to the backend. A row is not opened while the rows wait
 * (`rowsLocked`): nothing is sent.
 */
export async function clickView(
  api: Pick<Api, 'view'>,
  threadId: string,
  view: View,
  click: ViewAction,
  running: boolean,
): Promise<ClickOutcome> {
  if (click.action === 'open' && rowsLocked(view, running)) return { kind: 'none' }
  const result = await api.view(threadId, click, view.version)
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

/** `title · N emails · as of <time>`, the time in the device's own clock. */
export function listLine(view: View): string {
  const count = view.rows.length === 1 ? '1 email' : `${view.rows.length} emails`
  const time = new Date(view.as_of).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  return `${view.title} · ${count} · as of ${time}`
}

/*
 * Which chats' Mail panels the user closed. Remembered for as long as the page is open;
 * the top bar's Mail button shows a closed one again.
 */

const hidden = new Set<string>()
const listeners = new Set<() => void>()

export function mailHidden(threadId: string): boolean {
  return hidden.has(threadId)
}

export function setMailHidden(threadId: string, hide: boolean): void {
  if (hide === hidden.has(threadId)) return
  if (hide) hidden.add(threadId)
  else hidden.delete(threadId)
  for (const listener of listeners) listener()
}

export function subscribeMail(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** The ids the focus is handed to when the panel closes, opens, or changes what it shows. */
export const MAIL_BUTTON_ID = 'show-mail'
export const MAIL_CLOSE_ID = 'close-mail'
export const MAIL_BACK_ID = 'mail-back'
export const mailRowId = (n: number) => `mail-row-${n}`
