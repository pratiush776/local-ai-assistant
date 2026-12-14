import { ApiError } from './api'
import type { Connection } from './types'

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
