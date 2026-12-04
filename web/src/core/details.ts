import type { Memory, Stats } from './types'

/**
 * How full the chat's context is, as a whole percentage from 0 to 100; `null` before the
 * chat's first answer (nothing to show but an empty ring).
 */
export function contextShare(stats: Stats): number | null {
  if (stats.context_tokens === null || stats.window_tokens <= 0) return null
  return Math.min(100, Math.round((stats.context_tokens / stats.window_tokens) * 100))
}

/** A count with the device's grouping: "5,240". `locale` is the device's when left out. */
export function formatCount(count: number, locale?: string): string {
  return new Intl.NumberFormat(locale).format(count)
}

/** "1 time", "2 times". */
export function formatTimes(count: number, locale?: string): string {
  return `${formatCount(count, locale)} ${count === 1 ? 'time' : 'times'}`
}

/**
 * When a chat was started, in the device's language and time zone: "2 Dec, 14:05" in
 * British English. The two are the device's when left out.
 */
export function formatStarted(iso: string, locale?: string, timeZone?: string): string {
  return new Intl.DateTimeFormat(locale, {
    day: 'numeric',
    month: 'short',
    hour: 'numeric',
    minute: '2-digit',
    timeZone,
  }).format(new Date(iso))
}

/** The Memory line of a chat's details. */
export const MEMORY_WORDS: Record<Memory, string> = {
  none: 'Nothing yet',
  pending: 'Not yet',
  saving: 'Saving…',
  saved: 'Saved',
}
