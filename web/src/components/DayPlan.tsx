import { canRecover, clock, localTimes, reviewLabel, span, type Day, type DayAction, type Proposal } from '../core/day'
import { DAY_PAPER, DAY_PRIMARY, DAY_QUIET } from './DayFields'

/** A time marker describes the schedule only. Completion comes from the check-in. */
export function Timeline({ plan, now }: { plan: Proposal; now: string | null }) {
  return (
    <section className={DAY_PAPER} aria-label="Schedule">
      <div className="flex flex-wrap items-baseline justify-between gap-1">
        <h2 className="font-display text-panel-title">Schedule</h2>
        {now && <span className="text-meta text-ink-muted">Mac time · {clock(now)}</span>}
      </div>
      <ol className="mt-5">
        {plan.blocks.map(block => {
          const current = !!now && block.start <= now && now < block.end
          const work = block.kind === 'work'
          const muted = block.kind === 'open' || block.kind === 'break' || block.kind === 'buffer'
          return (
            <li key={block.start} aria-current={current ? 'time' : undefined}
              className="relative ms-1 border-s border-rule pb-5 ps-5 last:border-transparent last:pb-0">
              <span aria-hidden="true" className={`absolute top-1.5 left-0 size-2.5 -translate-x-1/2 rounded-full border ${work ? 'border-ink bg-ink' : 'border-ink-muted bg-paper'}`} />
              <div className="flex flex-wrap items-baseline gap-x-2 text-meta tabular-nums text-ink-muted">
                <span>{span(block)}</span>
                {current && <span className="font-semibold text-ink">· Now</span>}
                {work && <span>· {plan.intent.minutes - plan.remaining} min</span>}
              </div>
              <p className={`mt-0.5 text-message ${work ? 'font-semibold' : muted ? 'text-ink-muted' : ''}`}>
                {block.label}
              </p>
            </li>
          )
        })}
      </ol>
      {plan.due.length > 0 && (
        <div className="mt-5 border-t border-rule pt-4">
          <h3 className="text-row font-semibold">Reminders due</h3>
          <p className="mt-1 text-row tabular-nums">{plan.due.map(clock).join(' · ')}</p>
          <p className="mt-1 text-meta text-ink-muted">These times don’t reserve a block.</p>
        </div>
      )}
      <details className="mt-5 border-t border-rule">
        <summary className="min-h-11 cursor-pointer pt-3 text-row font-semibold">Why this time?</summary>
        <p className="text-row text-ink-muted">{localTimes(plan.reason)}</p>
      </details>
    </section>
  )
}

export function DayPlan({
  day, plan, change, edit, checkIn, tomorrow, clear,
}: {
  day: Day
  plan: Proposal
  change: (action: DayAction) => void
  edit: () => void
  checkIn: () => void
  tomorrow: () => void
  clear: () => void
}) {
  const { accepted, proposal, review } = day
  const today = day.date === day.today
  const stale = proposal ? day.proposal_stale : day.accepted_stale
  const earlier = accepted?.blocks.find(b => b.kind === 'work')
  const { intent } = plan
  const ended = today && day.now >= intent.end
  const started = today && !proposal && earlier && day.now > earlier.start
  const recover = canRecover(day)

  return (
    <>
      <section className="min-w-0 @min-[48rem]:pt-4">
        <p className="text-row font-semibold">{proposal ? 'Proposed plan' : 'Accepted plan'}</p>
        <h1 tabIndex={-1} className="mt-3 font-display text-display text-balance">{intent.outcome}</h1>
        <p className="mt-3 text-row text-ink-muted">{intent.goal}</p>
        <div className="mt-7 border-s-2 border-ink ps-4">
          <h2 className="text-label text-ink-muted">{review && !proposal ? 'Planned first step' : 'First step'}</h2>
          <p className="mt-1 text-body font-medium">{intent.first_step}</p>
        </div>
        {plan.remaining > 0 && (
          <p className="mt-4 text-row font-semibold">
            {plan.remaining} of {intent.minutes} minutes left unscheduled.
          </p>
        )}
        {stale && (
          <p role="status" className="mt-5 text-message font-semibold">
            {proposal ? 'This preview is out of date. Check the times again before accepting.'
              : 'Your commitments may have changed. Preview a revised plan to check the times.'}
          </p>
        )}
        {proposal && accepted && (
          <details className="mt-5 border-y border-rule">
            <summary className="cursor-pointer py-3 text-row font-semibold">
              Current plan{earlier && ` · ${span(earlier)}`}
              <span className="mt-1 block text-row font-normal text-ink-muted">{accepted.intent.outcome}</span>
            </summary>
            {day.accepted_stale && <p className="mb-2 text-row">These times may be out of date.</p>}
            <p className="mb-2 text-row">{accepted.intent.goal}</p>
            <p className="mb-4 text-row">{accepted.intent.first_step}</p>
            <div className="pb-3"><Timeline plan={accepted} now={today && !day.accepted_stale ? day.now : null} /></div>
          </details>
        )}
        {review && (
          <div className="mt-5">
            <h2 className="text-row font-semibold">
              Check-in · {review.status === 'skip' ? 'Skipped' : reviewLabel[review.status]}
            </h2>
            {review.next_step && <p className="mt-1 text-row">Next step · {review.next_step}</p>}
            {review.status === 'skip' && <p className="mt-1 text-row text-ink-muted">Progress is unknown.</p>}
          </div>
        )}
        <div className="mt-6 flex flex-wrap items-center gap-1.5">
          {proposal ? (
            <>
              {stale ? (
                <button className={DAY_PRIMARY} type="button" onClick={() => change({ action: 'prepare', intent })}>Preview again</button>
              ) : (
                <button className={DAY_PRIMARY} type="button" onClick={() => change({ action: 'accept' })}>Accept plan</button>
              )}
              <button className={DAY_QUIET} type="button" onClick={edit}>Edit plan</button>
              <button className={DAY_QUIET} type="button" onClick={() => change({ action: 'dismiss' })}>Dismiss</button>
            </>
          ) : (
            <>
              {recover && (
                <button className={DAY_PRIMARY} type="button" onClick={() => change({ action: 'recover' })}>Replan from now</button>
              )}
              {stale && !today && (
                <button className={DAY_PRIMARY} type="button" onClick={() => change({ action: 'prepare', intent })}>Preview again</button>
              )}
              {review && <button className={recover ? DAY_QUIET : DAY_PRIMARY} type="button" onClick={tomorrow}>Plan tomorrow</button>}
              <button className={today || stale ? DAY_QUIET : DAY_PRIMARY} type="button" onClick={edit}>Edit plan</button>
              {today && (
                <button className={ended && !review ? DAY_PRIMARY : DAY_QUIET} type="button" onClick={checkIn}>
                  {review ? 'Edit check-in' : 'Check in'}
                </button>
              )}
            </>
          )}
        </div>
        {proposal && (
          <p className="mt-3 text-meta text-ink-muted">
            {review && 'Accepting replaces the current plan and clears its check-in. '}
            Only the plan on this Mac changes. Calendar and Reminders stay as they are.
          </p>
        )}
        {!stale && (!review || proposal) && (
          <div className="mt-6">
            <h2 className="text-label">{ended ? 'Your planning window has ended' : started ? 'Need a new time?' : 'Backup'}</h2>
            <p className="mt-1 text-row text-ink-muted">
              {ended ? 'Check in when you’re ready, or edit the plan to choose a later time.'
                : started ? 'Replan to see what fits now. Your current plan stays in place until you accept.'
                  : localTimes(plan.backup)}
            </p>
          </div>
        )}
      </section>
      <Timeline plan={plan} now={today && !stale ? day.now : null} />
      {accepted && (
        <div className="col-span-full border-t border-rule">
          <button type="button" className="min-h-11 cursor-pointer text-chip text-ink-muted hover:text-danger" onClick={clear}>Clear day</button>
        </div>
      )}
    </>
  )
}
