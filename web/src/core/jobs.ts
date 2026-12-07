import type { Attachment, Job } from './types'

/**
 * A picture being made in the background (web/API.md, the job contract): what its tile
 * says, which copy of it is the newest, and where its picture goes once it is made.
 */

/** How often a job that is waiting or working is read again. */
export const POLL_MS = 1000

/**
 * How far past its last read the page counts a job's time on by itself, in seconds: a
 * little more than one read apart, so the count goes on between reads and stops soon
 * after the reads do.
 */
export const COUNT_AHEAD_S = 2

/** A job still in line or being made; any other has ended for good. */
export const isActive = (job: Job): boolean => job.state === 'waiting' || job.state === 'working'

/** How far a job has come: in line (nearer the front is further), working (by step, then time), ended. */
function progress(job: Job): [number, number, number] {
  if (job.state === 'waiting') return [0, -job.ahead, 0]
  if (job.state === 'working') return [1, job.step, job.elapsed_s ?? 0]
  return [2, 0, 0]
}

/**
 * The newer of two copies of a job: the one read with the chat or sent with the turn
 * (`read`), and the one the page keeps from its own reads and cancels (`kept`). An ended
 * job is final; otherwise the one further along wins, and `kept` when they are level.
 */
export function newestJob(read: Job, kept: Job): Job {
  const [a, b] = [progress(read), progress(kept)]
  for (let i = 0; i < a.length; i++) {
    if (a[i] !== b[i]) return a[i] > b[i] ? read : kept
  }
  return kept
}

/** The jobs that have a tile: every one but those done, whose picture is in the answer. */
export const tiledJobs = (jobs: Job[]): Job[] => jobs.filter((job) => job.state !== 'done')

/** The ids of the pictures the jobs made. */
export const madePictures = (jobs: Job[]): ReadonlySet<string> =>
  new Set(jobs.flatMap((job) => (job.state === 'done' && job.attachment ? [job.attachment.id] : [])))

/**
 * The answer's attachments with the pictures its jobs made: a done job's picture is in the
 * turn's `reply_attachments` once the chat is read again, and is added after them until then.
 */
export function withMadePictures(attachments: Attachment[], jobs: Job[]): Attachment[] {
  const listed = new Set(attachments.map((attachment) => attachment.id))
  const made = jobs.flatMap((job) =>
    job.state === 'done' && job.attachment && !listed.has(job.attachment.id) ? [job.attachment] : [],
  )
  return made.length > 0 ? [...attachments, ...made] : attachments
}

/** A waiting job's line: "Your picture is next", or how many are ahead of it. */
export function waitingWords(ahead: number): string {
  if (ahead <= 0) return 'Your picture is next'
  return ahead === 1 ? '1 picture ahead of yours' : `${ahead} pictures ahead of yours`
}

/** A working job's step ("Step 4 of 9"); `null` before its first step. */
export function stepWords(job: Job): string | null {
  if (job.step < 1 || job.steps < 1) return null
  return `Step ${Math.min(job.step, job.steps)} of ${job.steps}`
}

/** How much of a working job is done, from 0 to 1, by its step. */
export function stepShare(job: Job): number {
  if (job.state !== 'working' || job.steps < 1) return 0
  return Math.min(Math.max(job.step / job.steps, 0), 1)
}

/**
 * The seconds a working job has left, `sinceReadS` seconds after it was read: its expected
 * duration less its time so far, counted on past the read by at most `COUNT_AHEAD_S`.
 * `null` for a job that is not working or has no time yet.
 */
export function secondsLeft(job: Job, sinceReadS: number): number | null {
  if (job.state !== 'working' || job.elapsed_s === null) return null
  return job.about_s - job.elapsed_s - Math.min(Math.max(sinceReadS, 0), COUNT_AHEAD_S)
}

/**
 * Time left in words: "about 40 seconds left" to the nearest 5 seconds, "about a minute
 * left" and "about 3 minutes left" to the nearest minute from a minute on, and never under
 * "a few seconds left".
 */
export function timeLeftWords(seconds: number): string {
  const rounded = Math.round(seconds / 5) * 5
  if (rounded <= 5) return 'a few seconds left'
  if (rounded < 60) return `about ${rounded} seconds left`
  const minutes = Math.max(1, Math.round(seconds / 60))
  return minutes === 1 ? 'about a minute left' : `about ${minutes} minutes left`
}

/** The line a job that ended without its picture is drawn as, or `null` for any other. */
export function endedWords(job: Job): string | null {
  if (job.state === 'failed') return job.error
  if (job.state === 'cancelled') return 'Cancelled.'
  return null
}

/** The sentence of a job the backend no longer knows (404). */
export const MISSING_WORDS = 'The picture could not be found.'

/**
 * What a screen reader is told when a job changes on screen: its state, not each step.
 * The start needs no line: the reply says it.
 */
export function announcement(job: Job, missing: boolean): string {
  if (missing) return MISSING_WORDS
  if (job.state === 'waiting') return `${waitingWords(job.ahead)}.`
  if (job.state === 'working') return 'Making your picture.'
  if (job.state === 'done') return 'Your picture is ready.'
  return endedWords(job) ?? ''
}
