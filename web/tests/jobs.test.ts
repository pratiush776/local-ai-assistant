import { QueryClient } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, createApi, readJob } from '../src/core/api'
import {
  announcement,
  COUNT_AHEAD_S,
  endedWords,
  madePictures,
  newestJob,
  secondsLeft,
  stepShare,
  stepWords,
  tiledJobs,
  timeLeftWords,
  waitingWords,
  withMadePictures,
} from '../src/core/jobs'
import { LiveTurns } from '../src/core/live'
import { readEvents } from '../src/core/sse'
import { applyEvent, startTurn } from '../src/core/turn'
import type { Attachment, Job, TurnEvent } from '../src/core/types'
import { jobKey, threadQuery, tookJob } from '../src/services'
import { sse, streamOf } from './helpers'

// A picture being made in the background (web/API.md, the job contract), as the page reads,
// words and draws it.

const picture = (id: string): Attachment => ({ id, kind: 'image', media_type: 'image/png' })

/** A job of the contract, working at step 4 of 9, with any field changed. */
function job(changes: Partial<Job> = {}): Job {
  return {
    id: 'job_1',
    kind: 'picture',
    state: 'working',
    step: 4,
    steps: 9,
    about_s: 75,
    elapsed_s: 33,
    ahead: 0,
    size: 'medium',
    description: 'A red fox asleep in the snow at dusk',
    attachment: null,
    error: null,
    ...changes,
  }
}

const done = (id: string, attachmentId: string) =>
  job({ id, state: 'done', step: 9, elapsed_s: 75, attachment: picture(attachmentId) })

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('the time left', () => {
  it.each([
    [42, 'about 40 seconds left'],
    [38, 'about 40 seconds left'],
    [12, 'about 10 seconds left'],
    [8, 'about 10 seconds left'],
    [7, 'a few seconds left'],
    [3, 'a few seconds left'],
    [0, 'a few seconds left'],
    // A job that runs past its expected time never says less.
    [-20, 'a few seconds left'],
    [57, 'about 55 seconds left'],
    [58, 'about a minute left'],
    [75, 'about a minute left'],
    [89, 'about a minute left'],
    [90, 'about 2 minutes left'],
    [200, 'about 3 minutes left'],
  ])('%s seconds read "%s"', (seconds, words) => {
    expect(timeLeftWords(seconds)).toBe(words)
  })

  it('is the expected duration less the time so far, counted down between reads', () => {
    const working = job({ about_s: 75, elapsed_s: 33 })
    expect(secondsLeft(working, 0)).toBe(42)
    expect(secondsLeft(working, 1)).toBe(41)
    expect(secondsLeft(working, 2)).toBe(40)
  })

  it('never counts down further than a little past the last read', () => {
    const working = job({ about_s: 75, elapsed_s: 33 })
    expect(COUNT_AHEAD_S).toBe(2)
    expect(secondsLeft(working, 3)).toBe(40)
    expect(secondsLeft(working, 60)).toBe(40)
    // A read with a new time starts the count from it again.
    expect(secondsLeft(job({ elapsed_s: 41 }), 0)).toBe(34)
  })

  it('is not there before the job works, nor once it has ended', () => {
    expect(secondsLeft(job({ state: 'waiting', elapsed_s: null }), 0)).toBeNull()
    expect(secondsLeft(job({ elapsed_s: null }), 0)).toBeNull()
    expect(secondsLeft(job({ state: 'cancelled' }), 0)).toBeNull()
  })
})

describe("a job's words", () => {
  it('says its place in line while it waits', () => {
    expect(waitingWords(0)).toBe('Your picture is next')
    expect(waitingWords(1)).toBe('1 picture ahead of yours')
    expect(waitingWords(2)).toBe('2 pictures ahead of yours')
  })

  it('says its step while it works, and none before the first', () => {
    expect(stepWords(job())).toBe('Step 4 of 9')
    expect(stepWords(job({ step: 0 }))).toBeNull()
    expect(stepWords(job({ step: 12 }))).toBe('Step 9 of 9')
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
        jobs: [job(), { ...job({ id: 'job_2' }), state: 'paused' }, { ...job({ id: 'job_3' }), kind: 'video' }, null],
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
    const turn = applyEvent(startTurn('Draw a fox'), jobEvent(1, { ...job(), kind: 'video' }))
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
    const live = new LiveTurns(api, { turnStarted: vi.fn(), turnEnded: vi.fn(async () => {}), unreachable: vi.fn() })
    live.join('t', { user: 'Draw a fox', user_attachments: [], parts: [], jobs: [job()] }, 0)
    expect(live.get('t')?.turn.jobs).toEqual([job()])
    expect(live.get('t')?.seededJobs).toBe(1)
  })
})

describe('which copy of a job is drawn', () => {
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

describe('which jobs get a tile, and where their pictures go', () => {
  it('gives every job a tile but a done one', () => {
    const jobs = [
      job({ id: 'a', state: 'waiting' }),
      job({ id: 'b' }),
      done('c', 'p'),
      job({ id: 'd', state: 'failed', error: 'No.' }),
      job({ id: 'e', state: 'cancelled' }),
    ]
    expect(tiledJobs(jobs).map((j) => j.id)).toEqual(['a', 'b', 'd', 'e'])
  })

  it("adds a done job's picture after the answer's attachments until the chat lists it", () => {
    const own = picture('own')
    expect(withMadePictures([own], [done('a', 'p'), job({ id: 'b' })])).toEqual([own, picture('p')])
    // Once the turn's attachments hold it, it is there once, in the same place.
    expect(withMadePictures([own, picture('p')], [done('a', 'p')])).toEqual([own, picture('p')])
    expect(withMadePictures([own], [job()])).toEqual([own])
  })

  it('knows the pictures the jobs made, which are square', () => {
    expect([...madePictures([done('a', 'p'), done('b', 'q'), job()])]).toEqual(['p', 'q'])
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
