import { useLayoutEffect, useRef, useState, type DragEvent, type RefObject } from 'react'
import { clock, type Activity, type Morning, type MorningItem } from '../core/day'
import { duration, hhmm, timeline, type Segment } from '../core/dayAgenda'
import { appointments, gridDrop, minutesAt, openingLabel, type Appointment } from '../core/hourGrid'
import { reducedMotion } from '../theme/motion'
import { AppIcon, ChevronIcon, RowChevronIcon } from './Icons'

type Props = {
  initialMinute?: number
  pane: RefObject<HTMLElement | null>; morning: Morning; drag?: Activity
  place: (idea: Activity, time: string) => void; open: (item: MorningItem) => void
}
const hours = Array.from({ length: 24 }, (_, hour) => hour * 60)
const offset = (minute: number) => minute / 10 + 'rem'
const stamp = (minute: number) => clock(hhmm(Math.floor(minute))).replace(/:00(?=\s?[AP]M)/i, '')
const gutter = 'absolute end-0 start-[4.75rem] @min-[28rem]:start-[5.75rem]'

// A calendar interval is only an opening now when the current budget
// confirms it. A clear calendar through midnight is not a free-time claim.
function scheduleSummary(segments: Segment[], now: number, free: number | null) {
  const current = segments.filter(s => s.kind !== 'opening' && s.start <= now &&
    (s.end > now || (s.item.kind === 'reminder' && s.start === now)))
  if (current.length > 1) return current.length + ' commitments now'
  const active = current[0]
  if (active && active.kind !== 'opening') {
    if (active.item.kind === 'reminder') return 'Reminder due now'
    const state = active.kind === 'travel' ? 'Travel' : 'In progress'
    return active.end === 1440 ? state : state + ' until ' + stamp(active.end)
  }

  const index = segments.findIndex(s => s.kind === 'opening' && s.start === now)
  const gap = segments[index]
  const stop = segments[index + 1]
  if (gap?.kind === 'opening' && !gap.afterReminder && gap.end < 1440 && stop && stop.kind !== 'opening' && free != null) {
    if (stop.kind === 'travel') return duration(free) + ' before you leave at ' + stamp(stop.start)
    return duration(free) + ' open until ' + stamp(stop.start)
  }
  const next = segments.find(s => s.kind !== 'opening' && s.start > now && s.start < 1440)
  if (next) return (next.kind === 'travel' ? 'Leave at ' : 'Next at ') + stamp(next.start)
  return free == null ? 'No upcoming entries' : 'Nothing else scheduled today'
}

function scrollToMinute(pane: HTMLElement | null, grid: HTMLElement | null, minute: number, behavior: ScrollBehavior) {
  if (!pane || !grid) return
  const scale = grid.clientHeight / 1440
  pane.scrollTo({ top: Math.max(0, (minute - 18) * scale), behavior })
}

function Block({ entry, morning, open }: { entry: Appointment; morning: Morning; open: Props['open'] }) {
  const { start, end, item, top, bottom, column, columns, kind } = entry
  const travel = kind === 'travel'
  const reminder = item.kind === 'reminder'
  const idea = morning.ideas.find(i => i.id === item.idea_id)
  const line = idea ? idea.completed ? 'Completed' : idea.summary : item.update?.location || item.location
  const time = stamp(start)
  const range = reminder ? time : time + ' – ' + stamp(end)
  const compact = bottom - top < 44
  return <li className="absolute z-1 px-0.5" style={{
    top: offset(top), height: offset(bottom - top),
    insetInlineStart: column * 100 / columns + '%', width: 100 / columns + '%',
  }}>
    {travel ?
      <div className="relative flex h-full items-end overflow-hidden px-2 text-meta text-ink-muted @min-[28rem]:px-4">
        <span className="absolute inset-x-0 bottom-0 rounded-t-row bg-ink/5" style={{ height: offset(end - start) }} />
        <span className="relative truncate bg-bone px-1 leading-tight">Leave at {time} · {duration(Math.round(end - start))} travel</span>
      </div> :
      <button type="button" data-appointment={hhmm(Math.floor(start))} onClick={() => open(item)}
        className="@container relative flex h-full w-full cursor-pointer items-start overflow-clip rounded-row border-y-2 border-transparent bg-paper bg-clip-padding text-start pointer-fine:hover:bg-paper/75 focus-visible:-outline-offset-2">
        <span className={'flex w-full min-w-0 items-center gap-2 px-2 @min-[13rem]:px-3 @min-[28rem]:px-4 ' +
          (compact ? 'my-auto' : 'sticky top-0 py-2')}>
          <span className="hidden text-ink-muted @min-[13rem]:inline"><AppIcon app={reminder ? 'reminders' : 'calendar'} /></span>
          <span className="flex min-w-0 flex-1 flex-col gap-x-2 leading-tight @min-[20rem]:flex-row @min-[20rem]:items-center">
            <span className="flex min-w-0 flex-1 flex-col gap-0.5">
              <span className="flex min-w-0 items-baseline gap-2">
                <span className="truncate text-chip font-semibold @min-[16rem]:text-message">{item.title}</span>
                {compact && line && <span className="hidden max-w-1/3 truncate text-meta text-ink-muted @min-[25rem]:inline">{line}</span>}
              </span>
              {!compact && <span className="truncate text-meta text-ink-muted">{range}{line && <> · {line}</>}</span>}
            </span>
            <span className={'truncate text-meta tabular-nums text-ink-muted @min-[20rem]:shrink-0 @min-[20rem]:text-chip ' +
              (compact ? '' : '@max-[20rem]:hidden')}>
              {reminder && <span className="sr-only">Reminder </span>}
              {compact ? range : duration(Math.round(end - start))}
            </span>
          </span>
          <span className="hidden text-ink-muted @min-[24rem]:inline"><RowChevronIcon /></span>
        </span>
      </button>}
  </li>
}

export function HourGrid({ pane, morning, drag, place, open, initialMinute }: Props) {
  const { at, items } = morning
  const now = minutesAt(at.slice(11, 16))
  const segments = timeline(at, items)
  const entries = appointments(segments)
  // Match the brief's treatment of a stale or incomplete opening.
  const current = segments.find(s => s.kind === 'opening' && s.start === now && !s.afterReminder && s.end < 1440)
  const free = current && current.end - current.start !== morning.minutes_free ? null : morning.minutes_free
  const anchor = initialMinute ?? now
  const grid = useRef<HTMLDivElement>(null)
  const marker = useRef<HTMLDivElement>(null)
  const [direction, setDirection] = useState<'up' | 'down'>()
  const pointer = useRef<number | null>(null)
  const [preview, setPreview] = useState<ReturnType<typeof gridDrop>>()

  useLayoutEffect(() => {
    scrollToMinute(pane.current, grid.current, anchor, 'instant')
  }, [anchor, pane])

  useLayoutEffect(() => {
    const view = pane.current
    const hours = grid.current
    const line = marker.current
    if (!view || !hours || !line) return

    // Measure against the schedule itself. A single scroll can cross the
    // entire pane without the current-time line ever being visible.
    const measure = () => {
      const { top, bottom } = view.getBoundingClientRect()
      const y = line.getBoundingClientRect().top
      setDirection(y < top ? 'up' : y >= bottom ? 'down' : undefined)
    }
    measure()
    const resize = new ResizeObserver(measure)
    resize.observe(view)
    resize.observe(hours)
    view.addEventListener('scroll', measure, { passive: true })
    return () => {
      resize.disconnect()
      view.removeEventListener('scroll', measure)
    }
  }, [now, pane])

  useLayoutEffect(() => {
    if (!drag) return
    // Escape can end a drag without a drop or leave event on the grid.
    document.addEventListener('dragend', clear, true)
    return () => document.removeEventListener('dragend', clear, true)
  }, [drag])

  function clear() {
    pointer.current = null
    setPreview(undefined)
  }
  function locate(y: number) {
    if (!drag || !grid.current) return
    const rect = grid.current.getBoundingClientRect()
    const minute = (y - rect.top) * 1440 / rect.height
    if (minute < 0 || minute >= 1440) return clear()
    const slot = gridDrop(at, items, minute, drag.minutes, drag.expires_at)
    setPreview(prev => prev?.start === slot.start && prev.error === slot.error ? prev : slot)
    return slot
  }
  function hover(e: DragEvent<HTMLElement>) {
    if (!drag) return
    e.preventDefault()
    pointer.current = e.clientY
    const slot = locate(e.clientY)
    e.dataTransfer.dropEffect = slot && !slot.error ? 'move' : 'none'
    return slot
  }

  return <div className="grid min-h-52 min-w-0 flex-1 grid-rows-[auto_minmax(0,1fr)] gap-1.5">
    <div className="flex min-w-0 flex-wrap items-baseline gap-x-3">
      <h2 id="schedule" className="font-display text-title @min-[34rem]:text-panel-title">Schedule</h2>
      <p className="text-chip text-pretty text-ink-muted">{scheduleSummary(segments, now, free)}</p>
    </div>
    {direction && !drag && <button type="button" aria-controls="day-hours" title={'Jump ' + direction + ' to the current time'}
      className={'z-10 col-start-1 row-start-2 flex min-h-11 w-[4.75rem] cursor-pointer items-center justify-center justify-self-start rounded-full text-chip font-semibold @min-[28rem]:w-[5.75rem] ' +
        (direction === 'up' ? 'self-start' : 'self-end')}
      onClick={() => {
        pane.current?.focus({ preventScroll: true })
        scrollToMinute(pane.current, grid.current, now, reducedMotion() ? 'instant' : 'smooth')
      }}>
      <span className="flex items-center gap-1 rounded-full bg-paper px-2 py-1.5 shadow-sm ring-1 ring-ink/10 hover:ring-ink/25">
        <span className={direction === 'up' ? 'rotate-180' : ''}><ChevronIcon /></span>Now
      </span>
    </button>}
    <section id="day-hours" ref={pane} data-day-timeline aria-labelledby="schedule" tabIndex={0}
      className="@container col-start-1 row-start-2 min-h-0 min-w-0 overflow-y-auto overscroll-contain pe-1 focus-visible:-outline-offset-2"
      onDragOver={hover} onDragLeave={e => {
        if (!(e.relatedTarget instanceof Node && e.currentTarget.contains(e.relatedTarget))) clear()
      }} onScroll={() => {
        if (pointer.current != null && drag) locate(pointer.current)
      }} onDrop={e => {
        const slot = hover(e)
        clear()
        if (slot && !slot.error && drag) place(drag, hhmm(slot.start))
      }}>
      <div className="pb-12 pt-4">
        <div ref={grid} className="relative h-[144rem]">
          {hours.map(min => <div key={min} data-hour={hhmm(min)} aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 h-24 text-meta leading-tight tabular-nums text-ink-muted" style={{ top: offset(min) }}>
            <span className={gutter + ' border-t border-ink/10'} />
            <span className={'absolute w-[4.125rem] -translate-y-1/2 text-end @min-[28rem]:w-[4.875rem] ' + (Math.abs(min - now) < 10 ? 'sr-only' : '')}>
              {stamp(min)}
            </span>
          </div>)}
          <div className={gutter + ' bottom-0 border-t border-ink/10'} aria-hidden="true" />
          <div className={gutter + ' inset-y-0'}>
            {segments.map(s => {
              if (s.kind !== 'opening') return null
              const label = (s.start > now || s.afterReminder) && free != null && openingLabel(s, entries)
              return <div key={s.start} data-slot={hhmm(s.start)} className="pointer-events-none absolute inset-x-0"
                style={{ top: offset(s.start), height: offset(s.end - s.start) }}>
                {label && <span className="absolute inset-x-2 flex -translate-y-1/2 items-baseline justify-between gap-1 text-meta leading-tight text-ink-muted @min-[28rem]:inset-x-4"
                  style={{ top: offset(label.center - s.start) }}>
                  <span className="bg-bone font-medium">{duration(label.end - label.start)} open</span>
                  <span className="bg-bone tabular-nums @max-[22rem]:sr-only">{stamp(label.start)} – {stamp(label.end)}</span>
                </span>}
              </div>
            })}
            <ol className="absolute inset-0">
              {entries.map((entry, index) =>
                <Block key={entry.kind + (entry.item.item_id ?? index)} entry={entry} morning={morning} open={open} />)}
            </ol>
          </div>
          <div ref={marker} className="pointer-events-none absolute inset-x-0 flex items-center" style={{ top: offset(now) }}>
            <span className="absolute w-[4.125rem] rounded bg-bone text-end text-meta leading-tight font-semibold tabular-nums @min-[28rem]:w-[4.875rem]">
              <span className="sr-only">Now </span>{clock(hhmm(now))}
            </span>
            <div className={gutter + ' flex items-center border-t border-amber'}>
              <span className="absolute -start-1 size-2 rounded-full bg-amber" />
            </div>
          </div>
          {drag && preview && <div data-preview={hhmm(preview.start)}
            className={gutter + ' pointer-events-none z-10 flex min-h-10 items-start gap-2 rounded-row bg-paper px-3 py-2 text-chip shadow-sm ring-1 ' +
              (preview.error ? 'text-danger ring-danger' : 'ring-ink-muted')}
            style={{ top: offset(preview.start), height: offset(drag.minutes) }}>
            <span className="shrink-0 font-semibold tabular-nums">{stamp(preview.start)}</span>
            <span className="truncate">{preview.error ?? drag.title + ' · ' + duration(drag.minutes)}</span>
          </div>}
        </div>
      </div>
    </section>
  </div>
}
