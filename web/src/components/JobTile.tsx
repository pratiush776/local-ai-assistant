import { useId, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  announcement,
  endedWords,
  lengthWords,
  missingWords,
  stageWords,
  stepShare,
  stepWords,
  videoDetail,
  waitingWords,
} from '../core/jobs'
import type { Job, VideoJob } from '../core/types'
import { jobKey, tookJob, useServices, type ShownJob } from '../services'

interface Props {
  threadId: string
  shown: ShownJob
  /** Its turn's event brought it while this screen shows it: it rises in. */
  arriving: boolean
}

/**
 * A picture or a video being made: quiet, like the working line, under the answer's text.
 * A picture says its place in line while it waits, and the step it is drawing while it
 * works; a video says its stage in words and, while it works, the piece and the step of
 * that piece. Either way: what is being made, one line; a thin line that fills by the
 * steps finished (no time is foretold); and Cancel. A video that is done plays here, its
 * prompt and length a press away. One that failed or was cancelled is one line, as a
 * turn's ending is.
 */
export function JobTile({ threadId, shown, arriving }: Props) {
  const { job, missing } = shown
  const ended = missing ? missingWords(job) : endedWords(job)
  if (ended !== null) {
    return <p className="py-1 text-meta wrap-anywhere text-ink-muted">{ended}</p>
  }
  if (job.kind === 'video' && job.state === 'done') return <MadeVideo threadId={threadId} job={job} />
  const working = job.state === 'working'
  const [head, detail] =
    job.kind === 'video'
      ? [stageWords(job), videoDetail(job)]
      : [working ? 'Making your picture' : waitingWords(job.ahead), stepWords(job)]
  return (
    <div
      role="group"
      aria-label={job.kind === 'video' ? 'A video being made' : 'A picture being made'}
      className={`flex w-full max-w-96 flex-col gap-2 ${
        arriving
          ? 'transition-[opacity,translate] duration-(--motion-base) ease-out starting:translate-y-2 starting:opacity-0'
          : ''
      }`}
    >
      <div className="flex items-center gap-3">
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-baseline gap-x-2 text-status text-ink">
            <span>{head}</span>
            {working && detail !== null && <span className="text-meta text-ink-muted">{detail}</span>}
          </p>
          {/* One line, cut with an ellipsis; a screen reader reads it whole. */}
          <p className="truncate text-meta text-ink-muted">{job.description}</p>
        </div>
        <Cancel threadId={threadId} job={job} />
      </div>
      {/* Fills by step: scaled from its left edge, so only the transform moves. */}
      <div className="h-1 overflow-hidden rounded-full bg-rule">
        <div
          className="h-full origin-left rounded-full bg-ink-muted transition-[scale] duration-(--motion-base) ease-out"
          style={{ scale: `${stepShare(job)} 1` }}
        />
      </div>
    </div>
  )
}

/**
 * A video that is done: a player in a frame of the clip's shape (16:10) at the tile's
 * width, its box there before the video loads, so the chat does not move. Under it,
 * "Show prompt" opens what it was made from and its length.
 */
function MadeVideo({ threadId, job }: { threadId: string; job: VideoJob }) {
  const { api } = useServices()
  const [open, setOpen] = useState(false)
  const promptId = useId()
  if (job.attachment === null) {
    return <p className="py-1 text-meta wrap-anywhere text-ink-muted">{missingWords(job)}</p>
  }
  return (
    <div role="group" aria-label="A video" className="flex w-full max-w-96 flex-col">
      <video
        controls
        playsInline
        preload="metadata"
        aria-label="Video"
        src={api.attachmentUrl(threadId, job.attachment.id)}
        className="block aspect-[16/10] w-full rounded-bubble border border-rule bg-tint"
      />
      <button
        type="button"
        aria-expanded={open}
        aria-controls={promptId}
        onClick={() => setOpen(!open)}
        className="min-h-11 cursor-pointer self-start text-meta font-semibold text-ink underline underline-offset-[0.1875rem]"
      >
        {open ? 'Hide prompt' : 'Show prompt'}
      </button>
      <div id={promptId} hidden={!open} className="flex flex-col gap-1 pb-1">
        <p className="text-meta text-ink-muted">{lengthWords(job.length_s)}</p>
        {/* Never cut: a prompt longer than eight lines scrolls inside its own box. */}
        <p className="max-h-[8lh] overflow-y-auto text-message whitespace-pre-wrap wrap-anywhere text-ink">
          {job.description}
        </p>
      </div>
    </div>
  )
}

/** Cancels the job: off while the call is out; the tile then takes the job the backend answers with. */
function Cancel({ threadId, job }: { threadId: string; job: Job }) {
  const { api } = useServices()
  const queryClient = useQueryClient()
  const [out, setOut] = useState(false)
  async function cancel() {
    setOut(true)
    try {
      const answered = tookJob(queryClient, api, threadId, await api.cancelJob(job.id))
      queryClient.setQueryData(jobKey(job.id), answered)
    } catch {
      // Not cancelled, or not known: the next read says where the job stands.
      void queryClient.invalidateQueries({ queryKey: jobKey(job.id) })
    } finally {
      setOut(false)
    }
  }
  return (
    <button
      type="button"
      disabled={out}
      onClick={() => void cancel()}
      className="min-h-11 min-w-11 shrink-0 cursor-pointer text-meta font-semibold text-ink underline underline-offset-[0.1875rem] disabled:cursor-default disabled:text-ink-muted"
    >
      Cancel
    </button>
  )
}

/**
 * What a screen reader is told of a job, politely: each change of its state seen here (not
 * each step, nor its place in line), the end included, so it stays in place when the tile
 * goes. Empty until then: the reply, or the card asked before it, says the start.
 */
export function JobStatus({ shown }: { shown: ShownJob }) {
  const state = shown.missing ? 'missing' : shown.job.state
  const [first] = useState(state)
  return (
    <p role="status" className="sr-only">
      {state === first ? '' : announcement(shown.job, shown.missing)}
    </p>
  )
}
