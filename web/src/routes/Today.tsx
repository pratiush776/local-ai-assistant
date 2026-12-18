import { useEffect, useRef, useState, type RefObject } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckIn, DAY_PAPER, DAY_PRIMARY, DAY_QUIET, DayFields } from '../components/DayFields'
import { DayPlan } from '../components/DayPlan'
import { DayIsland } from '../components/DayIsland'
import { resetPrompts, receiptFor, type DayReceipt } from '../components/dayNotices'
import { MorningView } from '../components/MorningView'
import { TodayIcon } from '../components/Icons'
import { ApiError } from '../core/api'
import { blankIntent, dateName, dayChange, type Day, type DayAction, type DayChange, type Morning, type MorningAction } from '../core/day'
import type { Screen } from '../core/types'
import { statusQuery, syncDemoClock, useServices } from '../services'

function explanation(error: unknown) {
  if (!(error instanceof ApiError)) return null
  if (error.detail) return error.detail
  if (error.status === 409) return 'This day changed. Review the latest version before trying again.'
  if (error.status === 422) return 'Check that each end time follows its start and the minimum fits the work block.'
  return null
}

type Mode = 'view' | 'edit' | 'fresh' | 'review' | 'clear'

export function Today({ screen }: { screen: RefObject<(() => Screen | null) | null> }) {
  const { api, privateSession } = useServices()
  const { data: pressure } = useQuery({
    queryKey: ['storage', 'pressure'],
    queryFn: ({ signal }) => api.storage.pressure(signal),
    enabled: !privateSession,
    staleTime: 60_000,
    refetchInterval: 5 * 60_000,
    retry: false,
  })
  const sample = useQuery(statusQuery(api)).data?.demo_at
  const client = useQueryClient()
  const [offset, setOffset] = useState<0 | 1>(0)
  const [planning, setPlanning] = useState(false)
  const [mode, setMode] = useState<Mode>('view')
  const [issue, setIssue] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [receipt, setReceipt] = useState<DayReceipt | null>(null)
  const [version, setVersion] = useState(0)
  const saving = useRef(false)
  const retry = useRef<DayChange | null>(null)
  const pane = useRef<HTMLDivElement>(null)
  const queryKey = planning ? ['day', offset, 'plan'] : ['day', offset]
  const { data: day, error, refetch, isFetching } = useQuery({
    queryKey,
    queryFn: ({ signal }) => api.day(offset, signal, !planning && offset === 0),
    refetchInterval: 30_000,
    retry: false,
    gcTime: 0,
  })

  // Recheck on returning to the window even if the page stayed visible.
  useEffect(() => {
    const refresh = () => { if (!saving.current) void refetch({ cancelRefetch: false }) }
    window.addEventListener('focus', refresh)
    return () => window.removeEventListener('focus', refresh)
  }, [refetch])

  function show(next: Mode, message: string | null = null) {
    setMode(next)
    setIssue(message)
    requestAnimationFrame(() => {
      const box = pane.current
      if (!box) return
      box.scrollTop = 0
      box.querySelector<HTMLElement>('[role="alert"], h1')?.focus({ preventScroll: true })
    })
  }

  function open(which: 0 | 1, message: string | null = null) {
    setOffset(which)
    setVersion(v => v + 1)
    retry.current = null
    show('view', message)
  }

  function togglePlanner() {
    setPlanning(!planning)
    setReceipt(null)
    open(0)
  }

  const morning = !planning && offset === 0 ? day?.morning : null
  const at = morning?.at
  const date = at?.slice(0, 10)
  const previousTime = useRef(at)
  useEffect(() => {
    if (!morning?.live && previousTime.current && at && previousTime.current !== at) void syncDemoClock(client, at)
    previousTime.current = at
  }, [client, at, morning?.live])

  async function change(action: DayAction | MorningAction, recover?: (current?: Morning | null) => boolean) {
    if (!day || saving.current || error) return
    saving.current = true
    setBusy(true)
    setReceipt(null)
    setIssue(null)
    try {
      await client.cancelQueries({ queryKey })
      if (typeof action !== 'string' && action.action === 'project') {
        await api.preparation.project(action.key, action.done, action.next_step)
        void client.invalidateQueries({ queryKey: ['preparation'] })
        const result = await refetch()
        if (result.data?.morning) setReceipt(receiptFor(action, result.data.morning))
        return
      }
      if (typeof action === 'string' || 'idea_id' in action || 'finding_id' in action || 'item_id' in action) {
        if (!morning) return
        const result = await api.changeMorning(morning.revision, action, morning.live)
        // A focus refresh or poll can overlap the POST, including in another visit to Today.
        await client.cancelQueries({ queryKey })
        client.setQueryData<Day>(queryKey, current =>
          current?.morning && result.morning && current.morning.revision > result.morning.revision
            ? current : result)
        if (result.morning) setReceipt(receiptFor(action, result.morning))
        if (action === 'reset' && result.morning) {
          // Replaying the demo explicitly opts in to the example again.
          resetPrompts(result.morning)
          setVersion(v => v + 1)
        }
        if (typeof action !== 'string' && (action.action === 'place' || action.action === 'remove' || action.action === 'edit_item')) {
          void client.invalidateQueries({ queryKey: ['items', 'calendar'] })
          if (action.action === 'edit_item') void client.invalidateQueries({ queryKey: ['items', 'reminders'] })
        }
        // Preserve focus, scroll and all mounted rows on refresh or a calendar change.
        if (action === 'start' || action === 'resume' || action === 'reset' || action === 'next_day' ||
            action === 'pause' || (action === 'next' && result.morning?.phase === 'done')) show('view')
        return
      }
      const request = dayChange(day, action, retry.current)
      retry.current = request
      const result = await api.changeDay(request)
      const which = result.date === result.today ? 0 : 1
      await client.cancelQueries({ queryKey: ['day'] })
      client.setQueryData(planning ? ['day', which, 'plan'] : ['day', which], result)
      open(which)
    } catch (failure) {
      const conflict = failure instanceof ApiError && failure.status === 409
      if (conflict) await refetch()
      if (recover?.(client.getQueryData<Day>(queryKey)?.morning)) return
      if (conflict) {
        if (morning) show('view', explanation(failure))
        else open(offset, explanation(failure))
      } else {
        show(mode, explanation(failure) ?? 'Couldn’t verify the change. Try again to check the result.')
      }
    } finally {
      saving.current = false
      setBusy(false)
    }
  }

  const failure = error ? explanation(error) ?? 'Couldn’t load this day.' : issue
  const practical = morning?.practical && morning.phase !== 'active'
  const width = !morning ? 'max-w-[56rem]' : practical ? 'max-w-column' : 'max-w-measure'
  const content = (
    <div ref={pane} data-day-scroll className="min-h-0 flex-1 overflow-y-auto px-side wide:pt-3 [@media(max-height:44rem)]:pt-0">
      <div className={`@container mx-auto w-full wrap-anywhere ${width} ${practical ? 'h-full pb-2' : 'pb-12'}`}>
        {!morning && (day || error) && <div className="mb-6 flex flex-wrap items-center justify-between gap-x-3 gap-y-2 @min-[48rem]:mb-10">
          <div className="flex gap-1 rounded-full bg-paper p-1" role="group" aria-label="Choose a day">
            {(['Today', 'Tomorrow'] as const).map((name, index) => (
              <button key={name} type="button" disabled={busy} aria-pressed={offset === index}
                className={`${DAY_QUIET} px-5 aria-pressed:bg-tint`}
                onClick={() => { if (offset !== index) open(index === 0 ? 0 : 1) }}>
                {name}
              </button>
            ))}
          </div>
          {day && <time dateTime={day.date} className="text-status text-ink-muted">{dateName(day.date)}</time>}
        </div>}
        {failure && (
          <div role="alert" tabIndex={-1} className="mb-5 flex flex-wrap items-center gap-3 rounded-row bg-paper px-4 py-3 text-message">
            {failure}
            {error && <button type="button" className={DAY_QUIET} disabled={isFetching}
              onClick={() => { setIssue(null); void refetch() }}>Try again</button>}
          </div>
        )}
        <div role="status" className={busy && !morning ? 'mb-4 text-row text-ink-muted' : 'sr-only'}>
          {busy ? morning ? 'Updating…' : 'Checking the plan…' : ''}
        </div>
        {!day && !error && <p role="status">Opening your day…</p>}
        {morning ? !error && (
          <MorningView morning={morning} disabled={busy} change={change}
            stalePlan={day?.accepted_stale && day.review?.status !== 'done'}
            openPlanner={morning.live || (sample && morning.practical) ? togglePlanner : undefined}
            lowSpace={!privateSession && pressure?.low_space ? pressure.free_bytes : undefined} />
        ) : day && (
          <DayView key={`${offset}-${version}`} day={day} disabled={busy || !!error}
            mode={mode} show={show} change={change} tomorrow={() => open(1)} latest={() => open(offset)} />
        )}
      </div>
    </div>
  )
  return (
    <DayIsland key={date ? date + '/' + version : 'planner'}
      planner={planning && <button type="button" disabled={busy} onClick={togglePlanner}
        className="flex min-h-11 min-w-11 cursor-pointer items-center justify-center gap-1.5 rounded-full bg-paper px-2 text-chip font-semibold text-ink-muted hover:text-ink sm:px-3.5">
        <TodayIcon />Back to Today
      </button>}
      screenRef={screen} morning={morning} receipt={receipt} unavailable={!!error} disabled={busy} change={change}>
      {content}
    </DayIsland>
  )
}

function DayView({
  day, disabled, mode, show, change, tomorrow, latest,
}: {
  day: Day
  disabled: boolean
  mode: Mode
  show: (mode: Mode) => void
  change: (action: DayAction) => void
  tomorrow: () => void
  latest: () => void
}) {
  // Polling can refresh the time or mark a preview stale. Never replace a decision
  // under the pointer or submit an old form against a newer day or revision.
  const [opened] = useState(day)
  const changed = day.revision !== opened.revision || day.date !== opened.date
  if (changed) {
    return (
      <div className={DAY_PAPER}>
        <p role="status" className="text-message">
          {day.date !== opened.date ? 'A new day has started.' : 'This day changed in another window.'}
          {' '}Review the latest plan before making changes.
        </p>
        <button className={`${DAY_PRIMARY} mt-4`} type="button" disabled={disabled} onClick={latest}>Show latest</button>
      </div>
    )
  }

  const plan = day.proposal ?? day.accepted
  const cancel = () => show('view')
  const editing = mode === 'edit' || mode === 'fresh' || (!plan && !day.seed)
  const next = day.seed
  const today = day.date === day.today
  const heading = 'mt-2 font-display text-display text-balance'
  return (
    <fieldset disabled={disabled} className="grid min-w-0 items-start gap-6 @min-[48rem]:grid-cols-2 @min-[48rem]:gap-10">
      {editing ? (
        <DayFields initial={mode === 'fresh' ? blankIntent(day) : plan?.intent ?? next ?? blankIntent(day)}
          onPrepare={intent => change({ action: 'prepare', intent, from_seed: !!next && mode === 'edit' })}
          onCancel={plan || next ? cancel : undefined}>
          <div className="mb-1">
            <h1 tabIndex={-1} className={heading}>{plan ? 'Adjust your plan' : today ? 'What matters today?' : 'What matters tomorrow?'}</h1>
            <p className="mt-4 max-w-measure text-body text-ink-muted">
              Pick one result and a stretch of time. Splash checks your local calendar and timed reminders before you decide.
            </p>
            {plan && <p className="mt-4 text-row">You’ll review the changes before accepting.</p>}
            {today && day.now >= '23:00' && <button type="button" className={`${DAY_QUIET} mt-3 bg-paper`} onClick={tomorrow}>Plan tomorrow</button>}
          </div>
        </DayFields>
      ) : mode === 'clear' ? (
        <div className={`${DAY_PAPER} col-span-full`}>
          <h1 tabIndex={-1} className="font-display text-panel-title">Clear {dateName(day.date)}?</h1>
          <p className="mt-3 text-message">
            This removes the plan, any preview and its check-in. Calendar and Reminders stay as they are.
          </p>
          <div className="mt-5 flex flex-wrap gap-2">
            <button type="button" className={`${DAY_QUIET} bg-danger text-on-danger hover:text-on-danger`} onClick={() => change({ action: 'clear' })}>Yes, clear day</button>
            <button type="button" className={DAY_QUIET} onClick={cancel}>Cancel</button>
          </div>
        </div>
      ) : mode === 'review' && day.accepted ? (
        <>
          <div>
            <p className="text-row font-semibold">Today’s result</p>
            <h1 tabIndex={-1} className={heading}>{day.accepted.intent.outcome}</h1>
          </div>
          <CheckIn previous={day.review} onReview={review => change({ action: 'review', review })} onCancel={cancel} />
        </>
      ) : plan ? (
        <DayPlan day={day} plan={plan} change={change} edit={() => show('edit')}
          checkIn={() => show('review')} tomorrow={tomorrow} clear={() => show('clear')} />
      ) : next && (
        <>
          <div>
            <p className="text-row font-semibold">{today ? 'From yesterday’s check-in' : 'From today’s check-in'}</p>
            <h1 tabIndex={-1} className={heading}>{next.outcome}</h1>
            <p className="mt-3 text-row text-ink-muted">{next.goal}</p>
          </div>
          <div className={DAY_PAPER}>
            <h2 className="font-display text-panel-title">Pick up where you left off?</h2>
            {next.first_step !== next.outcome && <p className="mt-3 text-message">{next.first_step}</p>}
            <p className="mt-3 text-row text-ink-muted">You can change the step or its timing before you preview the plan.</p>
            <div className="mt-5 flex flex-wrap gap-2">
              <button className={DAY_PRIMARY} type="button" onClick={() => show('edit')}>Use this goal</button>
              <button className={DAY_QUIET} type="button" onClick={() => show('fresh')}>Start fresh</button>
            </div>
          </div>
        </>
      )}
    </fieldset>
  )
}
