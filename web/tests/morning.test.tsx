import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApi } from '../src/core/api'
import { clock, dateName, type Day, type Exercise, type Morning, type MorningItem } from '../src/core/day'
import { Today } from '../src/routes/Today'
import { ServicesContext, type Services } from '../src/services'

const day: Day = {
  date: '2026-12-16', today: '2026-12-16', revision: 0, now: '08:48',
  accepted: null, proposal: null, accepted_stale: false, proposal_stale: false, review: null, seed: null,
}
const studio: MorningItem = {
  kind: 'event', title: 'Design studio', start: '2026-12-16T10:00:00', end: '2026-12-16T11:00:00',
  location: 'West Hall 204', leave_at: '2026-12-16T09:50:00',
  update: {
    subject: 'Room update', received: '2026-12-16T06:40:00', body: 'Same building and time.', location: 'West Hall 210',
  },
}
const exercise: Exercise = {
  title: 'Bridge practice', minutes: 5, total: 2, index: 0,
  prompt: null, answer: null, feedback: null, source: null,
}
const morning: Morning = {
  next_time: '09:18', nudge: null,
  ideas: [
    { id:'bridge', title:'Bridge practice', summary:'Two questions from your notes.', reason:'For the exam.', minutes:5, can_start:true, slots:['09:00','11:00'], scheduled_at:null, completed:false, steps:[] },
    { id:'sketch', title:'Doorways', summary:'Sketch two doors.', reason:'Drawing.', minutes:8, can_start:true, slots:['09:00'], scheduled_at:null, completed:false, steps:['Draw the door.'] },
  ],
  revision: 7, name: 'Mira', at: '2026-12-16T08:48:00', phase: 'brief',
  mail_available: true, minutes_free: 62, can_start: true, exercise,
  items: [
    studio,
    { kind: 'reminder', title: 'Renew the library book', start: '2026-12-16T17:00:00', end: null,
      location: null, leave_at: null, update: null },
    { kind: 'upcoming', title: 'Structures exam', start: '2026-12-18T09:00:00', end: '2026-12-18T10:30:00',
      location: 'West Hall 101', leave_at: null, update: null },
  ],
}

const api = createApi('')
function draw(changes: Partial<Morning> | null = {}) {
  const client = new QueryClient()
  client.setQueryData(['day', 0], changes ? { ...day, morning: { ...morning, ...changes } } : day)
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={['/today']}>
      <ServicesContext value={{ api } as Services}>
        <QueryClientProvider client={client}><Today screen={{ current: null }} /></QueryClientProvider>
      </ServicesContext>
    </MemoryRouter>,
  )
}

// Native disclosures have a summary on the page even while the rest is closed.
const visible = (html: string) => html.replace(/<\/summary>[\s\S]*?<\/details>/g, '').replace(/<[^>]*>/g, '')

afterEach(() => vi.unstubAllGlobals())

describe('Today with a prepared morning', () => {
  it('shows the work, the short schedule and choices, with evidence one click away', () => {
    const page = draw()
    const first = visible(page)
    for (const text of ['Good morning, Mira.', 'Morning brief', dateName(day.date), clock('08:48'),
      'Design studio', 'Leave by ' + clock('09:50'), 'West Hall 210', 'Renew the library book',
      'Schedule','Proposed activities','Bridge practice','Doorways','5 min','8 min','Advance to ' + clock('09:18')]) {
      expect(first).toContain(text)
    }
    expect(first).not.toMatch(/Room update|West Hall 204|Start|Preview plan|Tomorrow|Draw the door/)
    expect(first).not.toContain(clock('11:00'))
    expect(page).toContain('Same building and time.')
    expect(page).toContain(clock('06:40'))
    expect(page).toContain('West Hall 204')
    expect(page).toContain('Structures exam')
    expect(page).toContain('Add to calendar')
    expect(page).toContain('draggable="true"')
  })

  it('keeps planning unchanged for an ordinary day', () => {
    const ordinary = draw(null)
    expect(ordinary).toContain('What matters today?')
    expect(ordinary).toContain('Tomorrow')
    expect(ordinary).not.toContain('Demo clock')
  })

  it('distinguishes missing mail from a checked room change', () => {
    const unavailable = draw({ mail_available: false, items: [{ ...studio, update: null }] })
    expect(unavailable).toContain('Mail is unavailable')
    expect(unavailable).toContain('West Hall 204')
    expect(unavailable).not.toMatch(/Read email|West Hall 210/)
  })

  it('keeps the list while offering just one activity at a good moment', () => {
    const offer = { at: '2026-12-16T09:18:00', minutes_free: 32, next_time:'09:46' }
    const shown = visible(draw({ ...offer, phase: 'offer', nudge:'bridge' }))
    for (const text of ['Bridge practice', '32 minutes', 'Start', 'Later', 'Quiet today', clock('09:46')]) {
      expect(shown).toContain(text)
    }
    for (const phase of ['brief', 'later', 'quiet'] as const) {
      const page = draw({ ...offer, phase })
      expect(visible(page)).not.toMatch(/Start|Try bridge practice|Quiet today/)
      expect(visible(page)).toContain('Doorways')
      expect(page).toContain('Start')
    }
  })

  it('keeps unscheduled ideas available near departure without a nudge', () => {
    const page = draw({ at: '2026-12-16T09:46:00', can_start:false, minutes_free:4,
      next_time:'13:15', ideas: morning.ideas.map(i => ({...i, can_start:false})) })
    expect(page).not.toMatch(/Try bridge practice|Resume|Start</)
    expect(visible(page)).toContain('Doorways')
    expect(page).toContain('Add to calendar')
  })

  it('moves chosen activities into the schedule only once', () => {
    const at = '2026-12-16T11:00:00'
    const page = draw({ ideas:[{...morning.ideas[1], scheduled_at:at}],items:[
      {...studio, title:'Doorways',start:at,end:'2026-12-16T11:08:00',location:null,idea_id:'sketch',update:null,leave_at:null},
    ] })
    expect(visible(page).match(/Doorways/g)).toHaveLength(1)
    expect(page).toContain('Remove from calendar')
    expect(page).not.toContain('Proposed activities')
  })

  it('shows only the current prompt, then feedback with the full passage behind a disclosure', () => {
    const active = { phase: 'active', can_start: false } as const
    const question = { ...exercise, prompt: 'The bottom edge ____.' }
    const first = draw({ ...active, exercise: question })
    expect(first).toContain(question.prompt)
    expect(first).toContain('Show answer')
    expect(first).toContain('Pause')
    expect(first).not.toMatch(/View Bridge notes|Next question|Finish|Advance to/)
    const revealed = {
      ...question, answer: 'stretched', feedback: 'The bottom edge stretched.',
      source: 'The top edge shortened. The bottom edge stretched.',
    }
    const answer = draw({ ...active, exercise: revealed })
    expect(answer).toContain(revealed.source)
    expect(visible(answer)).not.toContain(revealed.source)
    for (const text of [revealed.answer, revealed.feedback, 'View Bridge notes', 'Next question']) {
      expect(visible(answer)).toContain(text)
    }
    const last = draw({ ...active, exercise: { ...revealed, index: 1 } })
    expect(last).toContain('Finish')
    expect(last).not.toMatch(/Next question|Show answer/)
    const paused = draw({ phase: 'paused', exercise: { ...exercise, index: 1 } })
    expect(paused).toContain('Paused on question 2 of 2')
    expect(paused).toContain('Resume')
    expect(paused).not.toMatch(/stretched|Show answer|Finish/)
    const finished = visible(draw({ phase: 'done', can_start: false, ideas: morning.ideas.slice(1) }))
    expect(finished).toContain('Doorways')
    expect(finished).not.toContain('Practice complete')
  })

  it('sends only the morning revision and the chosen action, preserving conflicts for the route', async () => {
    const fetch = vi.fn()
      .mockResolvedValueOnce(Response.json({ ...day, morning }))
      .mockResolvedValueOnce(Response.json({ detail: 'This morning changed.' }, { status: 409 }))
    vi.stubGlobal('fetch', fetch)
    const read = await api.day(0)
    expect(fetch.mock.calls[0][0]).toBe('/v0/day?offset=0')
    await expect(api.changeMorning(read.morning!.revision, 'advance')).rejects.toMatchObject({ status: 409 })
    expect(fetch.mock.calls[1]).toEqual(['/v0/day/morning', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ revision: 7, action: 'advance' }),
    })])
  })
})
