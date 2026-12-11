import { appName } from '../core/apps'
import { copyText, mediaStarted } from '../core/decisions'
import type { Ending } from '../core/endings'
import { madePictures, tiledJobs, withMadePictures } from '../core/jobs'
import type { Attachment, Job, Part, ShownList, Step } from '../core/types'
import { useJobs } from '../services'
import { AttachmentList } from './Attachments'
import { CopyAnswer } from './CopyAnswer'
import { DecisionCard } from './DecisionCard'
import { EndingLine } from './EndingLine'
import { JobStatus, JobTile } from './JobTile'
import { Markdown } from './Markdown'
import { Trail } from './Trail'
import { WorkingLine } from './WorkingLine'

interface Props {
  threadId: string
  /** The files attached to the answer, drawn above its text. */
  attachments: Attachment[]
  /** What the assistant showed, in order; each question with the outcome it is drawn with. */
  parts: Part[]
  /** The pictures and videos the turn set to be made: each but a done picture has a tile under the text. */
  jobs: Job[]
  /** The jobs from this index on arrived live: their tiles rise in. */
  jobsArrivedFrom?: number
  /** The steps the turn took, as they ended: its trail, above the answer. */
  steps: Step[]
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
  /** The parts from this index on arrived live: a question among them rises in. */
  arrivedFrom?: number
  /** The question answered no whose outcome has not come yet: its buttons are off. */
  answering?: string | null
  /** Answers a waiting question; given on the chat's last turn only. */
  onAnswer?: (requestId: string, answer: 'yes' | 'no') => void
  /** The question answered by a press on this screen: the focus stays at its place. */
  pressed?: string | null
  /** Opens a list or an item the assistant showed in the chat's island (its "Show" offer). */
  onShow?: (show: ShownList, offer: HTMLElement) => void
}

/**
 * Under an answer, where the assistant showed a list or an item: one quiet line, its words
 * ("Unread emails", or the app's name for an item alone) and **Show**, which opens it in
 * the island. A list drawn in the island as it came is offered all the same, so the answer
 * reads the same live and read back.
 */
export function ShowOffer({
  show,
  onShow,
}: {
  show: ShownList
  /** Opens it; `offer` is the button pressed, which takes the focus back when the island closes. */
  onShow?: (show: ShownList, offer: HTMLElement) => void
}) {
  const words = show.what ? show.what.label.charAt(0).toUpperCase() + show.what.label.slice(1) : appName(show.app)
  return (
    <button
      type="button"
      onClick={onShow && ((event) => onShow(show, event.currentTarget))}
      className="-ms-3 flex min-h-11 max-w-full cursor-pointer items-center gap-1 self-start rounded-full px-3 text-meta text-ink-muted pointer-fine:hover:bg-tint"
    >
      <span className="min-w-0 truncate">{words}</span>
      <span aria-hidden="true">·</span>
      <span className="shrink-0 font-medium text-ink">Show</span>
    </button>
  )
}

/** The quiet line a change made by hand left in the chat: one muted line, no bubble. */
export function HandLine({ line }: { line: string }) {
  return <p className="text-meta text-ink-muted">{line}</p>
}

/**
 * The assistant's answer: the trail of its steps, what is attached to it, then its text
 * plain on the page (no bubble, no avatar, no name), its questions as cards or receipts, the
 * "Show" offer of each list it showed and the quiet line of a change made by hand, in the
 * order they came.
 */
export function Answer({
  threadId,
  attachments,
  parts,
  jobs,
  jobsArrivedFrom = Infinity,
  steps,
  live = false,
  working,
  ending,
  onRetry,
  finished,
  arrivedFrom = Infinity,
  answering = null,
  onAnswer,
  pressed = null,
  onShow,
}: Props) {
  const doing = parts.some((part) => part.type === 'decision' && part.outcome === 'doing')
  const copy = copyText(parts)
  // A picture or a video started on a yes leaves nothing in its card's place: its tile is the receipt.
  const shown = parts.some((part) => !mediaStarted(part))
  const caret = live && working === undefined && !ending && !finished
  // While the turn runs, the text still to come has its polite live region in place before
  // its first words arrive, so they are read out; the text part then takes it over.
  const nextText = live && !finished && parts.at(-1)?.type !== 'text'
  // Each job as it stands now; a done picture is among the attachments, a done video in its tile.
  const made = useJobs(threadId, jobs)
  const madeJobs = made.map(({ job }) => job)
  const pictures = withMadePictures(attachments, madeJobs)
  const arrivingPictures = new Set(pictures.slice(attachments.length).map((picture) => picture.id))
  // A tile comes with the reply: not while the working line still stands where it will be.
  const tiles = working === undefined ? tiledJobs(madeJobs) : []
  return (
    <div className="flex max-w-measure flex-col">
      {steps.length > 0 && (
        <div className="mb-2">
          <Trail steps={steps} live={live && !finished} />
        </div>
      )}
      {pictures.length > 0 && (
        <div className={shown || nextText || working !== undefined || ending || tiles.length > 0 ? 'mb-3' : undefined}>
          <AttachmentList
            threadId={threadId}
            attachments={pictures}
            side="answer"
            recorded
            square={madePictures(madeJobs)}
            arriving={arrivingPictures}
          />
        </div>
      )}
      {(shown || nextText) && (
        <div className="flex flex-col gap-3">
          {parts.map((part, index) => {
            if (part.type === 'text') {
              return (
                <div key={`text-${index}`} aria-live={live ? 'polite' : undefined}>
                  <Markdown text={part.text} live={caret && index === parts.length - 1} />
                </div>
              )
            }
            if (part.type === 'shown') {
              return <ShowOffer key={`shown-${part.show.id}`} show={part.show} onShow={onShow} />
            }
            if (part.type === 'hand') return <HandLine key={`hand-${index}`} line={part.line} />
            if (mediaStarted(part)) return null
            const { decision } = part
            return (
              <DecisionCard
                key={decision.request_id}
                decision={decision}
                outcome={part.outcome}
                arriving={index >= arrivedFrom}
                working={working}
                answering={answering === decision.request_id}
                onAnswer={onAnswer && ((answer) => onAnswer(decision.request_id, answer))}
                holdsFocus={pressed === decision.request_id}
              />
            )
          })}
          {nextText && <div key={`text-${parts.length}`} aria-live="polite" className="empty:hidden" />}
        </div>
      )}
      {tiles.length > 0 && (
        <div className={`flex flex-col gap-3 ${shown || nextText ? 'mt-3' : ''}`}>
          {made.map((each, index) =>
            tiles.includes(each.job) ? (
              <JobTile key={each.job.id} threadId={threadId} shown={each} arriving={index >= jobsArrivedFrom} />
            ) : null,
          )}
        </div>
      )}
      {made.map((each) => (
        <JobStatus key={each.job.id} shown={each} />
      ))}
      {working !== undefined && !doing && (
        <div className={shown ? 'mt-3' : undefined}>
          <WorkingLine sentence={working} />
        </div>
      )}
      {ending && (
        <div className={shown ? 'mt-1' : undefined}>
          <EndingLine ending={ending} onRetry={onRetry} />
        </div>
      )}
      {finished && copy !== '' && <CopyAnswer text={copy} />}
    </div>
  )
}
