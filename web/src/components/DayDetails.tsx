import { useLayoutEffect, useRef, useState } from 'react'
import type { Activity, Finding, Morning, MorningAction, MorningItem } from '../core/day'
import { duration } from '../core/dayAgenda'
import { minutesAt } from '../core/hourGrid'
import { ActivityDetail, Time } from './DayAgenda'
import { DAY_PRIMARY, DAY_QUIET } from './DayFields'
import { EvidenceComparison } from './EvidenceComparison'
import { EvidenceDate, FindingSources } from './FindingSources'
import { DayPanel } from './DayIsland'
import { FIELD } from './RowEdit'
import { EditScheduleItem } from './ScheduleActivity'
import { useDayIsland } from './dayNotices'
import { useNoteChange } from './useNotes'

export type DayEntry = Finding | MorningItem | Activity
type Change = (action: MorningAction) => void

export function EventTime({ item }: { item: MorningItem }) {
  return <>{item.kind === 'reminder' && 'Due '}<Time at={item.start} />{item.end && <> – <Time at={item.end} /></>}</>
}

const eyebrow = 'mb-1 text-chip font-semibold text-ink-muted'
const detailToggle = 'w-fit cursor-pointer py-3 text-row font-semibold hover:text-ink-muted'

function findingTitle(finding: Finding) {
  if (finding.kind === 'reminder') return finding.summary
  const subject = finding.logistics?.subject
  if (subject) return subject[0].toUpperCase() + subject.slice(1)
  if (finding.kind === 'study' && !finding.id.startsWith('research-')) return 'Study guide'
  if (finding.kind === 'comparison') return 'Comparing your results'
  if (finding.schedule_change) return finding.schedule_change.title
  if (finding.kind === 'update') return 'Schedule change'
  return finding.summary.split(' · ')[0]
}

function progressContext(finding: Finding) {
  const check = finding.sources[0]
  if (!finding.record || check?.title !== 'Progress check') return
  const source = finding.sources.at(-1)
  return { check, quote: source?.title === 'Your conversation' ? source : undefined }
}

/** The decision and useful next step are visible before the supporting material. */
function FindingBrief({ finding, title }: { finding: Finding; title: string }) {
  const { logistics, research, web, practice, summary, correction } = finding
  const point = summary.startsWith(title + ' · ') ? summary.slice(title.length + 3) : summary
  const question = finding.initiative?.question || logistics?.question
  const next = logistics?.next_step ?? (research?.decision === 'confirmed' && research.next_step)
  if (finding.record && correction) return <section>
    <h3 className={eyebrow}>Your update · <EvidenceDate date={correction.at} /> · <Time at={correction.at} /></h3>
    <blockquote className="whitespace-pre-wrap">“{correction.text}”</blockquote>
  </section>
  if (finding.record === 'question') return <p>{point}</p>
  if (finding.record === 'answer') {
    const entry = finding.sources[1]
    if (!entry || entry === progressContext(finding)?.quote) return <p>I don’t have a matching progress entry.</p>
    return <section>
      <h3 className={eyebrow}>{entry.title}{entry.published && <> · <EvidenceDate date={entry.published} /></>}</h3>
      <blockquote>“{entry.text}”</blockquote>
    </section>
  }
  if (finding.kind === 'investigation' && web && practice) return <>
    <section className="grid gap-3">
      <div><h3 className={eyebrow}>Try this</h3><p>{practice.start}</p></div>
      <div><h3 className={eyebrow}>How to tell</h3><p>{practice.check}</p></div>
      <details>
        <summary className={detailToggle}>If it doesn’t work</summary>
        <p className="pb-2 text-row text-ink-muted">{practice.adjust}</p>
      </details>
    </section>
    <details className="-my-2">
      <summary className={detailToggle}>Why this might help</summary>
      <div className="grid gap-2 pb-2 text-row">
        <blockquote>“{finding.sources[0]?.text}”</blockquote>
        <div><h3 className={eyebrow}>From the web</h3><p>{web.insight}</p></div>
        <p className="text-ink-muted">{web.limit}</p>
        <p className="text-meta text-ink-muted">Checked <EvidenceDate date={web.checked_on} /></p>
      </div>
    </details>
  </>
  // A bare finding needs to reveal its supporting evidence immediately.
  // Rich findings already have their own decision, limits or next step.
  if (finding.kind !== 'investigation' && !logistics && !research && !web && !question && !finding.comparison) {
    const proof = finding.sources.find(s => s.text && s.text !== summary)
    if (proof) return <section>
      <h3 className={eyebrow}>{proof.title}{proof.published && <> · <EvidenceDate date={proof.published} /></>}</h3>
      <blockquote className="whitespace-pre-wrap">{proof.text}</blockquote>
    </section>
  }
  return <>
    {finding.kind === 'investigation'
      ? <div><h3 className={eyebrow}>Why I looked</h3><blockquote>“{finding.sources[0]?.text}”</blockquote></div>
      : point !== title && <p>{point}</p>}
    {logistics && logistics.reason !== point && <p className="text-row text-ink-muted">{logistics.reason}</p>}
    {research && <p className="text-row text-ink-muted">{research.decision === 'confirmed' ? research.why : research.check}</p>}
    {web && <section className="grid gap-3 rounded-row bg-tint p-4">
      <div><h3 className={eyebrow}>From the web</h3><p>{web.insight}</p></div>
      <p className="text-row text-ink-muted">{web.limit}</p>
      <div><h3 className={eyebrow}>Try this</h3><p>{web.next_step}</p></div>
      <p className="text-meta text-ink-muted">Checked <EvidenceDate date={web.checked_on} /></p>
    </section>}
    {next && <div><h3 className={eyebrow}>Next step</h3><p>{next}</p></div>}
    {question && <p className="font-semibold">{question}</p>}
  </>
}

function TimeChange({ change, at }: { change: NonNullable<Finding['schedule_change']>; at: string }) {
  const until = Math.ceil((Date.parse(change.start + 'Z') - Date.parse(at + 'Z')) / 60000)
  return <>
    <section className="grid gap-1 rounded-row bg-tint px-4 py-3">
      <p className="text-row text-ink-muted">Previously <Time at={change.previous_start} /></p>
      <p className="font-semibold"><Time at={change.start} /> – <Time at={change.end} /></p>
      <p className="text-chip text-ink-muted">{change.received
        ? <>Calendar updated at <Time at={change.received} /></>
        : 'Compared with an earlier check of your calendar'}</p>
    </section>
    <p>{until > 0 ? `Starts in ${duration(until)}.` : 'Already in progress.'}</p>
  </>
}

function PickupDetails({ finding, pickup, close }: {
  finding: Finding; pickup: NonNullable<Finding['pickup']>; close: () => void
}) {
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(finding.summary)
  const [title, ...timing] = finding.summary.split(' · ')
  const source = finding.sources[0]
  const { mutate, isPending, problem } = useNoteChange({
    id: finding.id, revision: pickup.revision, state: 'saved', kind: 'tomorrow',
    text: finding.summary, source: source?.text ?? '',
  })
  function cancel() {
    setEditing(false)
    setText(finding.summary)
  }
  return <DayPanel label="Details" title={editing ? 'Edit suggestion' : title} close={close} back={editing ? cancel : undefined}>
    {editing ? (
      <form className="grid gap-3" onSubmit={e => {
        e.preventDefault()
        mutate({ action: 'edit', text }, { onSuccess: close })
      }}>
        <label className="grid gap-1 text-row">Suggestion for today
          <input className={FIELD} autoFocus value={text} maxLength={180} required
            onChange={e => setText(e.target.value)} />
        </label>
        <p className="text-row text-ink-muted">Your edit replaces the original suggestion and its details.</p>
        <div className="flex flex-wrap gap-1">
          <button type="submit" className={DAY_PRIMARY} disabled={isPending || !text.trim() || text.trim() === finding.summary}>Save</button>
          <button type="button" className={DAY_QUIET} disabled={isPending} onClick={cancel}>Cancel</button>
        </div>
      </form>
    ) : <>
      <p className="text-row text-ink-muted">{[...timing, 'No time set'].join(' · ')}</p>
      {pickup.detail && <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{pickup.detail}</p>}
      {source && <section className="text-row">
        <h3 className={eyebrow}>{source.text === finding.summary ? 'Edited suggestion' : source.title}
          {source.published && <> · <EvidenceDate date={source.published} /></>}</h3>
        {source.text !== finding.summary && <blockquote className="[overflow-wrap:anywhere]">“{source.text}”</blockquote>}
      </section>}
      <div className="flex flex-wrap items-center gap-1">
        <button type="button" className={DAY_PRIMARY} disabled={isPending} onClick={() => setEditing(true)}>Edit</button>
        <button type="button" className={DAY_QUIET} disabled={isPending}
          onClick={() => mutate({ action: 'dismiss' }, { onSuccess: close })}>Dismiss</button>
      </div>
    </>}
    {problem && <p role="alert" className="text-row">{problem}</p>}
  </DayPanel>
}

export function DayDetails({ entry, update, morning, change, close, pick, showTime }: {
  showTime?: (minute: number) => void
  entry: DayEntry; update?: Finding; morning: Morning; change: Change; close: () => void; pick: (id: string) => void
}) {
  const { ask } = useDayIsland()
  const [step, setStep] = useState<string | null>(null)
  const [editing, setEditing] = useState(false)
  const editButton = useRef<HTMLButtonElement>(null)
  const form = useRef<HTMLDivElement>(null)
  const restore = useRef(false)
  useLayoutEffect(() => {
    if (editing) form.current?.querySelector('input')?.focus()
    else if (restore.current) editButton.current?.focus()
    restore.current = false
  }, [editing])
  function act(action: MorningAction) {
    close()
    change(action)
  }
  const event = 'start' in entry ? entry : undefined
  const idea = 'minutes' in entry ? entry : morning.ideas.find(i => i.id === event?.idea_id)
  const linked = idea && morning.findings?.find(f => f.expires_at > morning.at && f.idea_id === idea.id && (f.kind === 'personal' || f.kind === 'study'))
  const finding = 'version' in entry ? entry : linked ?? update
  const project = finding?.kind === 'personal' && finding.id.startsWith('project-')
    ? finding.id : finding?.id.startsWith('check-project-') ? finding.id.slice(6) : null
  const context = finding && progressContext(finding)
  const moved = finding?.schedule_change
  const scheduleAt = moved?.start ?? event?.start
  const title = 'title' in entry ? entry.title : findingTitle(entry)
  const location = event?.update?.location || event?.location
  const research = finding?.research
  function cancelEdit() {
    restore.current = true
    setEditing(false)
  }
  if (finding?.pickup) return <PickupDetails finding={finding} pickup={finding.pickup} close={close} />
  if (event && editing) return (
    <DayPanel label="Details" title={event.kind === 'reminder' ? 'Edit reminder' : 'Edit calendar entry'} close={close} back={cancelEdit}>
      <div ref={form}>
        <EditScheduleItem item={event} morning={morning} change={change} cancel={cancelEdit} />
      </div>
    </DayPanel>
  )
  if (project && step !== null) return (
    <DayPanel label="Details" title={title} close={close} back={() => setStep(null)}>
      <form className="grid gap-3" onSubmit={e => {
        e.preventDefault()
        if (step.trim()) act({ action: 'project', key: project, done: false, next_step: step.trim() })
      }}>
        <label className="grid gap-2 text-row font-semibold">
          Next step
          <textarea className={FIELD + ' resize-y font-normal'} required maxLength={200} rows={2}
            placeholder="What’s left to do?" value={step} onChange={e => setStep(e.target.value)} />
        </label>
        <p className="text-meta text-ink-muted">Splash will use this step for the project. Your calendar stays as it is.</p>
        <div className="flex flex-wrap gap-2">
          <button className={DAY_PRIMARY} disabled={!step.trim()} type="submit">Save next step</button>
          <button className={DAY_QUIET} type="button" onClick={() => setStep(null)}>Cancel</button>
        </div>
      </form>
    </DayPanel>
  )
  const actions = <>
    {scheduleAt && showTime && <button type="button" className={DAY_PRIMARY}
      onClick={() => showTime(minutesAt(scheduleAt.slice(11, 16)))}>Show in Schedule</button>}
    {event?.item_id && <button ref={editButton} type="button" className={DAY_QUIET} onClick={() => setEditing(true)}>Edit</button>}
    {project && <>
      <button type="button" className={idea ? DAY_QUIET : DAY_PRIMARY} onClick={() => setStep('')}>Update progress</button>
      <button type="button" className={DAY_QUIET} onClick={() => act({ action: 'project', key: project, done: true })}>Mark project done</button>
    </>}
    {finding && !morning.live && !project && !finding.id.startsWith('research-') && <>
      <button type="button" className={linked || event?.item_id || moved ? DAY_QUIET : DAY_PRIMARY} onClick={e => ask(finding, e.currentTarget)}>
        {finding.initiative?.question || finding.logistics?.question ? 'Reply' : 'Ask Splash'}
      </button>
      {finding.record && finding.correction && <button type="button" className={DAY_QUIET}
        title="Restore the previous version of this task"
        onClick={() => act({ action: 'undo_update', finding_id: finding.id, version: finding.version })}>Undo update</button>}
      {finding.logistics && <button type="button" className={DAY_QUIET}
        onClick={() => act({ action: 'handled', finding_id: finding.id, version: finding.version })}>Mark handled</button>}
      {!finding.correction && (finding.logistics || research || finding.kind === 'investigation' || (linked?.kind === 'personal' && !event)) && <button type="button" className={DAY_QUIET}
        onClick={() => act({ action: 'dismiss_finding', finding_id: finding.id, version: finding.version })}>Dismiss</button>}
    </>}
    {event?.idea_id && <button type="button" className={DAY_QUIET}
      onClick={() => act({ action: 'remove', idea_id: event.idea_id! })}>Remove from calendar</button>}
  </>

  return (
    <DayPanel label="Details" title={title} close={close}>
      {event && <div className="grid gap-1">
        <p className="font-semibold"><EventTime item={event} />{location && <> · {location}</>}</p>
        {event.leave_at && event.leave_at >= morning.at && <p>Leave by <Time at={event.leave_at} />.</p>}
        {event.update && event.location && event.location !== location &&
          <p className="text-row text-ink-muted">Your calendar still shows {event.location}.</p>}
      </div>}
      {event?.note?.trim() && <section className="grid min-w-0 gap-1">
        <h3 className={eyebrow}>Notes</h3>
        <p className="text-row whitespace-pre-wrap [overflow-wrap:anywhere]">{event.note}</p>
      </section>}
      {moved ? <TimeChange change={moved} at={morning.at} /> :
        !event && !linked && finding && <FindingBrief finding={finding} title={title} />}
      {idea && <div>
        {!event && <p className={eyebrow}>{idea.minutes} min</p>}
        <ActivityDetail idea={idea} morning={morning} change={act} pick={() => { close(); pick(idea.id) }} actions={actions} />
      </div>}
      {!idea && <div className="flex flex-wrap items-center gap-1 @max-[24rem]:[&_button]:px-2.5">{actions}</div>}
      {finding && finding.kind !== 'reminder' && <div className="-my-2 grid min-w-0">
        {linked?.web && <details>
          <summary className={detailToggle}>What I found</summary>
          <div className="grid gap-3 pb-2"><FindingBrief finding={linked} title={title} /></div>
        </details>}
        {research && <details>
          <summary className={detailToggle}>What I checked</summary>
          <p className="text-row">{research.decision === 'confirmed' ? research.check : research.why}</p>
          <p className="mt-1 text-meta text-ink-muted">Checked <EvidenceDate date={research.checked_on} /></p>
        </details>}
        {finding.record && finding.correction ? <FindingSources sources={finding.sources} label="Earlier evidence" />
        : context && finding.record === 'answer' ? <details>
          <summary className={detailToggle}>Why I checked</summary>
          <div className="grid gap-2 pb-2 text-row">
            {context.quote && <section>
              <h3 className={eyebrow}>{context.quote.title}{context.quote.published && <> · <EvidenceDate date={context.quote.published} /></>}</h3>
              <blockquote className="whitespace-pre-wrap">“{context.quote.text}”</blockquote>
            </section>}
            <section><h3 className={eyebrow}>{context.check.title}</h3><p>{context.check.text}</p></section>
          </div>
        </details>
        : finding.record === 'answer' ? <details>
          <summary className={detailToggle}>What you asked</summary>
          <p className="pb-2 text-row">{finding.sources[0]?.text}</p>
        </details> : finding.comparison ? <EvidenceComparison finding={finding} change={act} /> : <FindingSources sources={finding.sources} />}
      </div>}
      {event?.update && !update && <details>
        <summary className={detailToggle}>{event.update.subject} · <Time at={event.update.received} /></summary>
        <blockquote className="border-s-2 border-rule ps-3">{event.update.body}</blockquote>
      </details>}
    </DayPanel>
  )
}
