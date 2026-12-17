import type { MorningItem } from './day'
import { deadline, timeline, type Opening, type Segment } from './dayAgenda'

type Entry = Exclude<Segment, { kind: 'opening' }>
export type Appointment = Entry & { top: number; bottom: number; column: number; columns: number }

// One hour is six rem. Keep the time scale linear and give short items a
// three-rem target, distributing collisions horizontally instead of moving time.
export function appointments(segments: Segment[]): Appointment[] {
  const entries = segments.flatMap(segment => {
    if (segment.kind === 'opening') return []
    const travel = segment.kind === 'travel'
    const top = travel ? Math.max(0, Math.min(segment.start, segment.end - 16)) : segment.start
    const bottom = travel ? segment.end : Math.max(segment.end, top + 30)
    return [{ ...segment, top, bottom, column: 0, columns: 1 }]
  }).sort((a, b) => a.top - b.top)
  let group: Appointment[] = []
  let ends: number[] = []
  for (const entry of entries) {
    if (ends.every(end => end <= entry.top)) {
      group = []
      ends = []
    }
    const free = ends.findIndex(end => end <= entry.top)
    entry.column = free < 0 ? ends.length : free
    ends[entry.column] = entry.bottom
    group.push(entry)
    for (const other of group) other.columns = ends.length
  }
  return entries
}

// Short appointments have larger hit targets than their real durations.
// Report actual clock times, but centre the label in the visible room
// within the first hour so jumping to a long opening reveals its label.
export function openingLabel(gap: Opening, entries: Appointment[]) {
  const start = gap.start + Number(gap.afterReminder)
  const end = gap.end
  if (end === 1440 || end - start < 20) return
  let top = start
  let bottom = end
  for (const entry of entries) {
    if (entry.end <= gap.start) top = Math.max(top, entry.bottom)
    if (entry.start >= end) bottom = Math.min(bottom, entry.top)
  }
  if (bottom - top < 20) return
  return { start, end, center: Math.min((top + bottom) / 2, top + 30) }
}

export function minutesAt(value: string) {
  return Number(value.slice(0, 2)) * 60 + Number(value.slice(3, 5))
}

// A reminder marks an instant. Manual entries may meet it at either end.
// Automatic suggestions still stop at the reminder.
export function conflict(at: string, items: MorningItem[], start: number, minutes: number, expires?: string | null) {
  const end = start + minutes
  if (start < 0 || end > 1440) return 'Keep the full activity within today.'
  if (end > deadline(at, expires)) return 'That would finish after the deadline.'
  for (const block of timeline(at, items)) {
    if (block.kind === 'opening') continue
    if (start < block.end && end > block.start) {
      if (block.kind === 'travel') return 'Leave time for travel.'
      return block.item.kind === 'reminder' ? 'There’s a reminder during that time.' : 'That time is already booked.'
    }
  }
}

// Snap the pointer to five minutes. Preserve the exact start of an opening
// when its edge is off the grid, including the first available minute now.
export function gridDrop(at: string, items: MorningItem[], pointer: number, minutes: number, expires?: string | null) {
  const now = minutesAt(at.slice(11, 16))
  const edges = timeline(at, items).flatMap(segment => segment.kind === 'opening' ? [segment.start, segment.end - minutes] : [])
  const nearest = Math.min(1439, Math.max(0, Math.round(pointer / 5) * 5))
  const start = edges.reduce((best, edge) => Math.abs(edge - pointer) < Math.abs(best - pointer) && edge >= now ? edge : best, nearest)
  const error = start < now ? 'That time has passed.' : conflict(at, items, start, minutes, expires)
  return { start, error }
}
