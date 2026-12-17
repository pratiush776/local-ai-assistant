import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CheckIn, DayFields } from '../src/components/DayFields'
import { DayPlan, Timeline } from '../src/components/DayPlan'
import { createApi } from '../src/core/api'
import {
  blankIntent, canRecover, clock, dateName, dayChange, localTimes, type Day, type Proposal,
} from '../src/core/day'

const empty: Day = {
  date: '2026-12-16', today: '2026-12-16', now: '13:40', revision: 0,
  accepted: null, proposal: null, accepted_stale: false, proposal_stale: false,
  review: null, seed: null,
}

const plan: Proposal = {
  intent: {
    ...blankIntent(empty),
    goal: 'Update the portfolio', outcome: 'Draft three bullets', first_step: 'Open the screenshots',
    start: '09:00', end: '15:00', minimum: 20, buffer_minutes: 10,
  },
  blocks: [
    { kind: 'work', start: '13:40', end: '14:10', label: 'Draft three bullets' },
    { kind: 'break', start: '14:10', end: '14:20', label: 'Break' },
    { kind: 'fixed', start: '14:20', end: '14:50', label: 'Calendar commitment' },
    { kind: 'buffer', start: '14:50', end: '15:00', label: 'End buffer' },
  ],
  remaining: 15, due: ['13:55'], reason: '30 minutes fit.', backup: 'Try at 13:45.',
  source_key: 'private-key',
}
const saved = { ...empty, accepted: plan, revision: 2 }

const noop = () => {}
function draw(day: Day) {
  return renderToStaticMarkup(
    <DayPlan day={day} plan={(day.proposal ?? day.accepted)!} change={noop}
      edit={noop} checkIn={noop} tomorrow={noop} clear={noop} />,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('the dated plan', () => {
  it('starts empty on the server clock, never shortens by default and starts tomorrow fresh', () => {
    expect(blankIntent(empty)).toMatchObject({
      goal: '', outcome: '', first_step: '', start: '13:40', minimum: null, fixed: [],
    })
    expect(blankIntent({ ...empty, now: '21:10' }).end).toBe('23:59')
    expect(blankIntent({ ...empty, date: '2026-12-17' }).start).toBe('09:00')
    expect(dateName(empty.date)).toContain('16')
    expect(localTimes('Try at 14:30.')).toBe(`Try at ${clock('14:30')}.`)
  })

  it('previews edits, including each fixed commitment and a previously authorized minimum', () => {
    const fixed = [{ start: '13:00', end: '13:30', label: 'Pickup' }]
    const html = renderToStaticMarkup(
      <DayFields initial={{ ...plan.intent, fixed }} onPrepare={noop}>Edit</DayFields>,
    )
    for (const text of ['Pickup', '13:00', '13:30', 'Preview plan', 'Remove commitment 1']) {
      expect(html).toContain(text)
    }
    expect(html).toMatch(/name="minimum"[^>]*value="20"/)
    expect(html).not.toContain('Accept plan')
  })

  it('keeps the old plan and lets the person decide on the proposed change', () => {
    const proposed = { ...plan, intent: { ...plan.intent, outcome: 'Write one sentence' } }
    const html = draw({ ...saved, proposal: proposed })
    for (const text of ['Current plan', 'Proposed plan', 'Write one sentence', 'Draft three bullets',
      '15 of 45 minutes', 'Accept plan', 'Dismiss', 'Edit plan']) expect(html).toContain(text)
    expect(html).not.toContain('Check in')
    expect(html).not.toContain('Replan from now')
    expect(html).not.toContain(plan.source_key)
  })

  it('offers a new preview instead of accepting a stale one', () => {
    const html = draw({ ...empty, proposal: plan, proposal_stale: true })
    expect(html).toContain('Preview again')
    expect(html).not.toContain('Accept plan')
    expect(html).toContain('Dismiss')
    expect(html).not.toContain('aria-current="time"')
  })

  it('renders the current interval, reminder points and the alternative without inferring progress', () => {
    const html = draw(saved)
    expect(html).toContain('Replan from now')
    expect(html).toContain('Check in')
    expect(html).toContain('Reminders due')
    expect(html).toContain(clock('13:55'))
    expect(html).toContain(clock('13:45'))
    expect(html).not.toContain('Done')
    const read = (now: string | null) => renderToStaticMarkup(<Timeline plan={plan} now={now} />)
    expect(read('14:10').match(/aria-current="time"/g)).toHaveLength(1)
    expect(read('15:00')).not.toContain('aria-current="time"')
    expect(read(null)).not.toContain('aria-current="time"')
  })

  it('allows recovery today only and does not replay a reported completion or partial result', () => {
    expect(canRecover({ ...saved, date: '2026-12-17' })).toBe(false)
    expect(canRecover({ ...saved, review: { status: 'missed', next_step: null } })).toBe(true)
    for (const status of ['done', 'partial'] as const) {
      const html = draw({ ...saved, review: { status, next_step: 'Find evidence' } })
      expect(html).not.toContain('Replan from now')
      expect(html).toContain('Edit check-in')
      expect(html).toContain('Find evidence')
      expect(html).toContain('Plan tomorrow')
    }
    expect(draw({ ...saved, review: { status: 'skip', next_step: null } })).toContain('Progress is unknown')
  })

  it('replaces expired backup advice with a preview, then a check-in after the window ends', () => {
    const late = draw({ ...saved, now: '14:20' })
    expect(late).not.toContain(localTimes(plan.backup))
    expect(late).toContain('Replan from now')
    const evening = draw({ ...saved, now: '15:00' })
    expect(evening).not.toContain('Replan from now')
    expect(evening).toContain('Check in')
    expect(evening).toContain('Edit plan')
  })

  it('asks for a specific next step on a partial result and leaves skip without a step', () => {
    const checkIn = (status: 'partial' | 'skip') => renderToStaticMarkup(
      <CheckIn previous={{ status, next_step: status === 'skip' ? null : 'Proofread' }} onReview={noop} onCancel={noop} />,
    )
    expect(checkIn('partial')).toMatch(/Next step for tomorrow<input[^>]*required[^>]*value="Proofread"/)
    expect(checkIn('skip')).not.toContain('Next step')
  })
})

describe('day transitions', () => {
  it('keeps the local overview and schedule edits separate from planner and demo actions', async () => {
    const fetch = vi.fn(async (_path: string, _options: RequestInit) => Response.json(saved))
    vi.stubGlobal('fetch', fetch)
    const api = createApi('')
    const edit = { action: 'edit_item', item_id: 'token', time: '14:00' } as const
    await api.day(0, undefined, true)
    await api.day(0, undefined, false)
    await api.changeMorning(2, edit, true)
    await api.changeMorning(2, edit)
    expect(fetch.mock.calls.map(([path]) => path)).toEqual([
      '/v0/day?offset=0&overview=true', '/v0/day?offset=0&overview=false', '/v0/day/schedule', '/v0/day/morning',
    ])
    expect(JSON.parse(String(fetch.mock.calls[2][1].body))).toEqual({ ...edit, revision: 2 })
  })

  it('pins the day and revision, reuses a retry ID only on the original request', () => {
    const prepare = { action: 'prepare', intent: plan.intent } as const
    const original = dayChange(saved, prepare, null)
    expect(original).toMatchObject({ date: saved.date, revision: saved.revision })
    expect(dayChange(saved, structuredClone(prepare), original)).toBe(original)
    expect(dayChange(saved, { action: 'recover' }, original).action_id).not.toBe(original.action_id)
    expect(dayChange({ ...saved, revision: 3 }, prepare, original).action_id).not.toBe(original.action_id)
    expect(dayChange(saved, { ...prepare, intent: { ...plan.intent, minimum: 10 } }, original).action_id)
      .not.toBe(original.action_id)
  })

  it('uses only the day endpoint and keeps conflict details', async () => {
    const fetch = vi.fn()
      .mockResolvedValueOnce(Response.json(saved))
      .mockResolvedValueOnce(Response.json({ detail: 'Review the latest plan.' }, { status: 409 }))
    vi.stubGlobal('fetch', fetch)
    const api = createApi('')
    expect(await api.day(1)).toEqual(saved)
    expect(fetch.mock.calls[0][0]).toBe('/v0/day?offset=1')
    const action = dayChange(saved, { action: 'recover' }, null)
    await expect(api.changeDay(action)).rejects.toMatchObject({ status: 409, detail: 'Review the latest plan.' })
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(fetch.mock.calls[1]).toEqual(['/v0/day', expect.objectContaining({
      method: 'POST', body: JSON.stringify(action),
    })])
  })
})
