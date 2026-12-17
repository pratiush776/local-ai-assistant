import { useRef, useState, type FormEvent, type ReactNode } from 'react'
import { reviewLabel, type Fixed, type Intent, type Review } from '../core/day'
import { CloseIcon, PlusIcon } from './Icons'

export const DAY_PRIMARY =
  'min-h-11 cursor-pointer rounded-full bg-ink px-5 text-row font-semibold text-paper disabled:cursor-default disabled:opacity-50'
export const DAY_QUIET =
  'min-h-11 cursor-pointer rounded-full px-3.5 text-row font-semibold hover:text-ink-muted disabled:cursor-default disabled:opacity-50'
export const DAY_PAPER = 'min-w-0 rounded-panel bg-paper p-5 @min-[34rem]:p-7'
const label = 'flex min-w-0 flex-col gap-1.5 text-label text-ink-muted'
const field =
  'min-h-11 w-full min-w-0 rounded-row border border-rule bg-paper px-3 py-2 text-message font-normal text-ink placeholder:text-ink-muted/80'
const grid = 'grid grid-cols-2 gap-3'

// Use the browser's native inputs for typing, validation and time pickers. Stable row keys
// keep each commitment's values with it when another row is removed.
export function DayFields({
  initial, onPrepare, onCancel, children,
}: {
  children: ReactNode
  initial: Intent
  onPrepare: (intent: Intent) => void
  onCancel?: () => void
}) {
  const [rows, setRows] = useState(() => initial.fixed.map((item, id) => ({ ...item, id })))
  const next = useRef(rows.length)
  const last = useRef<HTMLInputElement>(null)

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const value = (key: string) => String(data.get(key) ?? '').trim()
    const fixed = rows.map(({ id }): Fixed => ({
      label: value(`label${id}`), start: value(`start${id}`), end: value(`end${id}`),
    }))
    onPrepare({
      goal: value('goal'), outcome: value('outcome'), first_step: value('first_step'),
      start: value('start'), end: value('end'), minutes: Number(value('minutes')),
      minimum: value('minimum') ? Number(value('minimum')) : null,
      break_minutes: Number(value('break')), buffer_minutes: Number(value('buffer')), fixed,
    })
  }

  return (
    <form className="col-span-full grid min-w-0 items-start gap-6 @min-[48rem]:grid-cols-2 @min-[48rem]:gap-10"
      onSubmit={submit}>
      <div className="flex min-w-0 flex-col gap-4">
        {children}
        <label className={label}>
          Goal
          <input className={field} name="goal" defaultValue={initial.goal} required maxLength={180}
            pattern=".*\S.*" placeholder="What are you working toward?" />
        </label>
        <label className={label}>
          Result for the day
          <input className={field} name="outcome" defaultValue={initial.outcome} required maxLength={180}
            pattern=".*\S.*" placeholder="What would count as progress?" />
        </label>
        <label className={label}>
          First step
          <input className={field} name="first_step" defaultValue={initial.first_step} required maxLength={180}
            pattern=".*\S.*" placeholder="Where will you start?" />
        </label>
      </div>
      <div className={`${DAY_PAPER} flex flex-col gap-4`}>
        <h2 className="font-display text-panel-title">Time for your goal</h2>
        <div className={grid}>
          <label className={label}>
            Start
            <input type="time" className={field} name="start" defaultValue={initial.start} required />
          </label>
          <label className={label}>
            Finish by
            <input type="time" className={field} name="end" defaultValue={initial.end} required />
          </label>
          <label className={label}>
            Work (min)
            <input type="number" className={field} name="minutes" defaultValue={initial.minutes} min={1} max={720} required />
          </label>
          <label className={label}>
            Break (min)
            <input type="number" className={field} name="break" defaultValue={initial.break_minutes} min={0} max={120} required />
          </label>
          <label className={label}>
            End buffer (min)
            <input type="number" className={field} name="buffer" defaultValue={initial.buffer_minutes} min={0} max={180} required />
          </label>
          <label className={label}>
            Minimum (min)
            <input type="number" className={field} name="minimum" defaultValue={initial.minimum ?? ''} min={1} max={720}
              placeholder="Full block" aria-describedby="day-minimum" />
          </label>
        </div>
        <p id="day-minimum" className="-mt-1.5 text-meta text-ink-muted">
          Set a minimum only if a shorter work block would help.
        </p>

        <div className="border-t border-rule pt-1">
          {rows.map((row, index) => (
            <fieldset key={row.id} className="flex flex-col gap-3 border-b border-rule py-3">
              <legend className="sr-only">Fixed commitment {index + 1}</legend>
              <div className="flex items-end gap-1">
                <label className={`${label} flex-1`}>
                  Commitment {index + 1}
                  <input className={field} name={`label${row.id}`} defaultValue={row.label} required maxLength={180}
                    pattern=".*\S.*" ref={index === rows.length - 1 ? last : null} />
                </label>
                <button type="button" className="flex size-11 cursor-pointer items-center justify-center rounded-full hover:bg-tint"
                  aria-label={`Remove commitment ${index + 1}`} onClick={() => setRows(rows.filter(r => r.id !== row.id))}>
                  <CloseIcon />
                </button>
              </div>
              <div className={grid}>
                <label className={label}>
                  From
                  <input className={field} type="time" name={`start${row.id}`} defaultValue={row.start} required />
                </label>
                <label className={label}>
                  Until
                  <input className={field} type="time" name={`end${row.id}`} defaultValue={row.end} required />
                </label>
              </div>
            </fieldset>
          ))}
          {rows.length < 12 && (
            <button type="button" className="flex min-h-11 cursor-pointer items-center gap-2 text-row font-semibold hover:text-ink-muted"
              onClick={() => {
                setRows([...rows, { id: next.current++, label: '', start: '', end: '' }])
                requestAnimationFrame(() => last.current?.focus())
              }}>
              <PlusIcon />
              Add commitment
            </button>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="submit" className={DAY_PRIMARY}>Preview plan</button>
          {onCancel && <button type="button" className={DAY_QUIET} onClick={onCancel}>Cancel</button>}
        </div>
      </div>
    </form>
  )
}

export function CheckIn({
  previous, onReview, onCancel,
}: {
  previous: Review | null
  onReview: (review: Review) => void
  onCancel: () => void
}) {
  const [status, choose] = useState(previous?.status)
  const [step, changeStep] = useState(previous?.next_step ?? '')
  const partial = status === 'partial'

  return (
    <form className={`${DAY_PAPER} flex flex-col gap-5`} onSubmit={event => {
      event.preventDefault()
      if (status) onReview({ status, next_step: status === 'skip' ? null : step.trim() || null })
    }}>
      <fieldset className="grid grid-cols-2 gap-2">
        <legend className="mb-3 font-display text-panel-title">How far did you get?</legend>
        {Object.entries(reviewLabel).map(([key, text]) => (
          <label key={key} className="flex min-h-11 cursor-pointer items-center gap-2 rounded-row border border-rule px-2 text-row has-checked:bg-tint has-checked:font-semibold">
            <input type="radio" className="size-4 shrink-0 accent-ink" name="status" required value={key}
              checked={status === key} onChange={() => {
                choose(key as Review['status'])
                changeStep(key === previous?.status ? previous.next_step ?? '' : '')
              }} />
            {text}
          </label>
        ))}
      </fieldset>
      {status && status !== 'skip' && (
        <label className={label}>
          {partial ? 'Next step for tomorrow' : 'Next step for tomorrow (optional)'}
          <input className={field} value={step} onChange={e => changeStep(e.currentTarget.value)}
            required={partial} pattern=".*\S.*" maxLength={180} placeholder={status === 'done' ? 'Next milestone' : 'Where will you pick up?'} />
        </label>
      )}
      <p className="text-row text-ink-muted" role="status">
        {status === 'skip' ? 'Progress will stay unknown.' :
          status === 'missed' && !step.trim() ? 'Leave the next step blank to offer this step again tomorrow.' :
          'You can use a next step when planning tomorrow. An accepted plan stays in place.'}
      </p>
      <div className="flex flex-wrap gap-2">
        <button className={DAY_PRIMARY} type="submit">Save check-in</button>
        <button className={DAY_QUIET} type="button" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  )
}
