import { clock, dateName, type Exercise, type Finding, type Morning, type MorningAction } from '../core/day'
import { greeting } from '../core/time'
import { DAY_PAPER, DAY_PRIMARY, DAY_QUIET } from './DayFields'
import { ChevronIcon, RetryIcon, RowChevronIcon, TodayIcon } from './Icons'
import { DayAgenda } from './DayAgenda'
import { DemoDock } from './DemoDock'
import { PracticalDay } from './PracticalDay'
import { EvidenceComparison } from './EvidenceComparison'
import { EvidenceDate, FindingSources } from './FindingSources'
import { useDayIsland } from './dayNotices'

type Change = (action: MorningAction) => void
const disclosure = 'flex min-h-11 w-fit cursor-pointer items-center gap-2 text-row font-semibold hover:text-ink-muted [&::-webkit-details-marker]:hidden'
const actions = 'mt-3 flex flex-wrap items-center gap-2'
const weekday = new Intl.DateTimeFormat(undefined, { timeZone: 'UTC', weekday: 'long' })

// Only the start time is part of the collapsed row. Keep the local clock convention.
function Time({ at }: { at: string }) {
  const value = clock(at.slice(11, 16))
  return <time dateTime={at}>{value.replace(/:00(?=\s?[AP]M)/i, '')}</time>
}

function Research({ finding, change }: { finding: Finding; change: Change }) {
  const research = finding.research
  if (!research) return null
  return (
    <details className="group/research text-row">
      <summary className={disclosure}>
        What I checked <span className="group-open/research:rotate-180"><ChevronIcon /></span>
      </summary>
      <div className="border-s-2 border-rule ps-4">
        <p className="text-meta text-ink-muted">Checked <EvidenceDate date={research.checked_on} /></p>
        <p className="mt-2">{research.why}</p>
        <p className="mt-2">{research.check}</p>
        {research.decision === 'confirmed' && research.next_step && (
          <p className="mt-3"><strong className="block font-semibold">One way to start</strong>{research.next_step}</p>
        )}
        <FindingSources sources={finding.sources} />
        <button type="button" className="min-h-11 cursor-pointer text-meta font-semibold text-ink-muted hover:text-ink disabled:cursor-default"
          onClick={() => change({ action: 'dismiss_finding', finding_id: finding.id, version: finding.version })}>
          Dismiss this finding
        </button>
      </div>
    </details>
  )
}

function Brief({ morning, change }: { morning: Morning; change: Change }) {
  const { ask } = useDayIsland()
  if (!morning.findings) return <SimpleBrief morning={morning} />
  const status = morning.night_status
  const missing = !morning.mail_available
  const fresh = morning.findings.filter(item => item.initiative ? item.initiative.surface === 'brief' : !item.carried)
  const saved = morning.findings.filter(item => item.initiative ? item.initiative.surface === 'context' : item.carried)
  const bullets = (items: typeof fresh) => (
    <ul className="mt-2 grid list-disc gap-1.5 ps-5 text-message marker:text-ink-muted">
      {items.map(item => (
        <li key={item.id}>
          {item.summary}{' '}
          {item.initiative?.question && <span className="block">{item.initiative.question}{' '}
            <button type="button" className="cursor-pointer text-row font-semibold underline decoration-rule underline-offset-4"
              onClick={() => ask(item)}>Reply</button>
          </span>}
          {!item.initiative?.question &&
          <button type="button" onClick={() => ask(item)} aria-label={'Ask Splash about ' + item.summary}
            className="cursor-pointer rounded-chip text-meta font-semibold text-ink-muted underline decoration-rule underline-offset-4 hover:text-ink">
            Ask Splash
          </button>}
          {item.comparison
            ? <EvidenceComparison key={item.version} finding={item} change={change} />
            : <Research key={item.version} finding={item} change={change} />}
        </li>
      ))}
    </ul>
  )
  const label = morning.at.slice(11, 16) < '12:00' ? 'Morning brief' : 'Day brief'
  return (
    <section className="mt-5" aria-label={label}>
      <h2 className="font-display text-title">{label}</h2>
      {status === 'missed' && <p className="mt-2 text-row">I missed last night’s check. Here’s what I can still verify.</p>}
      {status === 'partial' && <p className="mt-2 text-row">I couldn’t finish every check. Here’s what I verified.</p>}
      {missing && <p className="mt-2 text-row">Mail is unavailable. I couldn’t check for changes.</p>}
      {fresh.some(item => item.comparison) && fresh.length > 2 ? <>
        {bullets(fresh.filter(item => item.comparison || item.kind === 'update'))}
        <details className="mt-1">
          <summary className="w-fit cursor-pointer py-2 text-row font-semibold">More from overnight</summary>
          {bullets(fresh.filter(item => !item.comparison && item.kind !== 'update'))}
        </details>
      </> : fresh.length ? bullets(fresh) : status === 'ready' && (
        <p className="mt-2 text-row text-ink-muted">No new findings to share.</p>
      )}
      {saved.length > 0 && <details key={morning.at.slice(0, 10)} className="mt-1">
        <summary className="w-fit cursor-pointer py-2 text-row font-semibold">{saved.some(f => f.initiative) ? 'More to explore' : 'From earlier this week'} ({saved.length})</summary>
        {bullets(saved)}
      </details>}
    </section>
  )
}

function SimpleBrief({ morning }: { morning: Morning }) {
  const updated = morning.items.find(i => i.update)
  const upcoming = morning.items.find(i => i.kind === 'upcoming')
  const prepared = morning.exercise
  const extras = morning.ideas.filter(i => i.id !== 'bridge' && !i.completed && !i.scheduled_at).length
  const day = upcoming && weekday.format(new Date(upcoming.start.slice(0, 10) + 'T00:00:00Z'))
  return (
    <details className="group/brief mt-3">
      <summary className="cursor-pointer list-none [&::-webkit-details-marker]:hidden">
        <span className="flex items-center gap-2 text-row font-semibold">
          Morning brief <span className="group-open/brief:rotate-180"><ChevronIcon /></span>
        </span>
        <span className="mt-1 block text-message text-ink-muted">
          {!morning.mail_available ? 'Mail is unavailable. I couldn’t check for changes.' : updated?.update
            ? `Studio’s email says the room changed to ${updated.update.location}.` : 'I checked your calendar, reminders and available mail.'}
          {prepared && day ? ` I prepared a review for ${day}’s exam${extras === 2 ? ' and two lighter options' : ''}.`
            : day ? ` Your structures exam is on ${day}.` : null}
        </span>
      </summary>
      <div className="mt-3 grid gap-2 border-s-2 border-rule ps-4 text-row">
        {updated?.update && <p>The <Time at={updated.update.received} /> email says {updated.update.location}. Your calendar still lists {updated.location}.</p>}
        {upcoming && <p>{upcoming.title} · {day} at <Time at={upcoming.start} />{upcoming.location && ' · ' + upcoming.location}</p>}
        {prepared && <p>I made two questions from your Bridge notes. The original passages are available with each answer.</p>}
        {!prepared && !upcoming && <p>I checked today’s events and due reminders.</p>}
      </div>
    </details>
  )
}

function Question({ exercise, change }: { exercise: Exercise; change: Change }) {
  const { index, total, prompt, answer, feedback, source } = exercise
  return (
    <section className={DAY_PAPER} aria-label="Self-check">
      <p className="text-row font-semibold text-ink-muted">Question {index + 1} of {total} · Fill in the blank</p>
      <p className="mt-3 text-body">{prompt}</p>
      {answer && (
        <div className="mt-5 border-t border-rule pt-4">
          <h2 className="font-display text-panel-title"><span className="sr-only">Answer </span>{answer}</h2>
          {feedback && <p className="mt-1 text-message">{feedback}</p>}
          {source && (
            <details className="group mt-1">
              <summary className={disclosure}>
                View Bridge notes <span className="group-open:rotate-180"><ChevronIcon /></span>
              </summary>
              <blockquote className="border-s-2 border-rule ps-4 text-passage">{source}</blockquote>
            </details>
          )}
        </div>
      )}
      <div className={actions}>
        {answer ? (
          <button type="button" className={DAY_PRIMARY} onClick={() => change('next')}>
            {index + 1 === total ? 'Finish' : 'Next question'}
          </button>
        ) : (
          <button type="button" className={DAY_PRIMARY} onClick={() => change('reveal')}>Show answer</button>
        )}
        <button type="button" className={DAY_QUIET} onClick={() => change('pause')}>Pause</button>
      </div>
    </section>
  )
}


function DemoClock({ morning, change }: { morning: Morning; change: Change }) {
  const now = morning.at.slice(11, 16)
  const next = morning.next_time
  const control = 'flex min-h-11 cursor-pointer items-center gap-1.5 font-semibold hover:text-ink disabled:cursor-default'
  return (
    <div role="group" aria-label="Demo clock"
      className="flex flex-wrap items-center gap-x-3 border-t border-rule pt-1 text-meta text-ink-muted @min-[23rem]:gap-x-5">
      <span className="me-auto">Demo clock</span>
      {next && (
        <button type="button" className={control} onClick={() => change('advance')}>
          Advance to {clock(next)} <RowChevronIcon />
        </button>
      )}
      {morning.next_date && (
        <button type="button" className={control} onClick={() => change('next_day')}>
          Next day <RowChevronIcon />
        </button>
      )}
      {(morning.night_status || now !== '08:48' || morning.phase !== 'brief') && (
        <button type="button" aria-label="Reset demo" className={control} onClick={() => change('reset')}>
          <RetryIcon /> <span>Reset<span className="hidden @min-[23rem]:inline"> demo</span></span>
        </button>
      )}
    </div>
  )
}


export function MorningView({ morning, disabled, change, lowSpace }: { morning: Morning; disabled: boolean; change: Change; lowSpace?: number }) {
  const { setBusy } = useDayIsland()
  const { at, exercise, name, phase } = morning
  const active = phase === 'active' && exercise?.prompt
  const welcome = greeting(new Date(at), name)
  const overview = morning.practical && !active
  const date = at.slice(0, 10)
  const heading = overview ? (
    <div className="min-w-0">
      <h1 tabIndex={-1} className="text-balance font-display text-[1.125rem] leading-tight font-semibold tracking-tight @min-[34rem]:text-[1.375rem]">{welcome}</h1>
      <p className="mt-1 flex items-center gap-x-1.5 text-chip text-ink-muted @max-[34rem]:[&>svg]:hidden">
        <TodayIcon />
        <time dateTime={at}>
          <span className="hidden @min-[34rem]:inline">{dateName(date)}</span>
          <span className="@min-[34rem]:hidden">{dateName(date, 'short')}</span>
          {' · '}<span className="whitespace-nowrap">{clock(at.slice(11, 16))}</span>
        </time>
      </p>
    </div>
  ) : (
    <div>
      <p className="flex flex-wrap items-center gap-x-2 text-row text-ink-muted">
        <TodayIcon />
        <time dateTime={at}>{dateName(date)} · {clock(at.slice(11, 16))}</time>
      </p>
      <h1 tabIndex={-1} className="mt-1.5 text-balance font-display text-display">{active ? exercise.title : welcome}</h1>
      {!active && <Brief morning={morning} change={change} />}
    </div>
  )
  if (overview) return (
    <fieldset disabled={disabled} className="h-full min-w-0 pt-2.5 @min-[34rem]:pt-4 [@media(max-height:44rem)]:pt-2">
      <PracticalDay key={at.slice(0, 10)} heading={heading} morning={morning} disabled={disabled} change={change} lowSpace={lowSpace}
        footer={!morning.live && <DemoDock morning={morning} disabled={disabled} change={change} />} />
    </fieldset>
  )
  return (
    <fieldset disabled={disabled} className="grid min-w-0 gap-5 pt-3 @min-[34rem]:gap-6 @min-[34rem]:pt-5">
      {heading}
      {active ? <Question exercise={exercise} change={change} />
        : <DayAgenda onDrag={setBusy} morning={morning} disabled={disabled} change={change} />}
      {!active && <DemoClock morning={morning} change={change} />}
    </fieldset>
  )
}
