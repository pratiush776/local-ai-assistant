import type { MorningItem } from './day'

const MIDNIGHT = 24 * 60

type Entry = { kind: 'item' | 'travel'; item: MorningItem; start: number; end: number }
export type Opening = { kind: 'opening'; start: number; end: number; afterReminder: boolean }
export type Segment = Entry | Opening

// The server sends local wall times. The browser's time zone may be different.
function minute(stamp: string, date: string) {
  const day = stamp.slice(0, 10)
  if (day !== date) return day < date ? 0 : MIDNIGHT
  return Number(stamp.slice(11, 13)) * 60 + Number(stamp.slice(14, 16)) + Number(stamp.slice(17, 19)) / 60
}

export function deadline(at: string, expires?: string | null) {
  return expires ? Math.floor(minute(expires, at.slice(0, 10))) : MIDNIGHT
}

export function hhmm(value: number) {
  return String(Math.floor(value / 60) % 24).padStart(2, '0') + ':' + String(value % 60).padStart(2, '0')
}

export function duration(minutes: number) {
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return [hours && hours + ' h', rest && rest + ' min'].filter(Boolean).join(' ')
}

/** Keep overlapping commitments visible and count their shared time only once.
 * A reminder is a point. A block may finish there but may not start there.
 * This is a preview. Calendar writes still go through the server's live checks.
 */
export function timeline(at: string, items: MorningItem[]): Segment[] {
  const date = at.slice(0, 10)
  const entries: Entry[] = []
  for (const item of items) {
    if (item.kind === 'upcoming') continue
    const start = minute(item.start, date)
    const end = item.end ? minute(item.end, date) : start
    if (item.leave_at) {
      const departure = minute(item.leave_at, date)
      if (departure < start) entries.push({ kind: 'travel', item, start: departure, end: start })
    }
    entries.push({ kind: 'item', item, start, end })
  }
  const segments: Segment[] = []
  let cursor = Math.ceil(minute(at, date))
  let lastReminder = -1
  function openUntil(end: number) {
    if (end > cursor) segments.push({ kind: 'opening', start: cursor, end, afterReminder: cursor === lastReminder })
  }
  for (const entry of entries.sort((a, b) => a.start - b.start)) {
    openUntil(Math.floor(entry.start))
    segments.push(entry)
    cursor = Math.max(cursor, Math.ceil(entry.end))
    if (entry.item.kind === 'reminder') lastReminder = entry.start
  }
  openUntil(MIDNIGHT)
  return segments
}

/** The top of a gap always means its first available minute. Further down,
 * snap to five-minute marks, preserving both exact edges of short gaps.
 */
export function dropTime(gap: Opening, minutes: number, offset: number, height: number): string | null {
  const first = gap.start + Number(gap.afterReminder)
  const last = gap.end - minutes
  if (last < first || minutes <= 0 || height <= 0) return null
  const edge = Math.min(height / 3, 20)
  if (offset <= edge) return hhmm(first)
  if (offset >= height - edge) return hhmm(last)
  const fraction = (offset - edge) / (height - 2 * edge)
  const rounded = Math.round((first + (last - first) * fraction) / 5) * 5
  return hhmm(Math.max(first, Math.min(last, rounded)))
}
