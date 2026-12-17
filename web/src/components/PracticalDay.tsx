import { useEffect, useId, useState, type ReactNode } from 'react'
import { clock, type Activity, type Finding, type Morning, type MorningAction, type MorningItem } from '../core/day'
import { duration, hhmm, timeline } from '../core/dayAgenda'
import { DayAgenda, Time } from './DayAgenda'
import { DayDetails, EventTime, type DayEntry } from './DayDetails'
import { AppIcon, RowChevronIcon } from './Icons'
import { PickTime } from './ScheduleActivity'
import { dayPrompt, useDayIsland } from './dayNotices'
import { useDrawer } from './useDrawer'

type Props = { heading: ReactNode; footer: ReactNode; morning: Morning; disabled: boolean; change: (action: MorningAction) => void }
type Open = (entry: DayEntry) => void
const tabs = ['Overview', 'Schedule'] as const

function isEventUpdate(finding: Finding, event: MorningItem) {
  return finding.kind === 'update' && !!event.update && finding.summary.includes(event.title) &&
    finding.sources.some(source => source.text === event.update?.body)
}

function summaryLine(item: Finding) {
  // The second half of a saved answer is a verbatim source excerpt. Keep
  // that in the Island where the speaker, source and date are visible.
  if (item.record === 'answer') {
    const topic = item.summary.split(' · ')[0]
    return <>{topic} <span className="text-row text-ink-muted">· {item.correction ? 'Your update' : item.sources[1]?.title || 'Saved note'}</span></>
  }
  const at = item.logistics?.last_start
  if (!at) return item.summary
  const stamp = clock(at.slice(11, 16))
  const start = item.summary.lastIndexOf('by ' + stamp)
  if (start === -1) return item.summary
  return <>{item.summary.slice(0, start)}<strong className="whitespace-nowrap font-semibold">by <time dateTime={at}>{stamp}</time></strong>{item.summary.slice(start + 3 + stamp.length)}</>
}

// A departure can be the next commitment even if the event itself starts
// after a reminder. The overview and the opening need to agree about this.
function commitments(morning: Morning) {
  const { at, items } = morning
  return items.filter(i => i.kind !== 'upcoming' && (i.end ? i.end > at : i.start >= at))
    .sort((a, b) => (a.leave_at ?? a.start).localeCompare(b.leave_at ?? b.start))
}

function quietBrief(morning: Morning) {
  if (!morning.continuity) return 'No new findings to share.'
  const remaining = commitments(morning)
  if (morning.minutes_free == null) return 'No new updates to share.'
  if (!remaining.length) return 'Your calendar is clear for the rest of today.'
  const first = remaining[0]
  if (first.start > morning.at && first.start.slice(11, 16) >= '12:00' && morning.at.slice(11, 16) < '12:00' && !first.leave_at)
    return 'Your morning is open.'
  return 'No new changes to today’s commitments.'
}

function laterLine(item: MorningItem, previous: MorningItem, afterNext: boolean, at: string) {
  const start = <Time at={item.start} />
  // Compare wall times on the same calendar date, independent of browser
  // time zone. This is a gap between two times, not a promise of free time.
  const end = previous.end
  const gap = end && item.start.slice(0, 10) === end.slice(0, 10)
    ? (Date.parse(item.start + 'Z') - Date.parse(end + 'Z')) / 60000 : 0
  const interval = gap > 0 && gap <= 120 && Number.isInteger(gap)
    ? gap + (gap === 1 ? ' minute' : ' minutes') : null
  const before = afterNext ? (previous.start <= at ? 'your current event' : 'your next event') : previous.title
  if (item.kind === 'reminder') {
    return <><strong className="font-semibold">{item.title}</strong> is set for {start}
      {interval && <>, {interval} after {before} ends</>}.</>
  }
  const place = item.update?.location || item.location
  if (interval && !item.leave_at) {
    return <>{item.title} starts at {start}, {interval} after {before} ends.</>
  }
  return <>{item.title}{place && <> at {place}</>}
    {item.end && item.end.slice(0, 10) === item.start.slice(0, 10)
      ? <> runs from {start} to <Time at={item.end} />.</>
      : <> starts at {start}.</>}
    {item.leave_at && item.leave_at > at && <> Leave by <Time at={item.leave_at} />.</>}</>
}

function Brief({ morning, remaining, open }: { morning: Morning; remaining: MorningItem[]; open: Open }) {
  const sources = useId()
  const { night_status: status, at } = morning
  const [next] = remaining
  // A prepared activity already has a home and its own evidence in details.
  const findings = (morning.findings ?? []).filter(item => item.kind !== 'personal' && item.expires_at > at)
  const quiet = morning.brief_quiet || morning.phase === 'quiet'
  const priority = (item: Finding) => item.kind === 'update' || (!quiet && item.record !== 'answer' &&
    (item.initiative ? item.initiative.surface === 'brief' : !item.carried))
  const first = findings.filter(priority)
  const context = findings.filter(item => !priority(item))
  // Changes and decisions lead. Only round out a sparse brief with today's
  // later commitments. The first one already has its own card below.
  type Row = { entry: Finding | MorningItem; line: ReactNode }
  function findingRow(item: Finding): Row {
    // The destination belongs on the next event card. Explain what changed here.
    if (!next?.location || !isEventUpdate(item, next)) return { entry: item, line: summaryLine(item) }
    return { entry: next, line: <>
      {next.start <= at ? 'Your current event' : 'Your next event'} changed rooms.
      {next.leave_at && next.leave_at >= at && <> <strong className="inline-block font-semibold">Leave by <Time at={next.leave_at} />.</strong></>}
    </> }
  }
  const visible = first.map(findingRow)
  if (!quiet && status === 'ready' && first.length < 2) {
    for (let i = 1; i < remaining.length && visible.length < 3; i++) {
      const item = remaining[i]
      if (item.start <= at || first.some(f => isEventUpdate(f, item))) continue
      visible.push({ entry: item, line: laterLine(item, remaining[i - 1], i === 1, at) })
    }
  }
  const heading = at.slice(11, 16) < '12:00' ? 'Morning brief' : 'Day brief'
  // On quiet days and after incomplete checks, keep the evidence reachable
  // by topic without volunteering a request, recommendation or source text.
  function contextLine(item: Finding) {
    if (!quiet && status === 'ready') return summaryLine(item)
    if (item.logistics) return item.logistics.subject
    if (item.kind === 'comparison') return 'Comparing your results'
    if (item.kind === 'study') return 'Study guide'
    return item.summary.split(' · ')[0]
  }
  return (
    <section aria-label={heading} className="flex min-w-0 grow shrink-0 flex-col">
      <div className="mb-1.5 flex items-center">
        <h2 className="font-display text-title @min-[34rem]:text-panel-title">{heading}</h2>
        {!morning.mail_available && status === 'ready' && <>
          <button type="button" aria-label="Brief sources" popoverTarget={sources}
            className="-my-1.5 -ms-1 grid size-11 shrink-0 cursor-pointer place-items-center rounded-full text-ink-muted hover:text-ink">
            <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round">
              <circle cx="8" cy="8" r="6.5" />
              <path d="M8 7.5v3.5M8 5v.1" />
            </svg>
          </button>
          <p id={sources} popover="auto"
            className="fixed m-auto h-fit w-[min(18rem,100vw-1.5rem)] rounded-row border border-rule bg-paper px-4 py-3 text-row text-ink [position-try-fallbacks:flip-block] supports-[position-area:bottom]:inset-auto supports-[position-area:bottom]:[position-area:bottom]">
            I didn’t check Mail overnight. This brief doesn’t include email updates.
          </p>
        </>}
      </div>
      {/* A long brief scrolls with the cards, leaving the composer in reach. */}
      <div>
        {status === 'missed' && <p className="py-1 text-row">I missed last night’s check. Here’s what I can still verify.</p>}
        {status === 'partial' && <p className="py-1 text-row">I couldn’t finish every check. Here’s what I verified.</p>}
        {visible.length ? <ul>{visible.map(({ entry, line }) => (
          <li key={entryKey(entry)} className="-mx-2">
            <button type="button" onClick={() => open(entry)}
              className="group flex min-h-11 w-full cursor-pointer items-start gap-2.5 rounded-row px-2 py-2 text-start text-message pointer-fine:hover:bg-paper/50 focus-visible:-outline-offset-2 @min-[34rem]:gap-3 @min-[34rem]:py-2.5 @min-[34rem]:text-body">
              <span className="min-w-0 max-w-measure flex-1 text-pretty [&_time]:whitespace-nowrap [&_time]:font-semibold">
                {line}
              </span>
              <span className="ms-auto mt-1 shrink-0 text-ink-muted transition-transform motion-safe:group-hover:translate-x-0.5"><RowChevronIcon /></span>
            </button>
          </li>
        ))}</ul> : status === 'ready' && (morning.continuity || morning.mail_available) && <p className="py-1 text-row text-ink-muted">{quietBrief(morning)}</p>}
        {!morning.mail_available && status !== 'ready' && status !== 'missed' && (
          <p className="py-1 text-chip text-ink-muted">I didn’t check Mail overnight.</p>
        )}
        {context.length > 0 && <ul aria-label="Related items"
          className="mt-2 grid gap-x-6 border-t border-rule pt-1 @min-[22rem]:grid-cols-2">
          {context.map(item => (
            <li key={entryKey(item)} className="-mx-2 min-w-0">
              <button type="button" onClick={() => open(item)}
                className="group flex min-h-11 w-full cursor-pointer items-center justify-between gap-2 rounded-row px-2 py-2 text-start text-row font-medium text-ink-muted pointer-fine:hover:bg-paper/50 focus-visible:-outline-offset-2">
                <span className="min-w-0 text-pretty">{contextLine(item)}</span>
                <span className="shrink-0 transition-transform motion-safe:group-hover:translate-x-0.5"><RowChevronIcon /></span>
              </button>
            </li>
          ))}
        </ul>}
      </div>
    </section>
  )
}

// Only promise time up to a verified boundary. The server's budget may run
// through midnight on an empty day, which isn't a promise of a free evening.
function opening(morning: Morning, idea: Activity) {
  const { at, items, minutes_free: free } = morning
  if (!idea.can_start || free == null || free < idea.minutes) return
  const plan = timeline(at, items)
  const index = plan.findIndex(part => part.kind === 'opening' && hhmm(part.start) === at.slice(11, 16))
  const gap = plan[index]
  const stop = plan[index + 1]
  if (!gap || gap.kind !== 'opening' || gap.afterReminder || !stop || stop.kind === 'opening' || gap.end - gap.start !== free) return
  const finish = gap.start + idea.minutes
  return { finish: hhmm(finish), spare: gap.end - finish }
}

// A countdown is about one calendar timestamp, not a claim that the time is
// free. Keep departures and ongoing events useful even without a suggestion.
function countdown(item: MorningItem, at: string) {
  const active = item.start <= at
  const leaving = !active && item.leave_at && item.leave_at >= at
  const stamp = active ? item.end : leaving ? item.leave_at : item.start
  if (!stamp || stamp.slice(0, 10) !== at.slice(0, 10)) return
  const minutes = Math.ceil((Date.parse(stamp + 'Z') - Date.parse(at + 'Z')) / 60000)
  if (leaving && minutes === 0) return 'Leave now'
  if (!(minutes > 0)) return
  return (active ? 'Ends in ' : leaving ? 'Leave in ' : 'In ') + duration(minutes)
}

function Card({ label, icon, entry, timing, line, open, interval, note }: {
  label: string; icon: string; entry: MorningItem | Activity; timing?: ReactNode
  line?: string | null; open: Open; interval?: string; note?: string
}) {
  return (
    <button type="button" onClick={() => open(entry)}
      className="group flex w-full min-w-0 cursor-pointer items-center gap-2 rounded-card bg-paper px-3.5 py-3 text-start text-chip focus-visible:-outline-offset-2 pointer-fine:hover:bg-paper/70 @min-[38rem]:gap-4 @min-[38rem]:px-5 @min-[38rem]:py-4">
      <span className="flex min-w-0 flex-1 flex-wrap items-center justify-between gap-x-3 gap-y-1.5 @min-[38rem]:flex-nowrap @min-[38rem]:gap-4">
        <span className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-ink-muted @min-[38rem]:w-32 @min-[38rem]:shrink-0">
          <span className="flex items-center gap-1.5 font-semibold"><AppIcon app={icon} />{label}</span>
          {interval && <span className="tabular-nums @min-[38rem]:basis-full @min-[38rem]:ps-5.5">
            <span aria-hidden="true" className="@min-[38rem]:hidden">· </span>{interval}
          </span>}
        </span>
        <span className="order-last grid min-w-0 basis-full gap-0.5 @min-[38rem]:order-none @min-[38rem]:flex-1">
          <span className="text-message font-semibold text-pretty">{entry.title}</span>
          {line && <span className="text-pretty text-ink-muted">{line}</span>}
        </span>
        {timing && <span className="grid gap-0.5 text-end tabular-nums @min-[38rem]:shrink-0 [&_time]:whitespace-nowrap">
          <span className="font-medium">{timing}</span>
          {note && <span className="text-ink-muted">{note}</span>}
        </span>}
      </span>
      <span className="shrink-0 text-ink-muted transition-transform motion-safe:group-hover:translate-x-0.5"><RowChevronIcon /></span>
    </button>
  )
}

function currentIdea(morning: Morning) {
  const { at, phase, minutes_free: free, night_status: status } = morning
  const choices = morning.ideas.filter(i => !i.completed && !i.scheduled_at && (!i.expires_at || i.expires_at > at))
  if (free == null) return
  const ready = choices.filter(i => i.can_start && i.minutes <= free)
  // Saved progress stays in Schedule if the exercise cannot resume now.
  if (phase === 'paused') return ready.find(i => i.id === 'bridge')
  if (morning.brief_quiet || morning.suggestions_paused || phase === 'quiet' || phase === 'later' ||
    status === 'partial' || status === 'missed') return
  // A missing multi-day choice is deliberate. Never substitute another option.
  if (morning.continuity) return ready.find(i => i.id === morning.suggested_id)
  return ready.find(i => i.id === morning.nudge) ?? ready[0]
}

function Overview({ morning, open }: { morning: Morning; open: Open }) {
  const { offeredId } = useDayIsland()
  const { at, phase, exercise } = morning
  const remaining = commitments(morning)
  const next = remaining[0]
  const scheduled = morning.ideas.find(i => i.id === next?.idea_id)
  const paused = phase === 'paused'
  const candidate = currentIdea(morning)
  const gap = candidate && opening(morning, candidate)
  const suggested = candidate?.id === offeredId || (next && !gap) ? undefined : candidate
  // The full reason can contain excerpts from the user's notes. Use the
  // short rationale attached to the current suggestion or its own summary.
  const rationale = suggested && morning.findings?.find(f =>
    f.kind === 'personal' && f.idea_id === suggested.id && f.expires_at > at)?.personal?.rationale
  return <>
    <Brief morning={morning} remaining={remaining} open={open} />
    {(next || suggested) && <div className="grid min-w-0 shrink-0 gap-2.5">
      {next && <Card label={next.start <= at ? 'Now' : 'Up next'} icon={next.kind === 'reminder' ? 'reminders' : 'calendar'}
        entry={next} interval={countdown(next, at)} timing={<EventTime item={next} />} open={open}
        line={scheduled?.summary ?? next.update?.location ?? next.location} />}
      {suggested && <Card label={paused ? 'Paused' : 'Suggested'} icon="clock"
        entry={suggested} interval={duration(suggested.minutes)} open={open}
        timing={gap && <>Finish at <time dateTime={gap.finish}>{clock(gap.finish)}</time><span className="sr-only"> if you start now</span></>}
        note={gap && (gap.spare ? duration(gap.spare) + ' to spare' : 'No time to spare')}
        line={paused && exercise ? 'Question ' + (exercise.index + 1) + ' of ' + exercise.total : rationale || suggested.summary} />}
    </div>}
  </>
}

// A background refresh can revoke evidence before the day revision changes.
// Keep only a key. Resolve it against the current data on either tab.
function entryKey(entry: DayEntry) {
  if ('version' in entry) return JSON.stringify(['finding', entry.id, entry.version])
  if ('start' in entry) return JSON.stringify([entry.kind, entry.item_id, entry.title, entry.start, entry.idea_id])
  return JSON.stringify(['idea', entry.id])
}

export function PracticalDay({ heading, footer, morning, disabled, change }: Props) {
  const { setBusy, viewRequest, showPanel, recordChatOpen } = useDayIsland()
  const drawer = useDrawer()
  const id = useId()
  const [tab, setTab] = useState<typeof tabs[number]>('Overview')
  const [selection, select] = useState<{ revision: number; key: string; mode: 'detail' | 'pick' }>()
  const [viewed, setViewed] = useState<typeof viewRequest>()
  const requested = !disabled && viewRequest && viewRequest !== viewed &&
    viewRequest.revision === morning.revision && viewRequest.id === morning.nudge ? dayPrompt(morning) : null
  // Keep the hidden Details panel mounted during Keep. Remounting it would
  // steal the Island from an unchanged conversation after a failed save.
  const current = (!disabled || recordChatOpen) && selection?.revision === morning.revision ? selection : undefined
  const selected = requested ?? (current?.mode === 'detail'
    ? [...morning.items, ...morning.ideas, ...(morning.findings ?? [])].find(e => entryKey(e) === current.key)
    : undefined)
  const update = selected && 'start' in selected ? morning.findings?.find(f => isEventUpdate(f, selected)) : undefined
  const picked = current?.mode === 'pick'
    ? morning.ideas.find(i => i.id === current.key && !i.scheduled_at && !i.completed) : undefined
  const busy = !!selected || !!picked
  useEffect(() => {
    if (!busy) return
    setBusy(true)
    return () => setBusy(false)
  }, [busy, setBusy])
  function open(entry: DayEntry) {
    showPanel?.()
    if (requested) setViewed(viewRequest)
    select({ mode: 'detail', key: entryKey(entry), revision: morning.revision })
  }
  function changeTab(name: typeof tabs[number]) {
    showPanel?.()
    select(undefined)
    if (requested) setViewed(viewRequest)
    setTab(name)
  }
  function close() {
    select(undefined)
    if (requested) {
      setViewed(viewRequest)
      // The temporary View button is gone. Give focus a persistent home.
      document.getElementById(id + tab)?.focus()
    }
  }
  return (
    <div className="flex h-full min-w-0 flex-col wrap-anywhere">
      {/* Keep the panel still and covered controls out of the tab order while Apps is open. */}
      <header inert={drawer.open} className="flex shrink-0 items-center justify-between gap-2 inert:opacity-0 motion-safe:transition-opacity motion-safe:duration-(--motion-fast) @min-[54rem]:-mx-5">
        {heading}
        <div role="tablist" aria-label="Today" className="relative isolate grid shrink-0 grid-cols-2 rounded-full bg-ink/8 p-0.75">
          <span aria-hidden="true"
            className={`pointer-events-none absolute inset-y-0.75 start-0.75 -z-10 w-[calc(50%-0.1875rem)] rounded-full bg-paper ring-1 ring-ink/5 [[data-theme=dark]_&]:bg-ink/15 motion-safe:transition-transform motion-safe:duration-(--motion-base) motion-safe:ease-out ${tab === 'Schedule' ? 'translate-x-full' : ''}`} />
          {tabs.map(name => <button type="button" role="tab" key={name} id={id + name}
            aria-controls={id} aria-selected={tab === name} tabIndex={tab === name ? 0 : -1}
            className="flex min-h-9 cursor-pointer items-center justify-center gap-1.5 rounded-full px-2.5 text-chip font-semibold text-ink-muted hover:text-ink aria-selected:text-ink pointer-coarse:min-h-11 @max-[34rem]:[&>svg]:hidden @min-[34rem]:px-4"
            onClick={() => changeTab(name)} onKeyDown={event => {
              const { key } = event
              if (!['Home', 'End', 'ArrowLeft', 'ArrowRight'].includes(key)) return
              event.preventDefault()
              const target = key === 'Home' ? tabs[0] : key === 'End' ? tabs[1] : tabs.find(t => t !== name)!
              changeTab(target)
              document.getElementById(id + target)?.focus()
            }}>
            {name === 'Overview' ? (
              <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round">
                <path d="M2.5 3.5h11M2.5 8h11M2.5 12.5h6.5" />
              </svg>
            ) : <AppIcon app="calendar" />}
            {name}
          </button>)}
        </div>
      </header>
      <div role="tabpanel" id={id} aria-labelledby={id + tab} className="mt-4 flex min-h-0 min-w-0 flex-1 flex-col gap-3 @min-[34rem]:gap-5 [@media(max-height:44rem)]:mt-3 [@media(max-height:44rem)]:gap-3">
        {tab === 'Overview' ? <Overview morning={morning} open={open} /> :
          <DayAgenda onDrag={setBusy} morning={morning} disabled={disabled} change={change} openDetail={open} />}
        {footer}
      </div>
      {selected && <DayDetails key={entryKey(selected)} entry={selected} update={update} morning={morning} change={change} close={close}
        pick={key => select({ mode: 'pick', key, revision: morning.revision })} />}
      {picked && <PickTime key={picked.id} at={morning.at} items={morning.items} idea={picked} close={() => select(undefined)}
        schedule={(idea, time, minutes) => change({ action: 'place', idea_id: idea.id, time, minutes })} />}
    </div>
  )
}
