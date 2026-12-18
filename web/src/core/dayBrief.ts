import type { Finding, Morning, MorningItem } from './day'
import { timeline } from './dayAgenda'
import { minutesAt } from './hourGrid'

export type CalendarWindow = { start: number; end: number; before: MorningItem; departure: boolean }
export type CalendarInsight =
  | { kind: 'opening'; windows: CalendarWindow[]; best: CalendarWindow }
  | { kind: 'transfer' | 'overlap'; from: MorningItem; to: MorningItem; gap: number; boundary: number }

export function placeOf(item: MorningItem) {
  return item.update?.location || item.location
}

// A summary alone is readable in place. Neither a duplicate source nor the
// generic Ask button is a reason to open an Island.
export function hasDetail(finding: Finding): boolean {
  return !!(finding.pickup || finding.schedule_change || finding.correction || finding.logistics || finding.comparison ||
    finding.research || finding.web || finding.initiative?.question ||
    finding.sources.some(s => s.text.trim() && (s.text.trim() !== finding.summary.trim() || s.published || s.url)))
}

function transition(remaining: MorningItem[], at: string): CalendarInsight | undefined {
  const today = at.slice(0, 10)
  let last: MorningItem | undefined
  let tight: CalendarInsight | undefined
  for (const item of remaining) {
    const boundary = item.leave_at ?? item.start
    if (boundary.slice(0, 10) !== today) continue
    if (last?.end && last.end.startsWith(today) && item.start >= at && boundary >= at) {
      const gap = (Date.parse(boundary + 'Z') - Date.parse(last.end + 'Z')) / 60000
      if (gap < 0) return { kind: 'overlap', from: last, to: item, gap, boundary: minutesAt(boundary.slice(11, 16)) }
      // A short change of venue merits checking. We don't know the travel
      // time, and shouldn't turn it into a claim that someone will be late.
      if (!tight && Number.isInteger(gap) && gap <= 45 && item.kind === 'event' && !item.leave_at &&
          placeOf(last) && placeOf(item) && placeOf(last) !== placeOf(item)) {
        tight = { kind: 'transfer', from: last, to: item, gap, boundary: minutesAt(item.start.slice(11, 16)) }
      }
    }
    if (item.end && (!last?.end || item.end > last.end)) last = item
  }
  return tight
}

// Compare real calendar boundaries only. No promise of an open evening
// from the synthetic end of the day. Don't count the minute of a reminder.
function opening(morning: Morning): CalendarInsight | undefined {
  if (morning.minutes_free == null) return
  const segments = timeline(morning.at, morning.items)
  const now = minutesAt(morning.at.slice(11, 16))
  const windows: CalendarWindow[] = []
  for (const [i, part] of segments.entries()) {
    if (part.kind !== 'opening') continue
    const stop = segments[i + 1]
    if (!stop || stop.kind === 'opening' || part.end >= 1440) continue
    if (part.start === now && !part.afterReminder && part.end - now !== morning.minutes_free) return
    const start = part.start + Number(part.afterReminder)
    if (start < part.end) windows.push({ start, end: part.end, before: stop.item, departure: stop.kind === 'travel' })
  }
  // A lone current countdown is already on Up next. A future window
  // between commitments is useful even when it's the only one.
  if (!windows.length || (windows.length === 1 && windows[0].start === now)) return
  const best = windows.reduce((a, b) => b.end - b.start > a.end - a.start ? b : a)
  if (best.end - best.start < 20) return
  return { kind: 'opening', best, windows }
}

export function calendarInsights(morning: Morning, remaining: MorningItem[]): CalendarInsight[] {
  if ((!morning.live && morning.night_status !== 'ready') || morning.brief_quiet || morning.phase === 'quiet') return []
  const crossing = transition(remaining, morning.at)
  const gap = opening(morning)
  if (!crossing) return gap ? [gap] : []
  if (!gap) return [crossing]
  // A change of venue is not a recommendation to use the time for work.
  if (crossing.kind === 'transfer' && gap.kind === 'opening' && gap.best.before === crossing.to)
    return [crossing]
  // Lead with a conflict, otherwise put the earlier decision first.
  return crossing.kind === 'transfer' && gap.kind === 'opening' && gap.best.start < crossing.boundary
    ? [gap, crossing] : [crossing, gap]
}
