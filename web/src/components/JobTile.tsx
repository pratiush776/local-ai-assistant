import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  announcement,
  endedWords,
  MISSING_WORDS,
  secondsLeft,
  stepShare,
  stepWords,
  timeLeftWords,
  waitingWords,
} from '../core/jobs'
import type { Job } from '../core/types'
import { jobKey, tookJob, useServices, type ShownJob } from '../services'

/** The tick of the time left between two reads. */
const TICK_MS = 1000

interface Props {
  threadId: string
  shown: ShownJob
  /** Its turn's event brought it while this screen shows it: it rises in. */
  arriving: boolean
}

/**
 * A picture being made: quiet, like the working line, under the answer's text. While it
 * waits, its place in line; while it works, its step, the time left and a thin line that
 * fills by step; either way what is being made, one line, and Cancel. One that failed or
 * was cancelled is one line, as a turn's ending is.
 */
export function JobTile({ threadId, shown, arriving }: Props) {
  const { job, missing } = shown
  const ended = missing ? MISSING_WORDS : endedWords(job)
  if (ended !== null) {
    return <p className="py-1 text-meta wrap-anywhere text-ink-muted">{ended}</p>
  }
  const step = stepWords(job)
  const working = job.state === 'working'
  return (
    <div
      role="group"
      aria-label="A picture being made"
      className={`flex w-full max-w-96 flex-col gap-2 ${
        arriving
          ? 'transition-[opacity,translate] duration-(--motion-base) ease-out starting:translate-y-2 starting:opacity-0'
          : ''
      }`}
    >
      <div className="flex items-center gap-3">
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-baseline gap-x-2 text-status text-ink">
            <span>{working ? 'Making your picture' : waitingWords(job.ahead)}</span>
            {working && (step !== null || job.elapsed_s !== null) && (
              <span className="text-meta text-ink-muted">
                {step}
                {step !== null && job.elapsed_s !== null && ' · '}
                {job.elapsed_s !== null && <TimeLeft job={job} />}
              </span>
            )}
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
 * The time left in words, from the job's last read, counted down here between reads
 * (`secondsLeft` stops the count a little past the read, so it never runs ahead of the
 * backend for long).
 */
function TimeLeft({ job }: { job: Job }) {
  // The ticks since the read that gave this time; a read with a new time starts them again.
  const [since, setSince] = useState({ elapsed: job.elapsed_s, ticks: 0 })
  if (since.elapsed !== job.elapsed_s) setSince({ elapsed: job.elapsed_s, ticks: 0 })
  useEffect(() => {
    const timer = setInterval(() => setSince((s) => ({ ...s, ticks: s.ticks + 1 })), TICK_MS)
    return () => clearInterval(timer)
  }, [job.elapsed_s])
  const left = secondsLeft(job, (since.ticks * TICK_MS) / 1000)
  return left === null ? null : <>{timeLeftWords(left)}</>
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
 * goes. Empty until then: the reply says the start.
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
