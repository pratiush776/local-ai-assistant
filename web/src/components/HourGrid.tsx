import { useLayoutEffect, useRef, useState, type DragEvent, type RefObject } from 'react'
import { clock, type Activity, type Morning, type MorningItem } from '../core/day'
import { duration, hhmm, timeline } from '../core/dayAgenda'
import { appointments, gridDrop, minutesAt, type Appointment } from '../core/hourGrid'

type Props = {
  pane: RefObject<HTMLElement | null>; morning: Morning; drag?: Activity
  place: (idea: Activity, time: string) => void; open: (item: MorningItem) => void
}
const hours = Array.from({ length: 24 }, (_, hour) => hour * 60)
const offset = (minute: number) => minute / 10 + 'rem'
const stamp = (minute: number) => clock(hhmm(Math.floor(minute))).replace(/:00(?=\s?[AP]M)/i, '')
const gutter = 'absolute end-0 start-[4.75rem] @min-[28rem]:start-[5.75rem]'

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
        className={'@container relative flex h-full w-full cursor-pointer items-start overflow-hidden rounded-row border-y-2 border-transparent bg-clip-padding text-start focus-visible:-outline-offset-2 ' +
          (reminder ? 'bg-ink/5 hover:bg-ink/10' : 'bg-paper hover:bg-paper/75')}>
        {!reminder && <span aria-hidden="true" style={{ height: (end - start) * 100 / (bottom - top) + '%' }}
          className="absolute start-0 top-0 w-1 min-h-1 rounded-full bg-ink-muted/45" />}
        <span className={'flex w-full min-w-0 items-center gap-2 px-2 @min-[13rem]:px-3 @min-[28rem]:px-4 ' +
          (compact ? 'my-auto' : 'py-2')}>
          <span className="flex min-w-0 flex-1 flex-col gap-0.5">
            <span className="truncate text-chip leading-tight font-semibold @min-[16rem]:text-message">{item.title}</span>
            {compact
              ? <span className="truncate text-meta leading-tight text-ink-muted @min-[16rem]:hidden">{reminder ? 'Reminder' : duration(Math.round(end - start))}</span>
              : <span className="truncate text-meta text-ink-muted">{line && <>{line} · </>}{range}</span>}
          </span>
          <span className="shrink-0 text-meta tabular-nums text-ink-muted @min-[20rem]:text-row @max-[16rem]:sr-only">
            {reminder ? 'Reminder · ' + time : compact ? range : duration(Math.round(end - start))}
          </span>
        </span>
      </button>}
  </li>
}

export function HourGrid({ pane, morning, drag, place, open }: Props) {
  const { at, items } = morning
  const now = minutesAt(at.slice(11, 16))
  const segments = timeline(at, items)
  const grid = useRef<HTMLDivElement>(null)
  const pointer = useRef<number | null>(null)
  const [preview, setPreview] = useState<ReturnType<typeof gridDrop>>()

  useLayoutEffect(() => {
    const list = pane.current
    if (list && grid.current) {
      const scale = grid.current.clientHeight / 1440
      list.scrollTo({ top: Math.max(0, (now - 18) * scale) })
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

  return <section ref={pane} data-day-timeline aria-labelledby="schedule" tabIndex={0}
    className="@container min-h-44 min-w-0 flex-1 overflow-y-auto overscroll-contain pe-1 focus-visible:-outline-offset-2"
    onDragOver={hover} onDragLeave={e => {
      if (!(e.relatedTarget instanceof Node && e.currentTarget.contains(e.relatedTarget))) clear()
    }} onScroll={() => {
      if (pointer.current != null && drag) locate(pointer.current)
    }} onDrop={e => {
      const slot = hover(e)
      clear()
      if (slot && !slot.error && drag) place(drag, hhmm(slot.start))
    }}>
    <h2 id="schedule" className="sr-only">Schedule</h2>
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
          {segments.map(s => s.kind === 'opening' ?
            <div key={s.start} data-slot={hhmm(s.start)} className="pointer-events-none absolute inset-x-0"
              style={{ top: offset(s.start), height: offset(s.end - s.start) }} /> : null)}
          <ol className="absolute inset-0">
            {appointments(segments).map((entry, index) =>
              <Block key={entry.kind + (entry.item.item_id ?? index)} entry={entry} morning={morning} open={open} />)}
          </ol>
        </div>
        <div className="pointer-events-none absolute inset-x-0 flex items-center" style={{ top: offset(now) }}>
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
}
