import type { Attachment, Job, VideoJob, VideoStage } from './types'

/**
 * A picture or a video being made in the background (web/API.md, the job contract): what
 * its tile says, which copy of it is the newest, and where what it made goes once it is
 * made: a picture among the answer's attachments, a video in its own tile.
 */

/** How often a job that is waiting or working is read again. */
export const POLL_MS = 1000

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

/** A picture job that is done: its picture is drawn among the answer's attachments, not in a tile. */
const madePicture = (job: Job): boolean => job.kind === 'picture' && job.state === 'done'

/** The jobs that have a tile: every one but the pictures done. A done video plays in its tile. */
export const tiledJobs = (jobs: Job[]): Job[] => jobs.filter((job) => !madePicture(job))

/** The ids of the pictures the jobs made. */
export const madePictures = (jobs: Job[]): ReadonlySet<string> =>
  new Set(jobs.flatMap((job) => (madePicture(job) && job.attachment ? [job.attachment.id] : [])))

/**
 * The answer's attachments as drawn above its text: a done picture job's picture is in the
 * turn's `reply_attachments` once the chat is read again, and is added after them until
 * then; a done video job's video is in its tile, so it is left out here.
 */
export function withMadePictures(attachments: Attachment[], jobs: Job[]): Attachment[] {
  const videos = new Set(
    jobs.flatMap((job) => (job.kind === 'video' && job.state === 'done' && job.attachment ? [job.attachment.id] : [])),
  )
  const shown = videos.size > 0 ? attachments.filter((attachment) => !videos.has(attachment.id)) : attachments
  const listed = new Set(shown.map((attachment) => attachment.id))
  const made = jobs.flatMap((job) =>
    madePicture(job) && job.attachment && !listed.has(job.attachment.id) ? [job.attachment] : [],
  )
  return made.length > 0 ? [...shown, ...made] : shown
}

/** A waiting picture's line: "Your picture is next", or how many are ahead of it. */
export function waitingWords(ahead: number): string {
  if (ahead <= 0) return 'Your picture is next'
  return ahead === 1 ? '1 picture ahead of yours' : `${ahead} pictures ahead of yours`
}

/**
 * The step a working picture is drawing ("Step 5 of 9" once 4 are finished, "Step 1 of 9"
 * from its start), at most its last: the step the assistant names too. `null` for one not working.
 */
export function stepWords(job: Job): string | null {
  if (job.state !== 'working' || job.steps < 1) return null
  return `Step ${Math.min(Math.max(job.step, 0) + 1, job.steps)} of ${job.steps}`
}

/** How much of a working job is done, from 0 to 1, by its step (a video's across all its pieces). */
export function stepShare(job: Job): number {
  if (job.state !== 'working' || job.steps < 1) return 0
  return Math.min(Math.max(job.step / job.steps, 0), 1)
}

/** What a video job is doing, in words. */
export const STAGE_WORDS: Record<VideoStage, string> = {
  waiting: 'Waiting',
  reading: 'Reading the prompt',
  drawing: 'Drawing',
  sharpening: 'Sharpening',
  sound: 'Adding sound',
  joining: 'Joining the pieces',
}

/** A video job's stage in words: "Waiting" while it is in line, whatever its stage says. */
export const stageWords = (job: VideoJob): string => STAGE_WORDS[job.state === 'waiting' ? 'waiting' : job.stage]

/**
 * Where a working video is: the piece being made and the step of that piece being drawn
 * ("piece 2 of 4 · step 3 of 11" once 2 of its steps are finished), at most its last. A
 * piece's sound is added once all its steps are finished, while the backend's `step`
 * already counts them, so its `piece` names the next one: then, and while the pieces are
 * joined, it is the piece whose steps are all finished. `null` for one not working, or
 * whose pieces are not known.
 */
export function videoDetail(job: VideoJob): string | null {
  const { pieces, steps } = job
  if (job.state !== 'working' || pieces < 1 || steps < pieces) return null
  const per = Math.floor(steps / pieces)
  const step = Math.min(Math.max(job.step, 0), steps)
  const finishing = job.stage === 'sound' || job.stage === 'joining'
  const piece = finishing ? Math.max(Math.ceil(step / per), 1) : Math.min(Math.max(job.piece, 1), pieces)
  const within = finishing ? per : Math.min(Math.max(step - (piece - 1) * per, 0) + 1, per)
  return `piece ${piece} of ${pieces} · step ${within} of ${per}`
}

/** A video's length in words: "15 seconds". */
export const lengthWords = (seconds: number): string => (seconds === 1 ? '1 second' : `${seconds} seconds`)

/** The line a job that ended without what it made is drawn as, or `null` for any other. */
export function endedWords(job: Job): string | null {
  if (job.state === 'failed') return job.error
  if (job.state === 'cancelled') return 'Cancelled.'
  return null
}

/** The sentence of a job the backend no longer knows (404), by its kind. */
export const missingWords = (job: Job): string =>
  job.kind === 'video' ? 'The video could not be found.' : 'The picture could not be found.'

/**
 * What a screen reader is told when a job changes on screen: its state, not each step or
 * stage. The start needs no line: the reply, or the card asked before it, says it.
 */
export function announcement(job: Job, missing: boolean): string {
  if (missing) return missingWords(job)
  const video = job.kind === 'video'
  if (job.state === 'waiting') return video ? 'Your video is waiting.' : `${waitingWords(job.ahead)}.`
  if (job.state === 'working') return video ? 'Making your video.' : 'Making your picture.'
  if (job.state === 'done') return video ? 'Your video is ready.' : 'Your picture is ready.'
  return endedWords(job) ?? ''
}
