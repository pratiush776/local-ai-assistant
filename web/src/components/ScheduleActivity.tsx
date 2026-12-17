import { useState } from 'react'
import { clock, type Activity, type Morning, type MorningAction, type MorningItem } from '../core/day'
import { deadline, hhmm } from '../core/dayAgenda'
import { conflict, minutesAt } from '../core/hourGrid'
import { DayPanel } from './DayIsland'
import { DAY_PRIMARY, DAY_QUIET } from './DayFields'

const field = 'min-h-11 w-full min-w-0 rounded-row border border-rule bg-tint px-3 text-message font-normal scheme-dark'
const label = 'grid min-w-0 gap-1.5 text-row font-semibold'

type Fields = {
  at: string; items: MorningItem[]; idea?: Activity; item?: MorningItem
  save: (time: string, minutes: number | undefined, title: string) => void; cancel: () => void
}

function ScheduleFields({ at, items, idea, item, save, cancel }: Fields) {
  const reminder = item?.kind === 'reminder'
  const initial = item?.start.slice(11, 16) ?? idea?.slots[0] ?? ''
  const [time, setTime] = useState(initial)
  const [title, setTitle] = useState(item?.title ?? '')
  const length = item?.end ? deadline(at, item.end) - minutesAt(initial) : idea?.minutes
  const [duration, setDuration] = useState(String(length ?? ''))
  const minutes = reminder ? undefined : Number(duration)
  const start = minutesAt(time)
  const latest = reminder ? 1439 : Math.max(0, deadline(at, idea?.expires_at) - (Number.isInteger(minutes) ? minutes || 1 : 1))
  const travel = item?.leave_at ? minutesAt(initial) - minutesAt(item.leave_at.slice(11, 16)) : 0
  const others = items.filter(other => other !== item)
  function problem() {
    if (!time || reminder || !minutes || !Number.isInteger(minutes)) return
    if (travel && conflict(at, others, start - travel, travel)) return 'Leave enough time to travel before this event.'
    return conflict(at, others, start, minutes, idea?.expires_at)
  }
  const issue = problem()
  return <form className="grid min-w-0 basis-full gap-3" onSubmit={e => {
    e.preventDefault()
    if (!issue) save(time, minutes, title.trim())
  }}>
    {item && <label className={label}>
      Title
      <input type="text" required maxLength={180} value={title} onChange={e => setTitle(e.target.value)} className={field} />
    </label>}
    <div className="flex flex-wrap gap-3">
      <label className={label + ' flex-[1_1_8rem]'}>
        Start time
        <input type="time" required min={item ? '00:00' : at.slice(11, 16)} max={hhmm(latest)}
          value={time} onChange={e => setTime(e.target.value)} className={field} />
      </label>
      {!reminder && <label className={label + ' flex-[1_1_7rem]'}>
        Duration (min)
        <input type="number" inputMode="numeric" min={1} max={1440} required value={duration}
          onChange={e => setDuration(e.target.value)} className={field} />
      </label>}
    </div>
    {!item && !!idea?.slots.length && <div className="flex flex-wrap gap-2">
      {idea.slots.map(s => <button key={s} type="button" aria-pressed={s === time}
        className="min-h-11 cursor-pointer rounded-row bg-tint px-3 text-chip tabular-nums aria-pressed:ring-1 aria-pressed:ring-ink"
        onClick={() => setTime(s)}>{clock(s)}</button>)}
    </div>}
    <div className="flex flex-wrap items-center gap-2">
      <p role="status" className={'me-auto text-row ' + (issue ? 'text-danger' : 'text-ink-muted')}>
        {issue ?? (time && minutes && minutes > 0 && minutes <= 1440 && Number.isInteger(minutes) ? 'Ends at ' + clock(hhmm(start + minutes)) : '')}
      </p>
      <button type="button" className={DAY_QUIET} onClick={cancel}>Cancel</button>
      <button type="submit" className={DAY_PRIMARY} disabled={!!issue || (!!item && !title.trim())}>
        {item ? 'Save changes' : 'Add to calendar'}
      </button>
    </div>
  </form>
}

type Props = {
  at: string; items?: MorningItem[]; idea: Activity
  schedule: (idea: Activity, time: string, minutes: number) => void
}

export function PickTime({ at, items = [], idea, close, schedule }: Props & { close: () => void }) {
  return (
    <DayPanel label="Add to calendar" title={idea.title} close={close}>
      <ScheduleFields at={at} items={items} idea={idea} cancel={close}
        save={(time, minutes) => { schedule(idea, time, minutes ?? idea.minutes); close() }} />
    </DayPanel>
  )
}

export function EditScheduleItem({ item, morning, change, cancel }: {
  item: MorningItem; morning: Morning; change: (action: MorningAction) => void; cancel: () => void
}) {
  const id = item.item_id
  if (!id) return null
  return <ScheduleFields at={morning.at} items={morning.items} item={item} cancel={cancel}
    idea={morning.ideas.find(i => i.id === item.idea_id)}
    save={(time, minutes, title) => change({ action: 'edit_item', item_id: id, time, title, minutes })} />
}
