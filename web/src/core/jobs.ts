import type { Attachment, Job, JobHold, Part, VideoJob, VideoStage } from './types'

/**
 * A picture or a video being made in the background (web/API.md, the job contract): what
 * its line says, which copy of it is the newest, and where its line goes in the answer:
 * at the place of the card it was started from, with what it made under it.
 */

/** How often a job that is waiting or working is read again. */
export const POLL_MS = 1000

/** A job still in line or being made; any other has ended for good. */
export const isActive = (job: Job): boolean => job.state === 'waiting' || job.state === 'working'

/** A waiting animation acquires its source when the picture finishes. An edit can
 * fall back from 8 to 40 steps during setup, even before a first step completes. */
function progress(job: Job): [number, number, number, number] {
  if (job.state === 'waiting') return [0, -job.ahead, job.source_ids?.length ?? 0, 0]
  if (job.state === 'working') return [1, job.steps, job.step, job.elapsed_s ?? 0]
  return [2, 0, 0, 0]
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

/**
 * The answer's attachments as drawn above its text: those no job made. What a done job
 * made is in the turn's `reply_attachments` too once the chat is read again; it is drawn
 * under the job's line, from the job, before that read and after it.
 */
export function ownAttachments(attachments: Attachment[], jobs: Job[]): Attachment[] {
  const made = new Set(jobs.flatMap((job) => (job.attachment ? [job.attachment.id] : [])))
  return made.size > 0 ? attachments.filter((attachment) => !made.has(attachment.id)) : attachments
}

/**
 * Whether `part` is the card `job` was started from: the turn's question of the job's
 * kind, said yes to (`done`), whose first row, the prompt, is the job's description.
 */
const startedFrom = (part: Part, job: Job): boolean =>
  part.type === 'decision' &&
  part.outcome === 'done' &&
  part.decision.kind === job.kind &&
  part.decision.rows[0]?.value === job.description

/**
 * Where each job's line goes among the turn's parts, so the turn reads in the order things
 * happened: the index of the card it was started from (each card taken by one job, in the
 * jobs' order), whose place it takes; -1 for a job with no such card, drawn after the parts.
 */
export function jobPlaces(parts: Part[], jobs: Job[]): number[] {
  const taken = new Set<number>()
  const pictures = new Map<string, number>()
  return jobs.map((job) => {
    // The paired animation follows its picture at the same approval, even after a reload.
    if (job.kind === 'video' && job.source_job_id) return pictures.get(job.source_job_id) ?? -1
    const at = parts.findIndex((part, index) => !taken.has(index) && startedFrom(part, job))
    if (at >= 0) taken.add(at)
    if (job.kind === 'picture') pictures.set(job.id, at)
    return at
  })
}

/** A generated first frame is still pending. Existing-picture animations have it from the start. */
export const awaitsPicture = (job: Job): boolean =>
  job.kind === 'video' && !!job.source_job_id && job.state === 'waiting' && !job.source_ids?.length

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
const STAGE_WORDS: Record<VideoStage, string> = {
  waiting: 'Waiting',
  reading: 'Reading the prompt',
  drawing: 'Drawing',
  sharpening: 'Sharpening',
  sound: 'Adding sound',
  joining: 'Joining the pieces',
}

/** A video job's stage in words: "Waiting" while it is in line, whatever its stage says. */
const stageWords = (job: VideoJob): string => STAGE_WORDS[job.state === 'waiting' ? 'waiting' : job.stage]

/**
 * Where a working video is: the piece being made and the step of that piece being drawn
 * ("piece 2 of 4 · step 3 of 11" once 2 of its steps are finished), at most its last. A
 * piece's sound is added once all its steps are finished, while the backend's `step`
 * already counts them, so its `piece` names the next one: then, and while the pieces are
 * joined, it is the piece whose steps are all finished. `null` for one not working, or
 * whose pieces are not known.
 */
function videoDetail(job: VideoJob): string | null {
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
const lengthWords = (seconds: number): string => (seconds === 1 ? '1 second' : `${seconds} seconds`)

/** The line a job that ended without what it made is drawn as, or `null` for any other. */
export function endedWords(job: Job): string | null {
  if (job.state === 'failed') return job.error
  if (job.state === 'cancelled') return 'Cancelled.'
  return null
}

/** The sentence of a job the backend no longer knows (404), by its kind. */
const missingWords = (job: Job): string =>
  job.kind === 'video' ? 'The video could not be found.' : 'The picture could not be found.'

/**
 * What a screen reader is told when a job changes on screen: its state, not each step or
 * stage. The start needs no line: the reply, or the card asked before it, says it.
 */
export function announcement(job: Job, missing: boolean): string {
  if (missing) return missingWords(job)
  if (job.kind === 'picture' && job.source_ids?.length) {
    if (job.state === 'working') return 'Editing your picture.'
    if (job.state === 'done') return 'Your edit is ready.'
  }
  if (awaitsPicture(job)) return 'Your video will start when the picture is ready.'
  const video = job.kind === 'video'
  if (job.state === 'waiting') return video ? 'Your video is waiting.' : `${waitingWords(job.ahead)}.`
  if (job.state === 'working') return video ? 'Making your video.' : 'Making your picture.'
  if (job.state === 'done') return video ? 'Your video is ready.' : 'Your picture is ready.'
  return endedWords(job) ?? ''
}

/** A job as the page shows it: `missing` once the backend no longer knows it (404). */
export interface Seen {
  job: Job
  missing: boolean
}

/**
 * Where a job's line stands: `active` while it waits or is made, `made` once done with what
 * it made, `lost` once it ended without it (failed, cancelled, no longer known, or done
 * with nothing to show).
 */
export type LineState = 'active' | 'made' | 'lost'

export function lineState({ job, missing }: Seen): LineState {
  if (missing) return 'lost'
  if (isActive(job)) return 'active'
  return job.state === 'done' && job.attachment !== null ? 'made' : 'lost'
}

/** The first words of a job's line, by its kind and where it stands. */
const HEADS: Record<Job['kind'], Record<LineState, string>> = {
  picture: { active: 'Drawing a picture', made: 'Picture ready', lost: 'Picture not drawn' },
  video: { active: 'Making a video', made: 'Video ready', lost: 'Video not made' },
}

/** A job's line, its first words: what became of what it makes. */
const EDIT_HEADS = { active: 'Editing a picture', made: 'Edit ready', lost: 'Edit not made' }
const ANIMATE_HEADS = { active: 'Animating a picture', made: 'Video ready', lost: 'Video not made' }

export const jobHead = (seen: Seen): string => {
  const job = seen.job
  if (!seen.missing && awaitsPicture(job)) return 'Video queued'
  const heads = job.source_ids?.length
    ? job.kind === 'video' ? ANIMATE_HEADS : EDIT_HEADS
    : HEADS[job.kind]
  return heads[lineState(seen)]
}

/**
 * A job's line, its quiet words: why it was not made, or else what its card named besides
 * the prompt ("Small · Normal" for a picture, "15 seconds" for a video). Its card is the
 * turn's question of the job's kind whose first row, the prompt, is the job's description;
 * with none, the job's own size or length. `null` for a failed job with Splash's sentence:
 * that sentence, under the line, says why, so the line does not say it again.
 */
export function jobMeta(seen: Seen, parts: Part[]): string | null {
  const { job, missing } = seen
  if (lineState(seen) === 'lost') {
    if (!missing && job.state === 'failed' && job.said !== null) return null
    return (missing ? null : endedWords(job)) ?? missingWords(job)
  }
  if (job.kind === 'picture' && job.source_ids?.length) return null
  if (job.kind === 'video' && job.source_job_id) return lengthWords(job.length_s)
  for (const part of parts) {
    if (part.type !== 'decision' || part.decision.kind !== job.kind) continue
    const [prompt, ...rest] = part.decision.rows
    if (prompt?.value === job.description) {
      // A shared card also carries the motion and duration. They belong to the video.
      const details = job.kind === 'picture' ? rest.slice(0, 2) : rest
      return details.map((row) => row.value).join(' · ')
    }
  }
  return job.kind === 'video' ? lengthWords(job.length_s) : job.size.charAt(0).toUpperCase() + job.size.slice(1)
}

/** What a job first in line waits for before it starts, in words. */
const HELD_WORDS: Record<JobHold, string> = {
  turn: 'Starting after Splash finishes answering',
  speech: 'Starting after Splash finishes speaking',
}

/**
 * Where a job that waits or is made is, in words: what it waits for when it is first in
 * line and held, else a picture's place in line or its step ("Step 5 of 9"), a video's
 * stage and, while it works, its piece and step ("Drawing · piece 2 of 4 · step 3 of 11").
 * `null` for a job that has ended.
 */
export function progressWords(job: Job): string | null {
  if (!isActive(job)) return null
  if (awaitsPicture(job)) return 'Starts when the picture is ready'
  if (job.state === 'waiting' && job.ahead === 0 && job.held !== null) return HELD_WORDS[job.held]
  if (job.kind === 'picture') return job.state === 'waiting' ? waitingWords(job.ahead) : stepWords(job)
  const detail = job.state === 'working' ? videoDetail(job) : null
  return detail === null ? stageWords(job) : `${stageWords(job)} · ${detail}`
}

/**
 * The sentences that held a picture's turn in chats recorded while the picture tool ended
 * its turn with words of its own (web/API.md, "What Splash says once it ended"): words that
 * hold only until the picture has ended. The tool writes none: the job's line says where
 * the picture is.
 */
const HOLDING = /^(?:I'm on it\.|Your picture is in line behind (?:another one|\d+ others)\.)$/

/**
 * A turn's parts as drawn under its jobs: once the turn's jobs have all ended (done,
 * failed, cancelled, or no longer known), a text part that is only a holding sentence is
 * left out, so what was made and its line are the answer. Any other words stay, and a
 * turn with no job, or one still waiting or being made, keeps them all.
 */
export function settledParts(parts: Part[], jobs: readonly Seen[]): Part[] {
  const ended = jobs.length > 0 && jobs.every((seen) => lineState(seen) !== 'active')
  if (!ended) return parts
  return parts.filter((part) => part.type !== 'text' || !HOLDING.test(part.text.trim()))
}
