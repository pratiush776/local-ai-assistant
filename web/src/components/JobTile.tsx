import { useEffect, useId, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { announcement, awaitsPicture, jobHead, lineState, progressWords, stepShare } from '../core/jobs'
import type { Job } from '../core/types'
import { jobKey, tookJob, useServices, type ShownJob } from '../services'
import { MediaPlayer, Picture } from './Attachments'
import { AlertIcon, ChevronIcon, DoneIcon } from './Icons'
import { Markdown } from './Markdown'

/** A tile rising in, as its turn's event brings it. */
const RISING =
  'transition-[opacity,translate] duration-(--motion-base) ease-out starting:translate-y-2 starting:opacity-0'

/** What a job's group is called, by its kind, while it waits or is made and once it has ended. */
const GROUPS: Record<Job['kind'], [string, string]> = {
  picture: ['A picture being made', 'A picture'],
  video: ['A video being made', 'A video'],
}

/**
 * A picture or a video the turn set to be made: one compact line under the answer, the
 * receipt of its start, that says what became of it ("Drawing a picture", "Picture ready",
 * "Picture not drawn"; "Making a video", "Video ready", "Video not made") with its quiet
 * words (`meta`: what its card named besides the prompt, or why it was not made; none for
 * a failed job, whose reason Splash's sentence under it gives). While it waits or is made,
 * Cancel sits beside the line, and under it where it is (its place in line, its stage or
 * step) and a thin line that fills by the steps finished (no time is foretold). The line
 * opens to the prompt, which is never shown unasked. What a done job made is under its
 * line: the picture (`picture`, a thumbnail as the answer's pictures are) or the video player.
 */
export function JobTile({
  threadId,
  shown,
  meta,
  arriving,
  pendingVideo,
  picture,
}: {
  threadId: string
  shown: ShownJob
  /** Cancelling a picture also cancels its dependent video while that video is in line. */
  pendingVideo?: string
  /** What its card named besides the prompt ("Small · Normal", "15 seconds"), or why it was not made. */
  meta: string | null
  /** Its turn's event brought it while this screen shows it: it rises in. */
  arriving: boolean
  /**
   * How the picture it made is drawn once done: its name among the answer's pictures
   * ("Picture 1 of 2"), and whether it was made while this screen shows it (it then fades
   * in once loaded).
   */
  picture?: { label: string; arriving: boolean }
}) {
  const { api } = useServices()
  const [open, setOpen] = useState(false)
  const promptId = useId()
  const { job } = shown
  const state = lineState(shown)
  const progress = progressWords(job)
  return (
    <div
      role="group"
      aria-label={GROUPS[job.kind][state === 'active' ? 0 : 1]}
      className={`flex w-full max-w-96 flex-col ${arriving ? RISING : ''}`}
    >
      <div className="flex items-center gap-3">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={promptId}
          onClick={() => setOpen(!open)}
          className="-ms-3 flex min-h-11 min-w-0 cursor-pointer items-center gap-2 rounded-full px-3 text-start text-status text-ink pointer-fine:hover:bg-tint"
        >
          {state === 'made' && <DoneIcon />}
          {state === 'lost' && <AlertIcon />}
          <span className="min-w-0">
            <span className="font-semibold">{jobHead(shown)}</span>
            {meta !== null && <span className="text-ink-muted"> · {meta}</span>}
          </span>
          <span
            className={`flex shrink-0 text-ink-muted transition-transform duration-(--motion-fast) ease-out ${open ? '' : '-rotate-90'}`}
          >
            <ChevronIcon />
          </span>
        </button>
        {state === 'active' && <Cancel threadId={threadId} job={job} pendingVideo={pendingVideo} />}
      </div>
      {state === 'active' && (
        <div className="flex flex-col gap-2 pb-1">
          {progress !== null && <p className="text-meta text-ink-muted">{progress}</p>}
          {/* Fills by step: scaled from its left edge, so only the transform moves. */}
          {!awaitsPicture(job) && (
            <div className="h-1 overflow-hidden rounded-full bg-rule">
              <div
                className="h-full origin-left rounded-full bg-ink-muted transition-[scale] duration-(--motion-base) ease-out"
                style={{ scale: `${stepShare(job)} 1` }}
              />
            </div>
          )}
        </div>
      )}
      {/* Never cut: a prompt longer than eight lines scrolls inside its own box. */}
      <p
        id={promptId}
        hidden={!open}
        className="max-h-[8lh] overflow-y-auto pt-1 pb-1 text-meta whitespace-pre-wrap wrap-anywhere text-ink-muted"
      >
        {job.description}
      </p>
      {/* Its box is there before the video loads, in the clip's shape, so the chat does not move. */}
      {job.kind === 'video' && state === 'made' && job.attachment !== null && (
        <MediaPlayer
          key={job.attachment.id}
          kind="video"
          label="Video"
          tile={job.source_job_id ? 'square' : 'wide'}
          src={api.attachmentUrl(threadId, job.attachment.id)}
        />
      )}
      {job.kind === 'picture' && state === 'made' && job.attachment !== null && picture !== undefined && (
        <div className="mt-1 flex flex-col items-start">
          <Picture
            threadId={threadId}
            attachment={job.attachment}
            label={picture.label}
            recorded
            square={!job.source_ids?.length}
            result
            parent={job.source_ids?.[0]}
            arriving={picture.arriving}
          />
        </div>
      )}
    </div>
  )
}

/** Cancels the job: off while the call is out; the tile then takes the job the backend answers with. */
function Cancel({ threadId, job, pendingVideo }: { threadId: string; job: Job; pendingVideo?: string }) {
  const { api } = useServices()
  const queryClient = useQueryClient()
  const [out, setOut] = useState(false)
  async function stop(id: string) {
    const answered = tookJob(queryClient, api, threadId, await api.cancelJob(id))
    queryClient.setQueryData(jobKey(id), answered)
    return answered
  }
  async function cancel() {
    setOut(true)
    try {
      const answered = await stop(job.id)
      if (pendingVideo) {
        // If the picture finished before the click reached the server, the video
        // is now independent. Otherwise the server already stopped both.
        if (answered.state === 'done') await stop(pendingVideo)
        else void queryClient.invalidateQueries({ queryKey: jobKey(pendingVideo) })
      }
    } catch {
      // Not cancelled, or not known: the next read says where the job stands.
      void queryClient.invalidateQueries({ queryKey: jobKey(job.id) })
      if (pendingVideo) void queryClient.invalidateQueries({ queryKey: jobKey(pendingVideo) })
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
      {pendingVideo ? 'Cancel both' : job.kind === 'video' && job.source_job_id ? 'Cancel video' : 'Cancel'}
    </button>
  )
}

/**
 * What Splash said once the job ended (its `said`), as its words are drawn, under the job's
 * line. It is not a live region: the job's status (`JobStatus`) already tells a screen reader
 * the job ended. A job seen ending on this screen has its words read aloud in a chat whose
 * answers are (`Voice.speakJob`).
 */
export function JobSaid({ threadId, shown }: { threadId: string; shown: ShownJob }) {
  const { voice } = useServices()
  const { job } = shown
  const [first] = useState(job.state)
  const ended = first !== job.state && job.said !== null
  useEffect(() => {
    if (ended) voice.speakJob(threadId, job.id)
  }, [ended, voice, threadId, job.id])
  if (job.said === null || shown.missing) return null
  return <Markdown text={job.said} />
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
