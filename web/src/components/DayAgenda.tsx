import { useEffect, useRef, useState, type DragEvent, type ReactNode } from 'react'
import { clock, type Activity, type Finding, type Morning, type MorningAction, type MorningItem } from '../core/day'
import { deadline, dropTime, duration, hhmm, timeline, type Opening } from '../core/dayAgenda'
import { conflict, minutesAt } from '../core/hourGrid'
import { ActivityDeck } from './ActivityDeck'
import { DAY_PRIMARY, DAY_QUIET } from './DayFields'
import { ChevronIcon, RowChevronIcon } from './Icons'
import { HourGrid } from './HourGrid'
import { PickTime } from './ScheduleActivity'

type Change = (action: MorningAction) => void
type Props = {
  morning: Morning; disabled: boolean; change: Change; onDrag: (busy: boolean) => void
  initialMinute?: number
  openDetail?: (entry: MorningItem | Activity | Finding) => void
}
type Selection = { mode: 'drag' | 'pick'; id: string; revision: number; date: string }
const lane = 'grid grid-cols-[4.25rem_1.25rem_minmax(0,1fr)] items-start @min-[26rem]:grid-cols-[4.75rem_2rem_minmax(0,1fr)]'
const card = 'min-w-0 rounded-row bg-paper px-3 @min-[26rem]:px-4'

export function Time({ at }: { at: string }) {
  const value = clock(at.slice(11, 16))
  return <time dateTime={at}>{value.replace(/:00(?=\s?[AP]M)/i, '')}</time>
}

function Marker({ at, current, travel, compressed }: {
  at: string; current: boolean; travel?: boolean; compressed?: boolean
}) {
  return <>
    <span className={`text-end text-meta tabular-nums pt-2 ${current || travel ? 'font-semibold' : 'text-ink-muted'}`}>
      {travel && <span className="sr-only">Leave by </span>}
      <Time at={at} />
    </span>
    <span className="relative z-1 flex h-full justify-center pt-3.5" aria-hidden="true">
      <span className={`size-2 rounded-full ring-2 ring-bone ${current ? 'bg-amber' : 'bg-ink-muted'}`} />
      {compressed && <svg className="absolute top-1/2 size-3 bg-bone text-ink-muted" viewBox="0 0 12 12">
        <path d="M2 6l8-4M2 10l8-4" stroke="currentColor" />
      </svg>}
    </span>
  </>
}

// Expanding the bottom of the opening moves later cards out of the way.
// Measure the original span, never the animated height, to keep the time
// under a stationary pointer unchanged as that space opens up.
function Gap({ gap, at, drag, place }: {
  gap: Opening; at: string; drag?: Activity; place: (idea: Activity, time: string) => void
}) {
  const [over, setOver] = useState<string>()
  const span = gap.end - gap.start
  const current = hhmm(gap.start) === at.slice(11, 16)
  const limit = deadline(at, drag?.expires_at)
  const target = { ...gap, end: Math.min(gap.end, limit) }
  const available = drag && target.end - gap.start - Number(gap.afterReminder) >= drag.minutes
  const preview = available && over
  const after = gap.end === 1440
  const size = after ? 2.75 : Math.min(5.25, 2 + span / 48)
  const height = size + 'rem'
  const slot = hhmm(gap.start + Number(gap.afterReminder))
  const label = after ? current ? 'Calendar open' : 'Open afterward' : duration(span) + ' open'
  function hover(e: DragEvent<HTMLLIElement>) {
    if (!drag || !available) return
    e.preventDefault()
    e.dataTransfer.dropEffect = 'move'
    const box = e.currentTarget.firstElementChild!.getBoundingClientRect()
    const time = dropTime(target, drag.minutes, e.clientY - box.top, box.height)
    if (time && time !== preview) setOver(time)
    return time
  }
  return (
    <li data-slot={slot} className={`relative transition-[padding] duration-(--motion-base) ease-out ${preview ? 'pb-10' : ''}`}
      onDragOver={hover} onDragLeave={() => setOver(undefined)}
      onDrop={e => {
        const time = hover(e)
        setOver(undefined)
        if (drag && time) place(drag, time)
      }}>
      <div className={`${lane} pointer-events-none`} style={{ height }}>
        {gap.afterReminder ? <span className="col-span-2" /> :
          <Marker at={at.slice(0, 11) + hhmm(gap.start)} current={current} compressed={!after && span >= 120} />}
        <div className={`flex min-w-0 flex-wrap items-center gap-x-2 text-ink-muted h-full text-meta ${available ? 'rounded-row bg-paper/60 px-2' : ''}`}>
          {current && <span className="font-semibold text-ink">Now</span>}
          {drag && !available ? limit <= gap.start ? 'Past deadline' : 'Too short' : label}
        </div>
      </div>
      {drag && preview && (
        <div data-preview={preview}
          className={`${lane} pointer-events-none absolute inset-x-0 bottom-0 z-10 items-center bg-bone`}>
          <span className="text-end text-meta font-semibold tabular-nums">{clock(preview)}</span>
          <span className="justify-self-center rounded-full bg-amber p-1" />
          <span className="flex min-w-0 items-center gap-2 rounded-row bg-paper px-3 py-2 text-row ring-1 ring-inset ring-ink-muted">
            <span className="flex-1 truncate font-semibold">{drag.title}</span>
            <span className="text-meta text-ink-muted">{drag.minutes} min</span>
          </span>
        </div>
      )}
    </li>
  )
}

function Grip() {
  return <svg className="size-5 shrink-0 text-ink-muted pointer-coarse:hidden" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
    {[5, 10, 15].map(y => <g key={y}><circle cx="7.5" cy={y} r="1.35" /><circle cx="12.5" cy={y} r="1.35" /></g>)}
  </svg>
}

function Row({ title, line, timing, children, drag, onEnd, open }: {
  title: string; line: ReactNode; timing?: string; children: ReactNode
  drag?: (e: DragEvent) => void; onEnd?: () => void; open?: () => void
}) {
  const trigger = {
    draggable: !!drag, onDragStart: drag, onDragEnd: onEnd,
    className: `flex min-h-11 list-none items-center gap-2 @min-[30rem]:gap-3 [&::-webkit-details-marker]:hidden ${open ? 'py-2.5 pointer-fine:hover:bg-paper/70' : 'py-2.5 hover:text-ink-muted'} ${drag ? 'cursor-grab active:cursor-grabbing' : 'cursor-pointer'}`,
  }
  const face = <>
    {drag && <Grip />}
    <span className="grid min-w-0 flex-1 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2 gap-y-0.5">
      <span className="min-w-0 text-message font-semibold text-pretty">{title}</span>
      {timing && <span className="whitespace-nowrap text-chip tabular-nums text-ink-muted @min-[26rem]:row-span-2 @min-[26rem]:text-row">{timing}</span>}
      <span className="col-span-2 text-chip text-ink-muted @min-[26rem]:col-span-1 @min-[26rem]:col-start-1 @min-[26rem]:text-row">{line}</span>
    </span>
    <span className="shrink-0 text-ink-muted transition-transform duration-(--motion-fast) group-open/row:rotate-180">
      {open ? <RowChevronIcon /> : <ChevronIcon />}
    </span>
  </>
  if (open) return <button type="button" data-day-detail="" onClick={open} {...trigger}
    className={`${card} ${trigger.className} w-full text-start focus-visible:-outline-offset-2`}>{face}</button>
  return (
    <details className={`group/row ${card}`} name="agenda-row">
      <summary {...trigger}>{face}</summary>
      <div className="pb-3 text-row">{children}</div>
    </details>
  )
}

export function ActivityDetail({ idea, morning, change, pick, actions }: {
  idea: Activity; morning: Morning; change: Change; pick: () => void; actions?: ReactNode
}) {
  const [started, setStarted] = useState(false)
  const study = idea.id === 'bridge'
  const personal = morning.findings?.find(f => f.idea_id === idea.id)?.personal
  const timing = personal?.timing
  const paused = study && morning.phase === 'paused'
  if (idea.completed) return <><p>Completed today.</p><div className="mt-3 flex flex-wrap items-center gap-2">{actions}</div></>
  const steps = study && !idea.steps.length
    ? ['Fill in each blank from memory.', 'Reveal the answer and check it against your notes.']
    : idea.steps
  return (
    <>
      <p>{personal?.rationale || idea.reason}</p>
      {steps.length > 0 && <>
        <h3 className="mt-4 text-row font-semibold">Plan</h3>
        <ol aria-label="Plan" className="mt-2 list-decimal space-y-2 ps-5">
          {steps.map((step, index) => <li key={index}>{step}</li>)}
        </ol>
      </>}
      {timing && <p className="mt-3 text-row text-ink-muted">{timing}</p>}
      {!timing && !idea.scheduled_at && !idea.can_start && !started && <p className="mt-2 text-ink-muted">There isn’t enough time right now.</p>}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {started ? <button type="button" className={DAY_PRIMARY} onClick={() => change({ action: 'complete', idea_id: idea.id })}>
          {idea.id.startsWith('project-') ? 'Finish session' : 'Mark done'}
        </button>
          : idea.can_start && <button type="button" className={DAY_PRIMARY}
            onClick={() => study ? change(paused ? 'resume' : 'start') : setStarted(true)}>{paused ? 'Resume' : 'Start'}</button>}
        {!idea.scheduled_at && !started && <button type="button" className={DAY_QUIET} onClick={pick}>Add to calendar</button>}
        {actions}
      </div>
    </>
  )
}

function lineFor(item: MorningItem, idea: Activity | undefined) {
  if (idea) return idea.completed ? 'Completed' : idea.summary
  if (item.kind === 'reminder') return 'Reminder'
  return item.update?.location || item.location
}

// A proposal can start a screen below its destination. The scrolling surface
// is the Today pane, which can end well inside the browser window.
function scrollAtEdges(pane: HTMLElement) {
  const edge = Math.min(pane.clientHeight / 6, parseFloat(getComputedStyle(pane).fontSize) * 3)
  let speed = 0
  let last = 0
  let frame = 0
  function stop() {
    cancelAnimationFrame(frame)
    frame = 0
  }
  function step(now: number) {
    const before = pane.scrollTop
    pane.scrollTop += speed * (last ? Math.min(32, now - last) : 16)
    last = now
    frame = pane.scrollTop === before ? 0 : requestAnimationFrame(step)
  }
  function track(e: globalThis.DragEvent) {
    const { top, bottom } = pane.getBoundingClientRect()
    const delta = e.clientY < top + edge ? e.clientY - top - edge : Math.max(0, e.clientY - bottom + edge)
    if (!delta) return stop()
    speed = delta / 120
    if (!frame) {
      last = 0
      frame = requestAnimationFrame(step)
    }
  }
  function leave(e: globalThis.DragEvent) {
    if (!(e.relatedTarget instanceof Node && pane.contains(e.relatedTarget))) stop()
  }
  pane.addEventListener('dragover', track)
  pane.addEventListener('dragleave', leave)
  return () => {
    stop()
    pane.removeEventListener('dragover', track)
    pane.removeEventListener('dragleave', leave)
  }
}

// Use the same confirmed start and candidate times as the activity detail
// and picker. A candidate is a preview, never a scheduled calendar entry.
function activityTiming(morning: Morning, idea: Activity) {
  const { at, items, minutes_free: free } = morning
  const now = minutesAt(at.slice(11, 16))
  const fits = (start: number) => !conflict(at, items, start, idea.minutes, idea.expires_at)
  if (idea.can_start && free != null && free >= idea.minutes && fits(now)) {
    return <>Fits now · Finish at {clock(hhmm(now + idea.minutes))}</>
  }
  const slot = idea.slots.map(minutesAt).find(start => start > now && fits(start))
  if (slot != null) return <>Later · {clock(hhmm(slot))} – {clock(hhmm(slot + idea.minutes))}</>
  return idea.summary
}

export function DayAgenda({ morning, disabled, change, onDrag, openDetail, initialMinute }: Props) {
  const schedule = useRef<HTMLElement>(null)
  const [selection, setSelection] = useState<Selection>()
  const free = morning.ideas.filter(i => !i.scheduled_at && !i.completed && (!i.expires_at || i.expires_at > morning.at))
  const date = morning.at.slice(0, 10)
  const selected = !disabled && selection?.revision === morning.revision && selection.date === date
    ? free.find(i => i.id === selection.id) : undefined
  const drag = selection?.mode === 'drag' ? selected : undefined
  const choosing = !!selected

  useEffect(() => {
    if (!drag) return
    const pane = schedule.current?.closest<HTMLElement>('[data-day-scroll]')
    const list = schedule.current
    const stopPane = pane && scrollAtEdges(pane)
    const stopList = openDetail && list && scrollAtEdges(list)
    return () => { stopPane?.(); stopList?.() }
  }, [drag, openDetail])

  useEffect(() => {
    if (!choosing) return
    onDrag(true)
    return () => onDrag(false)
  }, [choosing, onDrag])

  function place(idea: Activity, time: string, minutes?: number) {
    setSelection(undefined)
    change({ action: 'place', idea_id: idea.id, time, minutes })
  }
  function select(idea: Activity, mode: Selection['mode']) {
    if (!disabled) setSelection({ mode, id: idea.id, revision: morning.revision, date })
  }
  function detail(idea: Activity) {
    return <ActivityDetail idea={idea} morning={morning} change={change} pick={() => select(idea, 'pick')} />
  }
  function proposal(idea: Activity) {
    return <Row title={idea.title} timing={idea.minutes + ' min'}
      open={openDetail && (() => openDetail(idea))}
      line={idea.id === 'bridge' && morning.phase === 'paused' && morning.exercise
        ? `Paused on question ${morning.exercise.index + 1} of ${morning.exercise.total}` : openDetail ? activityTiming(morning, idea) : idea.summary}
      drag={e => {
        if (disabled) { e.preventDefault(); return }
        e.dataTransfer.setData('application/x-splash-activity', idea.id)
        e.dataTransfer.effectAllowed = 'move'
        select(idea, 'drag')
      }}
      onEnd={() => setSelection(undefined)}>
      {detail(idea)}
    </Row>
  }
  return <>
    {openDetail ? <HourGrid initialMinute={initialMinute} pane={schedule} morning={morning} drag={drag} place={place} open={openDetail} /> :
    <section ref={schedule} data-day-timeline aria-labelledby="schedule">
      <h2 className="font-display text-title" id="schedule">Schedule</h2>
      <ol className="relative before:absolute before:start-[4.875rem] before:top-4 before:bottom-5 before:border-s before:border-ink-muted/35 @min-[26rem]:before:start-[5.75rem] mt-2">
        {timeline(morning.at, morning.items).map((segment, index, segments) => {
          if (segment.kind === 'opening') return <Gap key={`gap-${segment.start}-${drag?.id ?? ''}`} gap={segment} at={morning.at} drag={drag} place={place} />
          const { item, start, end } = segment
          const key = [segment.kind, item.kind, item.start, item.title, item.idea_id].join('/')
          const idea = morning.ideas.find(i => i.id === item.idea_id)
          const travel = segment.kind === 'travel'
          const next = segments[index + 1]
          const adjacent = next?.kind === 'item' && next.item === item
          const sameDay = item.start.slice(0, 10) === item.end?.slice(0, 10)
          const current = (travel ? item.leave_at! : item.start) <= morning.at && !!item.end && morning.at < (travel ? item.start : item.end)
          return <li key={key} className={`${lane} py-1`}>
            <Marker at={travel ? item.leave_at! : item.start} travel={travel} current={current} />
            {travel ? (
              <span className="py-2 text-chip text-ink-muted @min-[26rem]:text-row">
                {current ? 'Now · Travel' : 'Leave'}{!adjacent && (current ? ' to ' : ' for ') + item.title}
                {' · '}{duration(Math.round(end - start))}{adjacent && !current && ' travel'}
              </span>
            ) : (
              <Row title={item.title}
                timing={sameDay ? duration(Math.floor(end - start)) : undefined}
                line={[current && 'Now', lineFor(item, idea)].filter(Boolean).join(' · ')}>
                <p>{item.kind === 'reminder' ? 'Due today at ' : ''}<Time at={item.start} />{item.end && <> – <Time at={item.end} /></>}</p>
                {item.update && <div className="mt-2 border-s-2 border-rule ps-3">
                  <p className="font-semibold">{item.update.subject} · <Time at={item.update.received} /></p>
                  <blockquote className="mt-1">{item.update.body}</blockquote>
                  <p className="mt-1 text-ink-muted">Calendar still shows {item.location}.</p>
                </div>}
                {idea && detail(idea)}
                {item.idea_id && <button type="button" className="mt-1 min-h-11 cursor-pointer font-semibold hover:text-ink-muted"
                  onClick={() => change({ action: 'remove', idea_id: item.idea_id! })}>Remove from calendar</button>}
              </Row>
            )}
          </li>
        })}
      </ol>
    </section>}
    {openDetail && morning.findings?.filter(f => f.pickup && f.expires_at > morning.at).map(f => {
      const [action, ...timing] = f.summary.split(' · ')
      return <Row key={f.id} title={action} open={() => openDetail(f)}
        line={['No time set', ...timing].join(' · ')}>{null}</Row>
    })}
    {free.length > 0 && (openDetail
      ? <ActivityDeck ideas={free} locked={choosing || disabled}>{proposal}</ActivityDeck>
      : <section aria-labelledby="suggestions">
        <div className="flex flex-wrap items-center justify-between gap-x-3">
          <h2 className="font-display text-title @min-[34rem]:text-panel-title" id="suggestions">Proposed activities</h2>
          <span className="hidden text-meta text-ink-muted @min-[30rem]:inline">Drag to schedule</span>
        </div>
        <div className="mt-3 grid gap-3">
          {free.map(idea => <div key={date + idea.id}>{proposal(idea)}</div>)}
        </div>
      </section>)}
    {selected && selection?.mode === 'pick' && <PickTime at={morning.at} items={morning.items} idea={selected} close={() => setSelection(undefined)} schedule={place} />}
  </>
}
