import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { clock, dateName, type Activity, type Finding, type Morning, type MorningAction, type MorningItem } from '../core/day'
import { duration, hhmm, timeline } from '../core/dayAgenda'
import { calendarInsights, hasDetail, type CalendarInsight } from '../core/dayBrief'
import { rem } from '../theme/rem'
import { CalendarDetail, CalendarLine } from './CalendarBrief'
import { DayAgenda, Time } from './DayAgenda'
import { DayDetails, EventTime, type DayEntry } from './DayDetails'
import { AppIcon, RowChevronIcon, TodayIcon } from './Icons'
import { PickTime } from './ScheduleActivity'
import { useTodayScreen } from './todayScreen'
import { ToastStack, type Toast } from './ToastStack'
import { dayPrompt, toastKey, useDayIsland } from './dayNotices'
import { useDaySwipe } from './useDaySwipe'
import { useDrawer } from './useDrawer'
import { bytes } from '../core/storage'
import { DayPanel } from './DayIsland'
import { useServices } from '../services'
import { useQuery } from '@tanstack/react-query'
import { openSettings } from './settingsDoor'

type Props = {
  welcome: string; footer: ReactNode; morning: Morning; disabled: boolean; change: (action: MorningAction) => void
  lowSpace?: number; openPlanner?: () => void; stalePlan?: boolean
}
type Entry = DayEntry | CalendarInsight
type Open = (entry: Entry) => void

function isInsight(entry: Entry): entry is CalendarInsight {
  return 'windows' in entry || 'gap' in entry
}
const tabs = ['Overview', 'Schedule'] as const
const compactDate = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' })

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
  if (morning.live || morning.preparation_state) {
    const remaining = commitments(morning)
    if (!remaining.length) return 'Nothing else scheduled today.'
    const events = remaining.filter(i => i.kind === 'event').length
    const reminders = remaining.length - events
    const counts = [events && (events === 1 ? '1 commitment' : events + ' commitments'),
      reminders && (reminders === 1 ? '1 reminder' : reminders + ' reminders')].filter(Boolean)
    return counts.join(' and ') + ' left today.'
  }
  if (!morning.continuity) return 'No new findings to share.'
  const remaining = commitments(morning)
  if (morning.minutes_free == null) return 'No new updates to share.'
  if (!remaining.length) return 'Your calendar is clear for the rest of today.'
  const first = remaining[0]
  if (first.start > morning.at && first.start.slice(11, 16) >= '12:00' && morning.at.slice(11, 16) < '12:00' && !first.leave_at)
    return 'Your morning is open.'
  return 'No new changes to today’s commitments.'
}

function Brief({ morning, remaining, insights, open }: {
  morning: Morning; remaining: MorningItem[]; insights: CalendarInsight[]; open: Open
}) {
  const sources = useId()
  const { night_status: status, at } = morning
  const [next] = remaining
  // A prepared activity already has a home and its own evidence in details.
  const findings = (morning.findings ?? []).filter(item => item.kind !== 'personal' && item.expires_at > at)
  const quiet = morning.brief_quiet || morning.phase === 'quiet'
  const priority = (item: Finding) => item.kind === 'pickup' || item.kind === 'update' || item.kind === 'reminder' || (!quiet && item.record !== 'answer' &&
    (item.initiative ? item.initiative.surface === 'brief' : !item.carried))
  const first = findings.filter(priority).sort((a, b) => Number(b.kind === 'update') - Number(a.kind === 'update'))
  const context = findings.filter(item => !priority(item))
  const progress = context.every(item => item.record)
  type Row = { entry: Entry; line: ReactNode; icon: string }
  function findingRow(item: Finding): Row {
    if (item.pickup) {
      const [action, ...timing] = item.summary.split(' · ')
      return { entry: item, icon: 'clock', line: <>{action}
        {!!timing.length && <span className="text-row text-ink-muted"> · {timing.join(' · ')}</span>}</> }
    }
    if (item.kind === 'reminder') return { entry: item, icon: 'reminders', line: <>Due today · {item.summary}</> }
    const change = item.schedule_change
    if (change) {
      const delta = (Date.parse(change.start + 'Z') - Date.parse(change.previous_start + 'Z')) / 60000
      if (delta && Number.isInteger(delta)) return { entry: item, icon: 'calendar', line: <>
        {change.title} moved <strong className="font-semibold">{duration(Math.abs(delta))} {delta < 0 ? 'earlier' : 'later'}</strong>, to <Time at={change.start} />.
      </> }
    }
    // The destination belongs on the next event card. Explain what changed here.
    if (!next?.location || !isEventUpdate(item, next)) return { entry: item, icon: item.kind === 'update' ? 'calendar' : item.logistics ? 'clock' : 'knowledge', line: summaryLine(item) }
    return { entry: next, icon: 'calendar', line: <>
      {next.start <= at ? 'Your current event' : 'Your next event'} changed rooms.
      {next.leave_at && next.leave_at >= at && <> <strong className="inline-block font-semibold">Leave by <Time at={next.leave_at} />.</strong></>}
    </> }
  }
  const visible = first.map(findingRow)
  // Don't fill empty rows with the schedule. A derived signal must explain a
  // relationship between commitments and make its evidence navigable.
  for (const entry of visible.length < 2 ? insights : []) {
    visible.push({ entry, icon: entry.kind === 'opening' ? 'clock' : 'calendar', line: <CalendarLine entry={entry} /> })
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
    <section aria-label={heading} className="-mx-2 flex min-w-0 grow flex-col px-2 [@media(min-height:40rem)]:min-h-28 [@media(min-height:40rem)]:overflow-y-auto">
      <div className="mb-1.5 flex items-center">
        <h2 className="font-display text-title @min-[34rem]:text-panel-title">{heading}</h2>
        {(morning.live || (!morning.mail_available && status === 'ready')) && <>
          <button type="button" aria-label="Brief sources" popoverTarget={sources}
            className="-my-1.5 -ms-1 grid size-11 shrink-0 cursor-pointer place-items-center rounded-full text-ink-muted hover:text-ink">
            <svg aria-hidden="true" className="size-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round">
              <circle cx="8" cy="8" r="6.5" />
              <path d="M8 7.5v3.5M8 5v.1" />
            </svg>
          </button>
          <p id={sources} popover="auto"
            className="fixed m-auto h-fit w-[min(18rem,100vw-1.5rem)] rounded-row border border-rule bg-paper px-4 py-3 text-row text-ink [position-try-fallbacks:flip-block] supports-[position-area:bottom]:inset-auto supports-[position-area:bottom]:[position-area:bottom]">
            {morning.live || morning.preparation_state ? 'This brief uses your local calendar, reminders, suggestions you saved for today, accepted plan and check-in. Settings → Today lets you include chat projects, Knowledge and approved web searches. Mail stays separate.'
              : 'I didn’t check Mail overnight. This brief doesn’t include email updates.'}
            {(morning.preparation_state === 'partial' || morning.preparation_state === 'failed') &&
              ' Some checks couldn’t finish. Retry in Settings → Today.'}
          </p>
        </>}
      </div>
      {/* On short screens the whole day scrolls. Otherwise the stack stays by the composer. */}
      <div>
        {status === 'missed' && <p className="py-1 text-row">I missed last night’s check. Here’s what I can still verify.</p>}
        {status === 'partial' && <p className="py-1 text-row">I couldn’t finish every check. Here’s what I verified.</p>}
        {visible.length ? <ul>{visible.map(({ entry, line, icon }) => {
          const body = <>
            <span className="mt-1 shrink-0 text-ink-muted"><AppIcon app={icon} /></span>
            <span className="min-w-0 max-w-measure flex-1 text-pretty [&_time]:whitespace-nowrap [&_time]:font-semibold">{line}</span>
          </>
          const row = 'flex min-h-11 w-full items-start gap-2.5 px-2 py-2 text-start text-message @min-[34rem]:gap-3 @min-[34rem]:py-2.5 @min-[34rem]:text-body'
          return <li key={entryKey(entry)} className="-mx-2">
            {'version' in entry && !hasDetail(entry) ? <div className={row}>{body}</div> :
              <button type="button" data-day-detail="" onClick={() => open(entry)}
                className={`${row} group cursor-pointer rounded-row pointer-fine:hover:bg-paper/50 focus-visible:-outline-offset-2`}>
                {body}
                <span className="ms-auto mt-1 shrink-0 text-ink-muted transition-transform motion-safe:group-hover:translate-x-0.5"><RowChevronIcon /></span>
              </button>}
          </li>
        })}</ul> : (morning.live || (status === 'ready' && (morning.continuity || morning.mail_available))) && <p className="py-1 text-row text-ink-muted">{quietBrief(morning)}</p>}
        {!morning.live && !morning.mail_available && status !== 'ready' && status !== 'missed' && (
          <p className="py-1 text-chip text-ink-muted">I didn’t check Mail overnight.</p>
        )}
        {context.length > 0 && <div className="mt-4 border-t border-rule pt-4">
          <h3 className="mb-1 text-row font-semibold">{progress ? 'Progress checks' : 'Related notes'}</h3>
          <ul aria-label="Related items">
            {context.map(item => {
              const check = !quiet && (morning.live || status === 'ready') && item.record === 'answer' &&
                item.sources[0]?.title === 'Progress check' && item.sources[0].text.trim()
              return <li key={entryKey(item)} className="-mx-2 min-w-0">
                {!hasDetail(item) ? <p className="px-2 py-2 text-row text-ink-muted">{contextLine(item)}</p> :
                  <button type="button" data-day-detail="" onClick={() => open(item)}
                    className="group flex min-h-11 w-full cursor-pointer items-center justify-between gap-2 rounded-row px-2 py-2 text-start text-row font-medium text-ink-muted pointer-fine:hover:bg-paper/50 focus-visible:-outline-offset-2">
                    <span className="flex min-w-0 flex-1 flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5">
                      <span className="text-pretty">{check || contextLine(item)}</span>
                      {check && <span className="text-chip font-normal">{item.correction ? 'Your update' : item.sources[1]?.title || 'Saved note'}</span>}
                    </span>
                    <span className="shrink-0 transition-transform motion-safe:group-hover:translate-x-0.5"><RowChevronIcon /></span>
                  </button>}
              </li>
            })}
          </ul>
        </div>}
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

function currentIdea(morning: Morning) {
  const { at, phase, minutes_free: free, night_status: status } = morning
  const choices = morning.ideas.filter(i => !i.completed && !i.scheduled_at && (!i.expires_at || i.expires_at > at))
  const ready = choices.filter(i => i.can_start && (free == null ? i.id === morning.suggested_id : i.minutes <= free))
  // Saved progress stays in Schedule if the exercise cannot resume now.
  if (phase === 'paused') return ready.find(i => i.id === 'bridge')
  if (morning.brief_quiet || morning.suggestions_paused || phase === 'quiet' || phase === 'later' ||
    status === 'partial' || status === 'missed') return
  // A missing multi-day choice is deliberate. Never substitute another option.
  if (morning.continuity) return ready.find(i => i.id === morning.suggested_id)
  return ready.find(i => i.id === morning.nudge) ?? ready[0]
}

function StorageDetails({ free, close }: { free: number; close: () => void }) {
  const { api } = useServices()
  const { data, isError } = useQuery({
    queryKey: ['storage', 'usage'],
    queryFn: ({ signal }) => api.storage.usage(signal),
    retry: false, gcTime: 0,
  })
  const largest = data?.threads.filter(t => t.bytes > 0).slice(0, 3)
  const reviewable = data?.threads.reduce((total, t) => t.pinned ? total
    : total + t.files.reduce((n, file) => file.kept ? n : n + file.bytes, 0), 0)
  return <DayPanel title="Storage" label="Details" close={close}>
    <div>
      <p className="font-semibold">{bytes(data?.free_bytes ?? free)} free on this Mac</p>
      <p className="mt-1 text-meta text-ink-muted">Video generation needs at least 10 GB free.</p>
    </div>
    {isError ? <p>Couldn’t check chat media.</p> : !data ? <p role="status">Checking chat media…</p> : (
      <div className="grid gap-2">
        <div className="flex justify-between gap-3 font-semibold"><span>Chat media</span><span>{bytes(data.media_bytes)}</span></div>
        {largest?.map(chat => <div className="flex justify-between gap-3 text-row" key={chat.thread_id}>
          <span className="truncate">{chat.title || 'Untitled chat'}</span>
          <span className="shrink-0">{bytes(chat.bytes)}</span>
        </div>)}
        {!!reviewable && <p className="text-meta text-ink-muted">Up to {bytes(reviewable)} in unpinned chats to review, excluding files marked Keep.</p>}
      </div>
    )}
    <button type="button" className="min-h-11 w-fit cursor-pointer rounded-full bg-ink px-4 text-row font-semibold text-paper"
      onClick={() => { close(); openSettings('storage') }}>Manage storage</button>
  </DayPanel>
}

function Overview({ morning, remaining, insights, open, lowSpace, reviewStorage, openPlanner }: {
  openPlanner?: () => void
  reviewStorage: () => void
  morning: Morning; remaining: MorningItem[]; insights: CalendarInsight[]; open: Open; lowSpace?: number
}) {
  const { offeredId } = useDayIsland()
  const { at, phase, exercise } = morning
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
  const toasts: Toast<DayEntry | 'storage'>[] = []
  if (lowSpace !== undefined) toasts.push({
    id: 'low-space', entry: 'storage', icon: 'storage', label: 'Storage',
    title: 'Running low on space', line: bytes(lowSpace) + ' free on this Mac', timing: 'Review storage',
  })
  if (next) toasts.push({
    id: JSON.stringify([next.kind, next.item_id ?? next.idea_id, next.start, next.end, next.leave_at, next.update?.received]),
    entry: next, label: next.start <= at ? 'Now' : 'Up next', title: next.title,
    icon: next.kind === 'reminder' ? 'reminders' : 'calendar',
    interval: countdown(next, at), timing: <EventTime item={next} />,
    line: scheduled?.summary ?? next.update?.location ?? next.location,
  })
  if (suggested) toasts.push({
    id: JSON.stringify([paused ? 'paused' : 'suggested', suggested.id, suggested.minutes, suggested.expires_at]),
    entry: suggested, label: paused ? 'Paused' : 'Suggested', title: suggested.title, icon: 'clock',
    interval: duration(suggested.minutes),
    timing: gap && <>Finish at <time dateTime={gap.finish}>{clock(gap.finish)}</time><span className="sr-only"> if you start now</span></>,
    note: gap && (gap.spare ? duration(gap.spare) + ' to spare' : 'No time to spare'),
    line: paused && exercise ? 'Question ' + (exercise.index + 1) + ' of ' + exercise.total : rationale || suggested.summary,
  })
  return <>
    {morning.live && openPlanner && !morning.items.length && !morning.ideas.length && !morning.findings?.length ? (
      <section className="flex grow flex-col items-start">
        <h2 className="font-display text-title @min-[34rem]:text-panel-title">Nothing scheduled today</h2>
        <p className="mt-2 max-w-measure text-row text-ink-muted">Ask Splash to set a reminder, or set aside time for one thing you want to finish.</p>
        <button type="button" onClick={openPlanner}
          className="mt-3 flex min-h-11 cursor-pointer items-center gap-1 text-row font-semibold hover:text-ink-muted">
          Plan your day <RowChevronIcon />
        </button>
      </section>
    ) : <Brief morning={morning} remaining={remaining} insights={insights} open={open} />}
    <ToastStack items={toasts} storageKey={toastKey(morning)}
      open={entry => entry === 'storage' ? reviewStorage() : open(entry)} />
  </>
}

// A background refresh can revoke evidence before the day revision changes.
// Keep only a key. Resolve it against the current data on either tab.
function entryKey(entry: Entry): string {
  if (isInsight(entry)) return entry.kind === 'opening'
    ? JSON.stringify(['gaps', entry.windows.map(w => [w.start, w.end, entryKey(w.before)])])
    : JSON.stringify([entry.kind, entryKey(entry.from), entryKey(entry.to), entry.boundary, entry.gap])
  if ('version' in entry) return JSON.stringify(['finding', entry.id, entry.version])
  if ('start' in entry) return JSON.stringify([entry.kind, entry.item_id, entry.title, entry.start, entry.idea_id])
  return JSON.stringify(['idea', entry.id])
}

// Leave the day in place if the drawer fits between the welcome and tabs.
// Otherwise reserve just its visible height, including after a resize or a
// second row of icons. Measure the layout box, not the animated clip.
function useDayHeader() {
  const header = useRef<HTMLElement>(null)
  const { open } = useDrawer()
  useLayoutEffect(() => {
    const row = header.current
    if (!open || !row) return
    const day = row.parentElement!
    const content = row.closest('main')?.querySelector<HTMLElement>('[data-day-overlay] .island-content')
    const wrap = content?.closest('.island-wrap')
    if (!content || !wrap) return
    const [welcome, tabs] = row.children
    const place = () => {
      const area = wrap.getBoundingClientRect()
      const middle = area.left + area.width / 2
      const half = content.offsetWidth / 2 + rem(0.75)
      const fits = welcome.getBoundingClientRect().right <= middle - half &&
        tabs.getBoundingClientRect().left >= middle + half
      const { top, bottom } = day.getBoundingClientRect()
      const edge = area.top + content.offsetHeight
      const gap = Math.max(rem(0.25), Math.min(rem(0.75), bottom - edge - row.offsetHeight))
      const space = fits ? 0 : Math.max(0, edge + gap - top)
      row.style.setProperty('--drawer-space', `${Math.ceil(space)}px`)
    }
    place()
    const observer = new ResizeObserver(place)
    for (const part of [content, day, row, welcome, tabs]) observer.observe(part)
    return () => observer.disconnect()
  }, [open])
  return header
}

export function PracticalDay({ welcome, footer, morning, disabled, change, lowSpace, openPlanner, stalePlan }: Props) {
  const { setBusy, viewRequest, showPanel, recordChatOpen } = useDayIsland()
  const header = useDayHeader()
  const id = useId()
  const [tab, setTab] = useState<typeof tabs[number]>('Overview')
  const date = morning.at.slice(0, 10)
  const plan = tab === 'Schedule' && openPlanner
  const [anchor, setAnchor] = useState<number>()
  const remaining = commitments(morning)
  const insights = tab === 'Overview' ? calendarInsights(morning, remaining) : []
  const [selection, select] = useState<{ revision: number; key: string; mode: 'detail' | 'pick' | 'storage' }>()
  const [viewed, setViewed] = useState<typeof viewRequest>()
  const requested = !disabled && viewRequest && viewRequest !== viewed &&
    viewRequest.revision === morning.revision && viewRequest.id === morning.nudge ? dayPrompt(morning) : null
  // Keep the hidden Details panel mounted during Keep. Remounting it would
  // steal the Island from an unchanged conversation after a failed save.
  const current = (!disabled || recordChatOpen) && selection?.revision === morning.revision ? selection : undefined
  const selected = requested ?? (current?.mode === 'detail'
    ? [...morning.items, ...morning.ideas, ...(morning.findings ?? []).filter(f => f.expires_at > morning.at), ...insights].find(e => entryKey(e) === current.key)
    : undefined)
  const update = selected && 'start' in selected ? morning.findings?.find(f => f.expires_at > morning.at && isEventUpdate(f, selected)) : undefined
  const picked = current?.mode === 'pick'
    ? morning.ideas.find(i => i.id === current.key && !i.scheduled_at && !i.completed) : undefined
  useTodayScreen(morning, selected ?? picked)
  const storageOpen = current?.mode === 'storage' && !requested && lowSpace !== undefined
  const busy = !!selected || !!picked || storageOpen
  useEffect(() => {
    if (!busy) return
    setBusy(true)
    return () => setBusy(false)
  }, [busy, setBusy])
  function open(entry: Entry) {
    showPanel?.()
    if (requested) setViewed(viewRequest)
    select({ mode: 'detail', key: entryKey(entry), revision: morning.revision })
  }
  function showTime(minute: number) {
    changeTab('Schedule', minute)
    document.getElementById(id + 'Schedule')?.focus()
  }
  function changeTab(name: typeof tabs[number], minute?: number) {
    setAnchor(minute)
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
  const swipe = useDaySwipe(tab === 'Overview', disabled || busy,
    () => changeTab(tab === 'Overview' ? 'Schedule' : 'Overview'), setBusy)
  return (
    <div ref={swipe.host} className="flex h-full min-w-0 flex-col wrap-anywhere">
      {/* Keep the drawer's space through its closing animation so an outside
          press lands on the same control when released. */}
      <header ref={header} className="flex shrink-0 items-center justify-between gap-2 motion-safe:transition-[margin-top] motion-safe:duration-(--motion-base) @min-[54rem]:-mx-[clamp(1.5rem,50vw-38rem,6rem)] [[data-day-overlay]:has([data-drawer])~[data-day-scroll]_&]:mt-(--drawer-space)">
        <div className="min-w-0">
          <h1 tabIndex={-1} className="text-balance font-display text-[1.125rem] leading-tight font-semibold tracking-tight @min-[34rem]:text-[1.375rem]">{welcome}</h1>
          <p className="mt-1 flex items-center gap-x-1.5 text-chip text-ink-muted @max-[26rem]:gap-x-0 @max-[34rem]:[&>svg]:hidden">
            <TodayIcon />
            <time dateTime={morning.at}>
              <span className="hidden @min-[34rem]:inline">{dateName(date)}</span>
              <span className={plan ? 'hidden @min-[26rem]:inline @min-[34rem]:hidden' : '@min-[34rem]:hidden'}>{dateName(date, 'short')}</span>
              {plan && <span className="@min-[26rem]:hidden">{compactDate.format(new Date(morning.at))}</span>}
              {' · '}<span className="whitespace-nowrap">{clock(morning.at.slice(11, 16))}</span>
            </time>
            {plan && <button type="button" aria-label="Plan today or tomorrow" onClick={plan}
              className="-my-3 min-h-11 min-w-11 shrink-0 cursor-pointer rounded-full font-semibold underline decoration-ink-muted/40 underline-offset-3 hover:text-ink">
              Plan
            </button>}
          </p>
        </div>
        <div role="tablist" aria-label="Today" className="relative isolate grid shrink-0 grid-cols-2 rounded-full bg-ink/8 p-0.75">
          <span aria-hidden="true"
            className={`pointer-events-none absolute inset-y-0.75 start-0.75 -z-10 w-[calc(50%-0.1875rem)] rounded-full bg-paper ring-1 ring-ink/5 [[data-theme=dark]_&]:bg-ink/15 motion-safe:transition-transform motion-safe:duration-(--motion-base) motion-safe:ease-out ${tab === 'Schedule' ? 'translate-x-full' : ''}`} />
          {tabs.map(name => <button type="button" role="tab" key={name} id={id + name}
            aria-controls={id} aria-selected={tab === name} tabIndex={tab === name ? 0 : -1}
            className="flex min-h-7 cursor-pointer items-center justify-center gap-1 rounded-full px-2 text-meta font-semibold text-ink-muted hover:text-ink aria-selected:text-ink pointer-coarse:-my-chip-pad pointer-coarse:min-h-11 [&>svg]:size-3.5 @max-[34rem]:[&>svg]:hidden @min-[34rem]:px-3"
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
      {stalePlan && openPlanner && <div role="status"
        className="mt-3 flex shrink-0 flex-wrap items-center justify-between gap-x-2 rounded-row bg-paper px-3 py-1 text-meta">
        <span className="min-w-36 flex-1">Your schedule changed. Plan blocks are hidden until you review the times.</span>
        <button type="button" className="min-h-11 cursor-pointer font-semibold underline underline-offset-4 hover:text-ink-muted"
          onClick={openPlanner}>Review plan</button>
      </div>}
      <div role="tabpanel" ref={swipe.panel} id={id} aria-labelledby={id + tab} className="mt-7 flex min-h-0 min-w-0 flex-1 flex-col gap-3 @min-[34rem]:mt-9 @min-[34rem]:gap-5 [@media(max-height:44rem)]:mt-5 [@media(max-height:44rem)]:gap-3">
        {tab === 'Overview' ? <Overview openPlanner={!disabled && !stalePlan ? openPlanner : undefined} morning={morning} remaining={remaining} insights={insights} open={open} lowSpace={lowSpace}
          reviewStorage={() => {
            showPanel?.()
            if (requested) setViewed(viewRequest)
            select({ mode: 'storage', key: 'storage', revision: morning.revision })
          }} /> :
          <DayAgenda initialMinute={anchor} onDrag={swipe.onDrag} morning={morning} disabled={disabled} change={change} openDetail={open} />}
        {footer}
      </div>
      {selected && (isInsight(selected)
        ? <CalendarDetail entry={selected} close={close} show={showTime} />
        : <DayDetails showTime={tab === 'Overview' ? showTime : undefined} key={entryKey(selected)} entry={selected} update={update} morning={morning} change={change} close={close}
        pick={key => select({ mode: 'pick', key, revision: morning.revision })} />)}
      {storageOpen && <StorageDetails free={lowSpace} close={close} />}
      {picked && <PickTime key={picked.id} at={morning.at} items={morning.items} idea={picked} close={() => select(undefined)}
        schedule={(idea, time, minutes) => change({ action: 'place', idea_id: idea.id, time, minutes })} />}
    </div>
  )
}
