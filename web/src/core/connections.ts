import { ApiError } from './api'
import { REFUSED_LINE } from './apps'
import type { Connection, OAuthClient } from './types'

/** How long a wait is, in words: "5 minutes", "1 minute", "30 seconds". */
function waitWords(seconds: number): string {
  if (seconds < 60) return `${seconds} seconds`
  const minutes = Math.round(seconds / 60)
  return minutes === 1 ? '1 minute' : `${minutes} minutes`
}

/**
 * What a connection's row says under its service: where it stands, and while connected
 * with less than this copy asks for, what it can't do yet ("Connected · can't send email
 * yet"); while it signs in, how long the browser is waited for.
 */
export function connectionLine(connection: Connection): string {
  switch (connection.state) {
    case 'problem':
      return connection.detail ?? ''
    case 'connected':
      return connection.lacks ? `Connected · can't ${connection.lacks} yet` : 'Connected'
    case 'signed_out':
      return 'Signed out'
    case 'needs_setup':
      return 'Not set up'
    case 'signing_in':
      return connection.wait_seconds
        ? `Waiting for the browser… up to ${waitWords(connection.wait_seconds)}.`
        : 'Waiting for the browser…'
  }
}

/** Where the person finds a connection's OAuth client, said under the form that asks for it. */
export const CLIENT_FROM = 'From Google Cloud Console → APIs & Services → Credentials → your OAuth client.'

/** The client the person typed, each value trimmed; `null` while either is blank. */
export function clientGiven(clientId: string, clientSecret: string): OAuthClient | null {
  const client = { client_id: clientId.trim(), client_secret: clientSecret.trim() }
  return client.client_id && client.client_secret ? client : null
}

/** Google's personal setup, preselecting a Desktop client for an AI agent. */
export const PERSONAL_GOOGLE_SETUP =
  'https://console.cloud.google.com/auth/overview/personal?apis=ws%2Cwsmcp%2Ctasksmcp&clientType=desktop&isAgent=true'

export function googleClient(client: OAuthClient): boolean {
  return /^[0-9]+(?:-[a-zA-Z0-9_-]+)?\.apps\.googleusercontent\.com$/.test(client.client_id)
}

/** Read only the two client fields. Never import URLs, tokens or web/service account keys. */
export async function desktopClient(file: File): Promise<OAuthClient | null> {
  if (file.size > 64 * 1024) return null
  try {
    const value = JSON.parse(await file.text())?.installed
    if (typeof value?.client_id !== 'string' || typeof value.client_secret !== 'string') return null
    const client = clientGiven(value.client_id, value.client_secret)
    return client && googleClient(client) ? client : null
  } catch {
    return null
  }
}

/** Said under the client's form when a value is missing (`400 client` too). */
export const CLIENT_MISSING = 'Enter both the Client ID and the Client secret.'

/** What the client's form says when "Save and sign in" was refused or failed. */
export function clientRefusedLine(error: unknown): string {
  const word = error instanceof ApiError ? error.error : null
  if (word === 'client') return CLIENT_MISSING
  if (word === 'no_saved_client') return 'No previous Gmail setup found on this Mac. Start with Google below.'
  if (word === 'setup') return "Splash couldn't save Gmail settings on this Mac. Check your profile and try again."
  if (word === 'busy') return REFUSED_LINE.busy
  if (word === 'keychain') return "The Keychain couldn't be used. Unlock it and try again."
  return "That didn't work. Try again."
}

/**
 * Whether a connection can be given another client: signed out, or a failed sign-in with
 * a client kept (`client_kept`). Not while a sign-in is kept: that is signed out first.
 */
export const takesAnotherClient = (connection: Connection): boolean =>
  connection.state === 'signed_out' || (connection.state === 'problem' && connection.client_kept === true)

/** The button that widens a connected sign-in ("Allow sending"); `null` when it lacks nothing. */
export const allowLabel = (connection: Connection): string | null =>
  connection.state === 'connected' && connection.allow ? `Allow ${connection.allow}` : null

/** Said once under a widening: the new sign-in replaces the one kept, whatever account it is. */
export const SAME_ACCOUNT = 'Choose the same account in the browser.'

/** A read refused because the app's source is not connected (`409 not_connected`). */
export const refusedNotConnected = (error: unknown): boolean =>
  error instanceof ApiError && error.status === 409 && error.error === 'not_connected'

/** What Mail says in place of its list while Gmail isn't connected, and its one button (or none). */
export interface MailNotice {
  line: string
  action: string | null
}

/**
 * Mail's list refused as not connected, said by where Gmail's connection stands: a sign-in
 * under way, signed out (its client kept: one press signs in), or anything else (no Gmail
 * set up, its sign-in unreadable, the connections not read yet).
 */
export function mailNotice(gmail: Connection | undefined): MailNotice {
  if (gmail?.state === 'signing_in') return { line: 'Finishing the Gmail sign-in…', action: null }
  if (gmail?.state === 'signed_out') return { line: "You're signed out of Gmail.", action: 'Sign in' }
  return { line: "Gmail isn't connected.", action: 'Connect Gmail' }
}
