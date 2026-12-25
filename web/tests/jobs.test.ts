import { QueryClient } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, createApi, readJob } from '../src/core/api'
import {
  announcement,
  endedWords,
  jobHead,
  jobMeta,
  jobPlaces,
  lineState,
  newestJob,
  ownAttachments,
  progressWords,
  settledParts,
  stepShare,
  stepWords,
  waitingWords,
} from '../src/core/jobs'
import { LiveTurns } from '../src/core/live'
import { readEvents } from '../src/core/sse'
import { applyEvent, startTurn } from '../src/core/turn'
import type { Attachment, Job, Part, PictureJob, TurnEvent, VideoJob } from '../src/core/types'
import { jobKey, threadQuery, tookJob } from '../src/services'
import { sse, streamOf } from './helpers'

// A picture being made in the background (web/API.md, the job contract), as the page reads,
// words and draws it.

const picture = (id: string): Attachment => ({ id, kind: 'image', media_type: 'image/png' })

/** A job of the contract, working at step 4 of 9, with any field changed. */
function job(changes: Partial<PictureJob> = {}): PictureJob {
  return {
    id: 'job_1',
    kind: 'picture',
    state: 'working',
    step: 4,
    steps: 9,
    elapsed_s: 33,
    ahead: 0,
    size: 'medium',
    description: 'A red fox asleep in the snow at dusk',
    attachment: null,
    error: null,
    held: null,
    said: null,
    ...changes,
  }
}

const done = (id: string, attachmentId: string) =>
  job({ id, state: 'done', step: 9, elapsed_s: 75, attachment: picture(attachmentId) })

afterEach(() => {
  vi.unstubAllGlobals()
})

describe("a job's words", () => {
  it('says its place in line while it waits', () => {
    expect(waitingWords(0)).toBe('Your picture is next')
    expect(waitingWords(1)).toBe('1 picture ahead of yours')
    expect(waitingWords(2)).toBe('2 pictures ahead of yours')
  })

  it('says the step it is drawing while it works, from its first, and at most its last', () => {
    expect(stepWords(job())).toBe('Step 5 of 9')
    expect(stepWords(job({ step: 0 }))).toBe('Step 1 of 9')
    expect(stepWords(job({ step: 8 }))).toBe('Step 9 of 9')
    expect(stepWords(job({ step: 9 }))).toBe('Step 9 of 9')
    expect(stepWords(job({ step: 12 }))).toBe('Step 9 of 9')
    expect(stepWords(job({ state: 'waiting', step: 0 }))).toBeNull()
    expect(stepWords(job({ state: 'done', step: 9 }))).toBeNull()
  })

  it('fills its line by step', () => {
    expect(stepShare(job({ step: 3, steps: 9 }))).toBeCloseTo(1 / 3)
    expect(stepShare(job({ state: 'waiting', step: 0 }))).toBe(0)
    expect(stepShare(job({ step: 0, steps: 0 }))).toBe(0)
  })

  it("draws one that failed with the backend's sentence, and one cancelled as cancelled", () => {
    expect(endedWords(job({ state: 'failed', error: 'The engine stopped.' }))).toBe('The engine stopped.')
    expect(endedWords(job({ state: 'cancelled' }))).toBe('Cancelled.')
    expect(endedWords(job())).toBeNull()
  })

  it('tells a screen reader its state, not its step', () => {
    expect(announcement(job(), false)).toBe('Making your picture.')
    expect(announcement(job({ step: 7 }), false)).toBe('Making your picture.')
    expect(announcement(job({ state: 'waiting', ahead: 1 }), false)).toBe('1 picture ahead of yours.')
    expect(announcement(done('job_1', 'p'), false)).toBe('Your picture is ready.')
    expect(announcement(job(), true)).toBe('The picture could not be found.')
  })
})

describe('reading jobs', () => {
  const thread = (turns: unknown[]) => {
    vi.stubGlobal('fetch', async () => Response.json({ thread_id: 't', turns }))
    return createApi('').thread('t')
  }

  it('keeps the media hold on chat during an edit, just as for video', async () => {
    for (const kind of ['picture', 'video', 'unknown']) {
      const away = { kind, thread_id: 't', job_id: 'j' }
      vi.stubGlobal('fetch', async () => Response.json({ away }))
      expect((await createApi('').status()).away).toEqual(kind === 'unknown' ? null : away)
    }
  })

  it('reads a turn with no list of jobs as having none', async () => {
    const { turns } = await thread([
      { turn_id: 'a', user: 'Hi', user_attachments: [], parts: [], reply_attachments: [], stopped: null, ending: null },
      { turn_id: 'b', user: 'Hi', user_attachments: [], parts: [], reply_attachments: [], jobs: null, stopped: null },
    ])
    expect(turns.map((turn) => turn.jobs)).toEqual([[], []])
  })

  it('drops a job of a kind or a state the page does not know, as an unknown attachment is', async () => {
    const { turns } = await thread([
      {
        turn_id: 'a',
        user: 'Draw a fox',
        user_attachments: [],
        parts: [],
        reply_attachments: [],
        jobs: [job(), { ...job({ id: 'job_2' }), state: 'paused' }, { ...job({ id: 'job_3' }), kind: 'song' }, null],
        stopped: null,
        ending: null,
      },
    ])
    expect(turns[0].jobs).toEqual([job()])
  })

  it('keeps a picture only on a done job and a sentence only on a failed one', () => {
    expect(readJob(job({ state: 'working', attachment: picture('p'), error: 'x' }))).toMatchObject({
      attachment: null,
      error: null,
    })
    expect(readJob(done('job_1', 'p'))?.attachment).toEqual(picture('p'))
    // A failed job with no sentence still says it failed.
    expect(readJob(job({ state: 'failed', error: null }))?.error).toBe('The picture could not be made.')
  })

  it('reads counts that are not numbers as 0, and a time so far that is not one as none', () => {
    expect(readJob({ ...job(), step: '4', ahead: null, elapsed_s: 'soon' })).toMatchObject({
      step: 0,
      ahead: 0,
      elapsed_s: null,
    })
  })

  it('reads a job and cancels one through the contract, a 404 thrown as missing', async () => {
    const calls: string[] = []
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? 'GET'} ${url}`)
      if (url.endsWith('/gone')) return Response.json({ error: 'not_found' }, { status: 404 })
      return Response.json(url.endsWith('/cancel') ? job({ state: 'cancelled' }) : job())
    })
    const api = createApi('')
    expect(await api.job('job_1')).toEqual(job())
    expect((await api.cancelJob('job_1')).state).toBe('cancelled')
    await expect(api.job('gone')).rejects.toBeInstanceOf(ApiError)
    await expect(api.job('gone')).rejects.toMatchObject({ status: 404 })
    expect(calls.slice(0, 2)).toEqual(['GET /v0/jobs/job_1', 'POST /v0/jobs/job_1/cancel'])
  })

  it('throws on a job read back that the page can not draw, so the last copy stays', async () => {
    vi.stubGlobal('fetch', async () => Response.json({ ...job(), state: 'paused' }))
    await expect(createApi('').job('job_1')).rejects.toThrow(/can not draw/)
  })
})

describe("a live turn's jobs", () => {
  const jobEvent = (id: number, data: unknown) => ({ id, event: 'job', data }) as TurnEvent

  it('takes the job event, and the same job sent again in its place', () => {
    let turn = applyEvent(startTurn('Draw a fox'), jobEvent(1, job({ state: 'waiting', step: 0, elapsed_s: null })))
    turn = applyEvent(turn, jobEvent(2, job({ id: 'job_2', state: 'waiting', ahead: 1 })))
    turn = applyEvent(turn, jobEvent(3, job()))
    expect(turn.jobs.map((j) => [j.id, j.state])).toEqual([
      ['job_1', 'working'],
      ['job_2', 'waiting'],
    ])
  })

  it('does not draw a job event of a kind it does not know', () => {
    const turn = applyEvent(startTurn('Draw a fox'), jobEvent(1, { ...job(), kind: 'song' }))
    expect(turn.jobs).toEqual([])
    expect(turn.lastId).toBe(1)
  })

  it('reads the job event from the stream', async () => {
    const events: TurnEvent[] = []
    for await (const event of readEvents(streamOf([sse(1, 'job', job()), sse(2, 'done', { stopped: null })]))) {
      events.push(event)
    }
    expect(events.map((event) => event.event)).toEqual(['job', 'done'])
  })

  it('starts from the recorded jobs when a running turn is joined; those arrive live after them', () => {
    const api = {
      events: () => new Promise<Response>(() => {}),
    } as unknown as ConstructorParameters<typeof LiveTurns>[0]
    const live = new LiveTurns(api, { turnStarted: vi.fn(), turnEnded: vi.fn(async () => 0), unreachable: vi.fn(), shown: vi.fn(), changed: vi.fn(), undone: vi.fn() })
    live.join('t', { user: 'Draw a fox', user_attachments: [], parts: [], jobs: [job()], steps: [] }, 0)
    expect(live.get('t')?.turn.jobs).toEqual([job()])
    expect(live.get('t')?.seededJobs).toBe(1)
  })
})

describe('which copy of a job is drawn', () => {
  it('follows an edit that switched from Turbo to the standard schedule during setup', () => {
    const turbo = job({ source_ids: ['img'], steps: 8, step: 0 })
    const fallback = { ...turbo, steps: 40 }
    expect(stepWords(newestJob(turbo, fallback))).toBe('Step 1 of 40')
    expect(stepWords(newestJob(fallback, turbo))).toBe('Step 1 of 40')
    expect(stepWords(newestJob(fallback, { ...fallback, step: 8 }))).toBe('Step 9 of 40')
  })

  it('takes an ended job as final, whichever copy it is', () => {
    expect(newestJob(done('job_1', 'p'), job()).state).toBe('done')
    expect(newestJob(job(), job({ state: 'cancelled' })).state).toBe('cancelled')
  })

  it('takes the copy further along otherwise, and the kept one when they are level', () => {
    expect(newestJob(job({ step: 6 }), job({ step: 4 })).step).toBe(6)
    expect(newestJob(job({ step: 4 }), job({ step: 6 })).step).toBe(6)
    expect(newestJob(job({ state: 'waiting', ahead: 0 }), job({ state: 'working', step: 1 })).state).toBe('working')
    expect(newestJob(job({ state: 'waiting', ahead: 1 }), job({ state: 'waiting', ahead: 0 })).ahead).toBe(0)
    const kept = job({ description: 'kept' })
    expect(newestJob(job(), kept)).toBe(kept)
  })
})

describe("a job's line", () => {
  const asked = (kind: 'picture' | 'video', prompt: string, rows: [string, string][]): Part => ({
    type: 'decision',
    decision: {
      request_id: 'call_1',
      kind,
      title: 'Make this?',
      action: 'Make',
      rows: [[kind === 'video' ? 'Video' : 'Picture', prompt], ...rows].map(([label, value]) => ({ label, value, was: null })),
      note: null,
      warning: null,
      needs_press: false,
      done: 'Started',
      not_done: 'Not made',
      failed: "Couldn't start it",
      replaces: null,
      refs: [],
    },
    outcome: 'done',
    undo: null,
  })
  const size: [string, string][] = [
    ['Size', 'Small'],
    ['Quality', 'Normal'],
  ]
  /** A video of the contract, drawing its second piece, with any field changed. */
  const video = (changes: Partial<VideoJob> = {}): VideoJob => ({
    id: 'job_v',
    kind: 'video',
    state: 'working',
    stage: 'drawing',
    step: 13,
    steps: 44,
    elapsed_s: 300,
    ahead: 0,
    description: 'An otter floating on its back in a calm river',
    attachment: null,
    error: null,
    held: null,
    said: null,
    length_s: 15,
    piece: 2,
    pieces: 4,
    ...changes,
  })
  const madeVideo = video({ state: 'done', step: 44, attachment: { id: 'v', kind: 'video', media_type: 'video/mp4' } })
  const seen = (each: Job, missing = false) => ({ job: each, missing })

  it('keeps both jobs at the same approval on the stream and keeps motion out of picture metadata', async () => {
    const still = job()
    const motion = 'Move slowly towards the fox'
    const clip = video({
      description: motion, source_job_id: still.id, state: 'waiting', stage: 'waiting', ahead: 1, step: 0,
    })
    const parts: Part[] = [
      asked('picture', still.description, [...size, ['Motion', motion], ['Length', '15 seconds']]),
      { type: 'text', text: 'After the picture and video.' },
      asked('video', motion, [['Length', '8 seconds']]),
    ]
    let turn = startTurn('Draw a fox and animate it', parts)
    const events = [sse(1, 'job', still), sse(2, 'job', clip), sse(3, 'done', { stopped: null })]
    for await (const event of readEvents(streamOf(events))) turn = applyEvent(turn, event)
    expect(turn.jobs).toEqual([still, clip])
    expect(jobPlaces(parts, [...turn.jobs, video({ description: motion })])).toEqual([0, 0, 2])
    expect(jobMeta(seen(still), parts)).toBe('Small · Normal')
    expect(jobMeta(seen(clip), parts)).toBe('15 seconds')
    expect(jobHead(seen(clip))).toBe('Video queued')
    expect(progressWords(clip)).toBe('Starts when the picture is ready')
    expect(announcement(clip, false)).toContain('when the picture is ready')
    const bound = { ...clip, source_ids: ['frame'] }
    expect(newestJob(bound, clip)).toBe(bound)
    expect(jobHead(seen(bound))).toBe('Animating a picture')
    expect(progressWords(bound)).toBe('Waiting')
    expect(jobHead(seen({ ...clip, state: 'failed' }))).toBe('Video not made')
    expect(jobHead(seen({ ...clip, state: 'cancelled' }))).toBe('Video not made')
    expect(progressWords({ ...clip, state: 'cancelled' })).toBeNull()
  })

  it('says what became of what is made, in its kind’s words', () => {
    expect(jobHead(seen(job({ state: 'waiting' })))).toBe('Drawing a picture')
    expect(jobHead(seen(job()))).toBe('Drawing a picture')
    expect(jobHead(seen(done('a', 'p')))).toBe('Picture ready')
    expect(jobHead(seen(job({ state: 'failed', error: 'No.' })))).toBe('Picture not drawn')
    expect(jobHead(seen(job({ state: 'cancelled' })))).toBe('Picture not drawn')
    expect(jobHead(seen(job(), true))).toBe('Picture not drawn')
    expect(jobHead(seen(video({ state: 'waiting', stage: 'waiting' })))).toBe('Making a video')
    expect(jobHead(seen(video()))).toBe('Making a video')
    expect(jobHead(seen(madeVideo))).toBe('Video ready')
    expect(jobHead(seen(video({ state: 'failed', error: 'No.' })))).toBe('Video not made')
    expect(jobHead(seen(video({ state: 'cancelled' })))).toBe('Video not made')
    // Done with nothing to show is not made.
    expect(lineState(seen(video({ state: 'done' })))).toBe('lost')
  })

  it('names what its card named besides the prompt, never the prompt; else its own size or length', () => {
    const prompt = job().description
    expect(jobMeta(seen(job()), [{ type: 'text', text: 'A fox, coming up.' }, asked('picture', prompt, size)])).toBe('Small · Normal')
    expect(jobMeta(seen(done('a', 'p')), [asked('picture', prompt, [['Size', 'Large'], ['Quality', 'Quick']])])).toBe(
      'Large · Quick',
    )
    // The card of another job of the turn is not this one's.
    expect(jobMeta(seen(job()), [asked('picture', 'A lighthouse at dusk', size)])).toBe('Medium')
    expect(jobMeta(seen(job()), [asked('video', prompt, [['Length', '8 seconds']])])).toBe('Medium')
    expect(jobMeta(seen(job()), [])).toBe('Medium')
    expect(jobMeta(seen(video()), [asked('video', video().description, [['Length', '8 seconds']])])).toBe('8 seconds')
    expect(jobMeta(seen(madeVideo), [])).toBe('15 seconds')
  })

  it('says why, when it was not made, unless what Splash said under it says so', () => {
    const prompt = job().description
    const parts = [asked('picture', prompt, size)]
    const failed = job({ state: 'failed', error: 'The picture could not be made.' })
    expect(jobMeta(seen({ ...failed, said: "I couldn't draw that picture: the picture could not be made." }), parts)).toBeNull()
    expect(
      jobMeta(seen({ ...madeVideo, state: 'failed', attachment: null, error: 'No.', said: "I couldn't make that video: no." }), []),
    ).toBeNull()
    // With no sentence of Splash's, the line says why itself.
    expect(jobMeta(seen(failed), parts)).toBe('The picture could not be made.')
    expect(jobMeta(seen(job({ state: 'cancelled' })), parts)).toBe('Cancelled.')
    expect(jobMeta(seen(job(), true), parts)).toBe('The picture could not be found.')
    expect(jobMeta(seen(video({ state: 'failed', error: 'The video could not be made.' })), [])).toBe(
      'The video could not be made.',
    )
    expect(jobMeta(seen(video({ state: 'done' })), [])).toBe('The video could not be found.')
  })

  it('says where it is while it waits or is made, and nothing once it has ended', () => {
    expect(progressWords(job({ state: 'waiting', ahead: 1 }))).toBe('1 picture ahead of yours')
    expect(progressWords(job())).toBe('Step 5 of 9')
    expect(progressWords(video({ state: 'waiting', stage: 'waiting' }))).toBe('Waiting')
    expect(progressWords(video())).toBe('Drawing · piece 2 of 4 · step 3 of 11')
    expect(progressWords(done('a', 'p'))).toBeNull()
    expect(progressWords(madeVideo)).toBeNull()
  })

  it('says what a job first in line waits for before it starts, and its place in line behind others', () => {
    expect(progressWords(job({ state: 'waiting', held: 'turn' }))).toBe('Starting after Splash finishes answering')
    expect(progressWords(job({ state: 'waiting', held: 'speech' }))).toBe('Starting after Splash finishes speaking')
    expect(progressWords(video({ state: 'waiting', stage: 'waiting', held: 'speech' }))).toBe(
      'Starting after Splash finishes speaking',
    )
    expect(progressWords(job({ state: 'waiting', ahead: 2, held: 'turn' }))).toBe('2 pictures ahead of yours')
  })

  it('reads why a job waits only while it waits, and what Splash says only once it ended', () => {
    expect(readJob(job({ state: 'waiting', held: 'speech' }))?.held).toBe('speech')
    expect(readJob({ ...job({ state: 'waiting' }), held: 'later' })?.held).toBeNull()
    expect(readJob(job({ state: 'working', held: 'turn' }))?.held).toBeNull()
    const ready = 'Your picture is ready.'
    expect(readJob({ ...done('a', 'p'), said: ready })?.said).toBe(ready)
    expect(readJob(job({ state: 'working', said: ready }))?.said).toBeNull()
    expect(readJob({ ...job({ state: 'done' }), said: undefined })?.said).toBeNull()
  })
})

describe('what Splash said once a job ended', () => {
  it('is not one of the turn parts, so a recorded holding sentence still goes and the line stays', () => {
    const parts: Part[] = [{ type: 'text', text: "I'm on it." }]
    const ended = { ...done('a', 'p'), said: 'Your picture is ready.' }
    expect(settledParts(parts, [{ job: ended, missing: false }])).toEqual([])
    expect(ended.said).toBe('Your picture is ready.')
  })
})

describe('the words that held a picture turn', () => {
  const text = (words: string): Part => ({ type: 'text', text: words })
  const seen = (each: PictureJob, missing = false) => ({ job: each, missing })

  it('are left out once its pictures have ended, whichever way', () => {
    for (const each of [seen(done('a', 'p')), seen(job({ state: 'failed', error: 'No.' })), seen(job({ state: 'cancelled' })), seen(job(), true)]) {
      expect(settledParts([text("I'm on it.")], [each])).toEqual([])
    }
    expect(settledParts([text('Your picture is in line behind another one.')], [seen(done('a', 'p'))])).toEqual([])
    expect(settledParts([text('Your picture is in line behind 3 others.')], [seen(done('a', 'p'))])).toEqual([])
  })

  it('stay while a picture of the turn is in line or drawn', () => {
    const parts = [text("I'm on it.")]
    expect(settledParts(parts, [seen(job())])).toBe(parts)
    expect(settledParts(parts, [seen(job({ state: 'waiting' }))])).toBe(parts)
    expect(settledParts(parts, [seen(done('a', 'p')), seen(job({ id: 'b' }))])).toBe(parts)
  })

  it("keep the model's own words, and a turn with no picture keeps them all", () => {
    const own = text("I'm on it. It will be a watercolour.")
    expect(settledParts([own, text('Here is your fox.')], [seen(done('a', 'p'))])).toEqual([own, text('Here is your fox.')])
    const parts = [text("I'm on it.")]
    expect(settledParts(parts, [])).toBe(parts)
  })
})

describe('where what a job made goes', () => {
  it("leaves what a job made out of the answer's attachments, which the chat lists once read again", () => {
    const own = picture('own')
    const film: Attachment = { id: 'v', kind: 'video', media_type: 'video/mp4' }
    const made = { ...job({ id: 'c', kind: 'picture' }), state: 'done' as const }
    expect(ownAttachments([own], [done('a', 'p'), job({ id: 'b' })])).toEqual([own])
    expect(ownAttachments([own, picture('p'), film], [done('a', 'p'), { ...made, attachment: film }])).toEqual([own])
    expect(ownAttachments([own, picture('p')], [job()])).toEqual([own, picture('p')])
  })
})

describe("where a job's line goes in its turn", () => {
  const text = (words: string): Part => ({ type: 'text', text: words })
  const card = (prompt: string, outcome: 'done' | 'declined' = 'done', kind: 'picture' | 'video' = 'picture'): Part => ({
    type: 'decision',
    decision: {
      request_id: `call_${prompt}`,
      kind,
      title: 'Make this?',
      action: 'Make',
      rows: [{ label: 'Picture', value: prompt, was: null }],
      note: null,
      warning: null,
      needs_press: false,
      done: 'Started',
      not_done: 'Not made',
      failed: "Couldn't start it",
      replaces: null,
      refs: [],
    },
    outcome,
    undo: null,
  })

  it('takes the place of the card it was started from, after the words written before it', () => {
    const fox = job({ id: 'a', description: 'A fox' })
    expect(jobPlaces([text('A fox, coming up.'), card('A fox')], [fox])).toEqual([1])
  })

  it('keeps each job of a turn at its own card, in order, each card taken once', () => {
    const fox = job({ id: 'a', description: 'A fox' })
    const owl = job({ id: 'b', description: 'An owl' })
    const again = job({ id: 'c', description: 'A fox' })
    const parts = [text('First a fox.'), card('A fox'), text('Then an owl.'), card('An owl'), card('A fox')]
    expect(jobPlaces(parts, [fox, owl, again])).toEqual([1, 3, 4])
  })

  it('goes after the parts when no card said yes to of its kind is its own', () => {
    const fox = job({ id: 'a', description: 'A fox' })
    expect(jobPlaces([card('A fox', 'declined')], [fox])).toEqual([-1])
    expect(jobPlaces([card('A fox', 'done', 'video')], [fox])).toEqual([-1])
    expect(jobPlaces([text('Here.')], [fox])).toEqual([-1])
  })
})

describe('a job read that ends it', () => {
  it('reads the chat again once, when it moves the job from working to an end', async () => {
    const queryClient = new QueryClient()
    const api = createApi('')
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries')
    queryClient.setQueryData(jobKey('job_1'), job())

    tookJob(queryClient, api, 't', job({ step: 5 }))
    expect(invalidate).not.toHaveBeenCalled()

    tookJob(queryClient, api, 't', done('job_1', 'p'))
    expect(invalidate).toHaveBeenCalledTimes(1)
    expect(invalidate).toHaveBeenCalledWith({ queryKey: threadQuery(api, 't').queryKey })

    // Kept as ended, a later read of it ended reads nothing again.
    queryClient.setQueryData(jobKey('job_1'), done('job_1', 'p'))
    tookJob(queryClient, api, 't', done('job_1', 'p'))
    expect(invalidate).toHaveBeenCalledTimes(1)
  })
})
