import { clock } from '../core/day'
import { duration, hhmm } from '../core/dayAgenda'
import { placeOf, type CalendarInsight } from '../core/dayBrief'
import { DayPanel } from './DayIsland'
import { EventTime } from './DayDetails'
import { DAY_PRIMARY } from './DayFields'

function Stamp({ minute }: { minute: number }) {
  return <time dateTime={hhmm(minute)}>{clock(hhmm(minute))}</time>
}

export function CalendarLine({ entry }: { entry: CalendarInsight }) {
  if (entry.kind === 'opening') {
    const { best, windows } = entry
    const length = <strong className="whitespace-nowrap font-semibold">{duration(best.end - best.start)}</strong>
    return windows.length > 1
      ? <>Your longest gap between commitments is {length}, from <Stamp minute={best.start} /> to <Stamp minute={best.end} />.</>
      : <>You have a {length} gap before {best.departure && 'leaving for '}{best.before.title}, from <Stamp minute={best.start} /> to <Stamp minute={best.end} />.</>
  }
  const { from, to, gap } = entry
  if (entry.kind === 'overlap') {
    const what = to.leave_at ? 'Travel for ' + to.title : to.title
    return <>{what} {to.kind === 'reminder' ? 'is due' : 'starts'} at <Stamp minute={entry.boundary} />, before {from.title} ends.</>
  }
  return <>You have{' '}
    <strong className="whitespace-nowrap font-semibold">{gap ? duration(gap) : 'no gap'}</strong> to get from {placeOf(from)} to {placeOf(to)} after <Stamp minute={entry.boundary - gap} />.</>
}

export function CalendarDetail({ entry, close, show }: {
  entry: CalendarInsight; close: () => void; show: (minute: number) => void
}) {
  const title = entry.kind === 'opening' ? 'Open time today' : entry.kind === 'transfer' ? 'Time between locations' : 'Schedule conflict'
  const target = entry.kind === 'opening' ? entry.best.start :
    entry.kind === 'transfer' ? entry.boundary - entry.gap : entry.boundary
  return <DayPanel label="Details" title={title} close={close}>
    {entry.kind === 'opening' ? <>
      <ol className="grid gap-1">
        {entry.windows.map(slot => <li key={slot.start}
          className={`flex items-center justify-between gap-3 rounded-row px-3 py-2 text-row ${slot === entry.best ? 'bg-tint' : ''}`}>
          <div>
            <p className="font-semibold tabular-nums"><Stamp minute={slot.start} /> – <Stamp minute={slot.end} /></p>
            <p className="text-chip text-ink-muted">{slot.departure ? 'Before leaving for ' : slot.before.kind === 'reminder' ? 'Before reminder · ' : 'Before '}{slot.before.title}</p>
          </div>
          <span className="shrink-0 tabular-nums">{duration(slot.end - slot.start)}</span>
        </li>)}
      </ol>
      <p className="text-row text-ink-muted">Gaps end at a calendar entry, reminder or planned departure. Allow for any travel you haven’t scheduled.</p>
    </> : <>
      <ol className="grid gap-2">
        {[entry.from, entry.to].map((item, i) => <li key={i} className="rounded-row bg-tint px-3 py-2">
          <p className="font-semibold">{item.title}</p>
          <p className="text-row text-ink-muted"><EventTime item={item} />{placeOf(item) && <> · {placeOf(item)}</>}</p>
        </li>)}
      </ol>
      {entry.kind === 'transfer'
        ? <p>{entry.gap ? 'You have ' + duration(entry.gap) + ' for the trip.' : 'One ends when the next starts.'} Check the route before you leave. Travel time isn’t on the calendar.</p>
        : <p>{entry.to.leave_at ? 'The planned departure' : entry.to.kind === 'reminder' ? 'Your reminder' : 'The second event'} falls {duration(Math.ceil(-entry.gap))} before the first event ends.</p>}
    </>}
    <div><button type="button" className={DAY_PRIMARY} onClick={() => show(target)}>Show in Schedule</button></div>
  </DayPanel>
}
