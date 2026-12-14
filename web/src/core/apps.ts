import type { ActResult } from './api'
import type { AppId } from './types'

/** The apps that open in the island, in the Apps menu's order, with their names. */
export const APPS: readonly { id: AppId; name: string }[] = [
  { id: 'mail', name: 'Mail' },
  { id: 'reminders', name: 'Reminders' },
  { id: 'calendar', name: 'Calendar' },
  { id: 'clock', name: 'Clock' },
  { id: 'knowledge', name: 'Knowledge' },
]

/**
 * Whether the island is as high as the app `app`'s own content, with no floor: the Clock,
 * which is no list, so a floor would only leave an empty area under its time.
 */
export const fitsContent = (app: string): boolean => app === 'clock'

/** The name of the app `app`: its own, or, for an app the page does not know, its id capitalised. */
export function appName(app: string): string {
  return APPS.find((known) => known.id === app)?.name ?? app.charAt(0).toUpperCase() + app.slice(1)
}

/**
 * The one line that says something failed in the app `app`: an item that did not open (in
 * Mail, an email or a draft, by its ref's `kind`), or the app itself (a list, or a batch of
 * it, that did not load; a tick not made).
 */
export function failureLine(read: 'open' | 'list', app: string, kind?: string): string {
  if (read === 'list') return `Could not reach ${appName(app)}.`
  if (app !== 'mail') return "Couldn't open that."
  return kind === 'draft' ? "Couldn't open that draft." : "Couldn't open that email."
}

/** The one line that says a tick was refused, by why. */
export const REFUSED_LINE: Record<Extract<ActResult, { kind: 'refused' }>['reason'], string> = {
  waiting: 'Splash is asking about this one. Answer its question first.',
  busy: 'Splash is busy. Try again in a moment.',
  away: "Splash is away making a video. Try again once it's done.",
}

/** The id of the island's close button, which the focus is handed to when nothing else fits. */
export const APP_CLOSE_ID = 'close-app'

/** The id of the app's name at the head of the island, which switches app. */
export const APP_SWITCHER_ID = 'switch-app'
