import { Fragment, type ReactNode } from 'react'
import { copyText, mediaStarted, receiptOf } from '../core/decisions'
import type { Ending } from '../core/endings'
import { jobMeta, jobPlaces, lineState, ownAttachments, settledParts } from '../core/jobs'
import { withoutMarkers } from '../core/sources'
import type { Attachment, Job, Part, ShownList, ShownPart, Source, Step } from '../core/types'
import { useJobs } from '../services'
import { AttachmentList } from './Attachments'
import { CopyAnswer } from './CopyAnswer'
import { DecisionCard } from './DecisionCard'
import { EndingLine } from './EndingLine'
import { JobSaid, JobStatus, JobTile } from './JobTile'
import { Markdown } from './Markdown'
import { ReceiptLine } from './ReceiptLine'
import { SourceTags } from './Sources'
import type { OpenSource } from './sourcesContext'
import { Trail } from './Trail'
import type { Undoing } from './useUndo'
import { WorkingLine } from './WorkingLine'

interface Props {
  threadId: string
  /** The files attached to the answer: drawn above its text, but what a job made, under the job's line. */
  attachments: Attachment[]
  /** What the assistant showed, in order; each question with the outcome it is drawn with. */
  parts: Part[]
  /** The pictures and videos the turn set to be made: each has its line where its card was. */
  jobs: Job[]
  /** The jobs from this index on arrived live: their tiles rise in. */
  jobsArrivedFrom?: number
  /** The steps the turn took, as they ended: its line, above the answer. */
  steps: Step[]
  /**
   * What the turn read for the answer, the cited ones first: its markers' numbers, and its
   * tags once it is finished. None while it is written: its markers are hidden till then.
   */
  sources: readonly Source[]
  /** The turn is still running: its text is a polite live region and ends in a caret. */
  live?: boolean
  /**
   * While working: the sentence beside the dot, or `null` for the dot alone. A card whose
   * change is being made holds it; otherwise it follows the parts.
   */
  working?: string | null
  ending: Ending | null
  onRetry?: () => void
  /** The answer is finished: a copy button sits under it, if it has text. */
  finished: boolean
  /** The parts from this index on arrived live: a question or a change among them rises in. */
  arrivedFrom?: number
  /** The question answered no whose outcome has not come yet: its buttons are off. */
  answering?: string | null
  /** Answers a waiting question; given on the chat's last turn only. */
  onAnswer?: (requestId: string, answer: 'yes' | 'no') => void
  /** The change whose card or Undo was pressed last on this screen: the focus stays at its place. */
  pressed?: string | null
  undoing: Undoing
  /** Opens a list or an item the assistant showed in the chat's island (Open, on the turn's line). */
  onShow?: (show: ShownList, opener: HTMLElement) => void
  /** The model's number of the source of this answer whose panel is open: its marker and tag are drawn pressed. */
  pressedSource?: number | null
  /** Opens a source's panel (a marker or a tag). */
  onSource?: OpenSource
  /** The row of what the message changed in the notes about the person (`NotedRow`). */
  noted?: ReactNode
}

/** The last list or item a turn showed: the one its line opens again. */
const lastShown = (parts: Part[]): ShownPart | undefined =>
  parts.findLast((part): part is ShownPart => part.type === 'shown')

/** The quiet line a change made by hand left in the chat: one muted line, no bubble. */
export function HandLine({ line }: { line: string }) {
  return <p className="text-meta text-ink-muted">{line}</p>
}

/**
 * The assistant's answer: the line of what it did (its steps, and Open for what it showed
 * last), what is attached to it, then its text plain on the page (no bubble, no avatar, no
 * name), its questions as cards or receipts, the receipt of each change made at once, the
 * quiet line of a change made by hand, and each picture or video set to be made (its line,
 * what it made under it, then what Splash said once it ended) in the place of the card it
 * was started from, in the order they came; once finished, the tags of what its turn read,
 * the ones its text cites numbered, and what was noted about the person.
 */
export function Answer({
  threadId,
  attachments,
  parts,
  jobs,
  jobsArrivedFrom = Infinity,
  steps,
  sources,
  live = false,
  working,
  ending,
  onRetry,
  finished,
  arrivedFrom = Infinity,
  answering = null,
  onAnswer,
  pressed = null,
  undoing,
  onShow,
  pressedSource = null,
  onSource,
  noted,
}: Props) {
  const doing = parts.some((part) => part.type === 'decision' && part.outcome === 'doing')
  const caret = live && working === undefined && !ending && !finished
  // While the turn runs, the text still to come has its polite live region in place before
  // its first words arrive, so they are read out; the text part then takes it over.
  const nextText = live && !finished && parts.at(-1)?.type !== 'text'
  // Each job as it stands now; what a done one made is drawn under its line.
  const made = useJobs(threadId, jobs)
  const madeJobs = made.map(({ job }) => job)
  const own = ownAttachments(attachments, madeJobs)
  // Once its jobs have ended, the words that held the turn until then are gone.
  const said = settledParts(parts, made)
  // Copy takes the text without its markers ([S2]); a bare number in brackets is the
  // answer's own text (a list it numbered, a page's reference), kept as written.
  const copy = withoutMarkers(copyText(said))
  // A job's line comes with the reply: not while the working line still stands where it will be.
  const tiled = working === undefined
  // Each job at the place of its card among the parts, or after them (-1).
  const places = jobPlaces(said, madeJobs)
  // The pictures the jobs made, named in the jobs' order among themselves ("Picture 1 of 2").
  const pictured = made.filter((each) => each.job.kind === 'picture' && lineState(each) === 'made')
  const listed = new Set(attachments.map((attachment) => attachment.id))
  const animations = new Map(made.flatMap(each => {
    const job = each.job
    return job.kind === 'video' && job.source_job_id ? [[job.source_job_id, each] as const] : []
  }))
  const job = (index: number) => {
    const each = made[index]
    const { attachment } = each.job
    const n = pictured.indexOf(each)
    const animation = animations.get(each.job.id)
    const pending = animation && lineState(animation) === 'active' ? animation.job.id : undefined
    return (
      <Fragment key={each.job.id}>
        <JobTile
          threadId={threadId}
          shown={each}
          pendingVideo={pending}
          meta={jobMeta(each, parts)}
          arriving={index >= jobsArrivedFrom}
          picture={
            n < 0 || attachment === null
              ? undefined
              : // Made while this screen shows it: not yet among the turn's attachments.
                { label: `Picture ${n + 1} of ${pictured.length}`, arriving: !listed.has(attachment.id) }
          }
        />
        {/* The picture tile already announces its arrival. Speak once at the end of a pair. */}
        {(!animation || lineState(each) !== 'made' || lineState(animation) === 'lost') && (
          <JobSaid threadId={threadId} shown={each} />
        )}
      </Fragment>
    )
  }
  const jobsAt = (at: number) => (tiled ? places.flatMap((place, index) => (place === at ? [job(index)] : [])) : null)
  // One column, every part one beat from the next (`.reply` in index.css): the reply is one group.
  return (
    <div className="reply flex max-w-measure flex-col gap-beat">
      <Trail steps={steps} shown={onShow ? lastShown(parts) : undefined} live={live && !finished} onShow={onShow} />
      {own.length > 0 && <AttachmentList threadId={threadId} attachments={own} side="answer" recorded />}
      {said.map((part, index) => {
        if (part.type === 'text') {
          return (
            <div key={`text-${index}`} aria-live={live ? 'polite' : undefined}>
              <Markdown
                text={part.text}
                live={caret && index === said.length - 1}
                sources={sources}
                pressed={pressedSource}
                onSource={onSource}
              />
            </div>
          )
        }
        // What was shown is opened again from the turn's line.
        if (part.type === 'shown') return null
        if (part.type === 'hand') return <HandLine key={`hand-${index}`} line={part.line} />
        // A picture or a video started on a yes: its job's line takes its card's place, as the receipt.
        if (mediaStarted(part)) return jobsAt(index)
        if (part.type === 'change') {
          const { request_id } = part.change
          // One still being made comes with the turn's stream.
          const receipt = receiptOf(part.change, part.outcome)
          return receipt && (
            <ReceiptLine
              key={request_id}
              receipt={receipt}
              undo={part.undo}
              press={undoing.pressOf(request_id)}
              onUndo={() => undoing.undo(request_id)}
              motion={index >= arrivedFrom ? 'arriving' : 'still'}
              holdsFocus={pressed === request_id}
            />
          )
        }
        const { decision } = part
        return (
          <DecisionCard
            key={decision.request_id}
            threadId={threadId}
            decision={decision}
            outcome={part.outcome}
            arriving={index >= arrivedFrom}
            working={working}
            answering={answering === decision.request_id}
            onAnswer={onAnswer && ((answer) => onAnswer(decision.request_id, answer))}
            holdsFocus={pressed === decision.request_id}
            undo={part.undo}
            press={undoing.pressOf(decision.request_id)}
            onUndo={() => undoing.undo(decision.request_id)}
          />
        )
      })}
      {nextText && <div key={`text-${parts.length}`} aria-live="polite" className="empty:hidden" />}
      {jobsAt(-1)}
      {made.map((each) => (
        <JobStatus key={each.job.id} shown={each} />
      ))}
      {working !== undefined && !doing && <WorkingLine sentence={working} />}
      {finished && <SourceTags sources={sources} pressed={pressedSource} onSource={onSource} />}
      {ending && <EndingLine ending={ending} onRetry={onRetry} />}
      {noted}
      {finished && copy !== '' && <CopyAnswer text={copy} />}
    </div>
  )
}
