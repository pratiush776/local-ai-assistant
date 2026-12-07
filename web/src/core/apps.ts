import type { Api } from './api'
import type { AppId, View, ViewAction, ViewResult } from './types'

/** The apps that open in a chat's island, in the Apps menu's order, with their names. */
export const APPS: readonly { id: AppId; name: string }[] = [
  { id: 'mail', name: 'Mail' },
  { id: 'reminders', name: 'Reminders' },
  { id: 'calendar', name: 'Calendar' },
  { id: 'clock', name: 'Clock' },
]

/** The name of the app `app`: its own, or, for an app the page does not know, its id capitalised. */
export function appName(app: string): string {
  return APPS.find((known) => known.id === app)?.name ?? app.charAt(0).toUpperCase() + app.slice(1)
}

/**
 * The chat's view as the page knows it newest: of the chat as read (or as a click's
 * answer wrote it) and the view its live turn last sent, the higher version. On a tie the
 * live turn's is taken: it arrived after the read the live turn started from. A live turn
 * that closed the app (`null`) did so after that read too: there is no view.
 */
export function newestView(
  read: View | null | undefined,
  live: View | null | undefined,
): View | null {
  if (live === undefined) return read ?? null
  if (live === null || !read) return live
  return live.version >= read.version ? live : read
}

/** The row a waiting question is about, or `null`: a view with no questions (the Clock) has none. */
export function askingRow(view: View): number | null {
  return 'asking' in view ? (view.asking ?? null) : null
}

/**
 * The rows and the tabs wait while a question is about one of the rows, or while a turn
 * runs in the chat.
 */
export function rowsLocked(view: View, running: boolean): boolean {
  return askingRow(view) !== null || running
}

/**
 * What the page does after a click: draw the view it answered with (`null`: the app is
 * closed and the island goes), read the chat again (the click named an older view),
 * nothing (a turn runs or a question waits), or say the click could not be done.
 */
export type ClickOutcome =
  | { kind: 'view'; view: View | null }
  | { kind: 'reread' }
  | { kind: 'none' }
  | { kind: 'error' }

/** A click made on a view: everything but `start`, and `window`, which is no click. */
export type ViewClick = Exclude<ViewAction, { action: 'start' } | { action: 'window' }>

/** A click on one row: Mail opens it, Reminders ticks it done or not done. */
export type RowAction = Extract<ViewClick, { row: number }>['action']

/**
 * Sends a click made on `view` to the backend. While the rows wait (`rowsLocked`) a row is
 * not opened or ticked, a tab is not switched and no more rows are asked for: nothing is
 * sent.
 */
export async function clickView(
  api: Pick<Api, 'view'>,
  threadId: string,
  view: View,
  click: ViewClick,
  running: boolean,
): Promise<ClickOutcome> {
  if (('row' in click || click.action === 'tab' || click.action === 'more') && rowsLocked(view, running)) {
    return { kind: 'none' }
  }
  return outcomeOf(await api.view(threadId, click, view.version))
}

/**
 * Opens the app `app` in a chat that has no view of it (none, or another app's, which it
 * replaces): `start`, sent with no version.
 */
export async function startApp(
  api: Pick<Api, 'view'>,
  threadId: string,
  app: AppId,
): Promise<ClickOutcome> {
  return outcomeOf(await api.view(threadId, { action: 'start', app }, null))
}

/**
 * Closes the app of a chat the person has left, when the page shows a view there
 * (`view`); `null` when it shows none and nothing was sent. Best effort: a refusal leaves
 * the chat's view as it is.
 */
export async function closeLeftApp(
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

/**
 * The one line that says a click failed: an email that did not open, or the app (`name`)
 * itself (a batch of rows that did not load included).
 */
export function failureLine(action: ViewAction['action'], name: string): string {
  return action === 'open' ? "Couldn't open that email." : `Could not reach ${name}.`
}

/** The one line that says a tick was refused because Splash is working on something. */
export const BUSY_LINE = 'Splash is busy. Try again in a moment.'

/** The id of the island's close button, which the focus is handed to when nothing else fits. */
export const APP_CLOSE_ID = 'close-app'

/** The id of the app's name at the head of the island, which switches app. */
export const APP_SWITCHER_ID = 'switch-app'
