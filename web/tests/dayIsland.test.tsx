import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DayDetails } from '../src/components/DayDetails'
import { DemoDock } from '../src/components/DemoDock'
import { DayIsland } from '../src/components/DayIsland'
import { PickTime } from '../src/components/ScheduleActivity'
import { dayPrompt, promptKey, rememberPrompt, resetPrompts, seen, receiptFor, type DayReceipt } from '../src/components/dayNotices'
import { createApi } from '../src/core/api'
import { clock, type Activity, type Finding, type Morning } from '../src/core/day'
import { recoverReport } from '../src/core/findingChat'
import { Looks, NEW_CHAT, openLook } from '../src/core/looks'
import { ServicesContext, type Services } from '../src/services'

const idea: Activity = {
  id: 'study', title: 'Study notes', minutes: 7, summary: 'Short review', reason: 'For the workshop.',
  slots: [], steps: [], scheduled_at: null, completed: false, can_start: true,
}
const day: Morning = {
  at: '2026-12-16T13:20:00', revision: 4, name: 'Mira',
  ideas: [idea], nudge: idea.id, phase: 'offer', can_start: true, minutes_free: 23,
  items: [], mail_available: true, exercise: null, next_time: null,
}

function draw(morning: Morning = day, receipt: DayReceipt | null = null, disabled = false) {
  const services = { looks: new Looks() } as Services
  return renderToStaticMarkup(
    <ServicesContext value={services}>
      <DayIsland morning={morning} receipt={receipt} disabled={disabled} change={() => {}}>
        <div>Day underneath</div>
      </DayIsland>
    </ServicesContext>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('Splash Island on Today', () => {
  it('opens personal steps instead of launching the study quiz, once per local day', () => {
    const store = new Map<string, string>()
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => store.set(key, value),
      removeItem: (key: string) => store.delete(key),
    })
    const trial = { ...day, continuity: true }
    const key = promptKey(trial)
    expect(draw(trial)).toContain('>View<')
    expect(draw(trial)).not.toContain('>Start<')
    rememberPrompt(key)
    expect(draw(trial)).not.toContain('>View<')
    expect(seen(key)).toBe(true)
    expect([...store.values()]).toEqual(['1'])
    resetPrompts(trial)
    expect(seen(key)).toBe(false)
  })

  it('passes the open app into the first chat and leaves Today ready for another', () => {
    const looks = new Looks()
    looks.set(NEW_CHAT, openLook('calendar', undefined))
    looks.move(NEW_CHAT, 'thread')
    expect(looks.get('thread')?.app).toBe('calendar')
    expect(looks.get(NEW_CHAT)).toBeNull()
  })

  it('offers one eligible suggestion in the Island and keeps the day in place', () => {
    const html = draw()
    expect(html.match(/Splash island: Today/g)).toHaveLength(1)
    expect(html).toContain('23 minutes open. Try study notes?')
    expect(draw({ ...day, minutes_free: 645 })).toContain('Have 7 minutes for study notes?')
    expect(html).toContain('Quiet today')
    expect(html).toContain('Later')
    expect(html.slice(html.indexOf('</section>'))).toContain('Day underneath')
    expect(draw(day, null, true)).not.toContain('Try study notes?')
  })

  it('suppresses a missing, declined, scheduled, completed or unavailable activity', () => {
    expect(dayPrompt(day)).toBe(idea)
    for (const replacement of [
      { ideas: [] }, { nudge: 'different' }, { phase: 'quiet' }, { phase: 'later' },
      { can_start: false }, { minutes_free: 0 }, { minutes_free: null },
      { ideas: [{ ...idea, scheduled_at: day.at }] }, { ideas: [{ ...idea, can_start: false }] },
      { ideas: [{ ...idea, completed: true }] },
    ] satisfies Partial<Morning>[]) expect(dayPrompt({ ...day, ...replacement })).toBeNull()
  })

  it('does not repeat a seen offer on refresh, even at another opening on the same day', () => {
    vi.stubGlobal('sessionStorage', { getItem: (key: string) => key === promptKey(day) ? '1' : null })
    expect(draw()).not.toContain('Try study notes?')
    expect(draw({ ...day, at: '2026-12-16T15:40:00' })).not.toContain('Try study notes?')
    expect(draw({ ...day, at: '2026-12-17T13:20:00' })).toContain('Try study notes?')
    vi.stubGlobal('sessionStorage', { getItem() { throw new Error('Storage unavailable') } })
    expect(draw()).toContain('Day underneath')
  })

  it('keeps the optional time picker in the Island with bounds and a separate submit', () => {
    const limited = { ...idea, expires_at: '2026-12-16T14:00:00', slots: ['13:25', '13:50'] }
    const html = renderToStaticMarkup(<PickTime at={day.at} idea={limited} schedule={() => {}} close={() => {}} />)
    expect(html).toContain('Splash island: Add to calendar')
    expect(html).not.toContain('<dialog')
    expect(html).toContain('Close time picker')
    expect(html).toContain('min="13:20" max="13:53"')
    expect(html).toContain('aria-pressed="true"')
    expect(html).toContain('aria-pressed="false"')
    expect(html).toMatch(/type="submit"[^>]*>Add to calendar/)
  })

  it('offers undo for a confirmed placement only while it is current', () => {
    const action = { action: 'place', idea_id: idea.id, time: '15:15' } as const
    const placed = { ...day, ideas: [{ ...idea, scheduled_at: '2026-12-16T15:15:00' }] }
    expect(receiptFor(action, day)).toBeNull()
    const receipt = receiptFor(action, placed)
    const html = draw(placed, receipt)
    expect(html).toContain('Study notes added at ' + clock('15:15'))
    expect(html).toContain('Undo')
    expect(draw({ ...placed, revision: 5 }, receipt)).not.toContain('Undo')
    expect(draw(day, receipt)).not.toContain('Undo')
    expect(draw(day, receiptFor('quiet', day))).toContain('Nudges off today.')
    expect(draw(day, receiptFor('later', day))).not.toContain('Try study notes?')
  })

  it('asks with the current evidence reference, without resending stored source content or retrying a conflict', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(Response.json({ detail: 'Finding changed' }, { status: 409 }))
    vi.stubGlobal('fetch', fetch)
    const question = 'Which passage says so?'
    await expect(createApi('').askFinding(4, 'note', 'version-2', question)).rejects.toMatchObject({ status: 409 })
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(fetch).toHaveBeenCalledWith('/v0/day/ask', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ revision: 4, id: 'note', version: 'version-2', question }),
    }))
  })
})

describe('Day overlays', () => {
  it('keeps the dock and compact Island out of the scrolling day', () => {
    const host = draw({ ...day, practical: true })
    expect(host).toMatch(/data-day-overlay="" class="[^"]*absolute/)
    expect(host).toMatch(/class="splash".*data-day-overlay=.*Day underneath/)
    expect(host.match(/class="splash"/g)).toHaveLength(1)
    const dock = renderToStaticMarkup(<DemoDock disabled={false} change={() => {}}
      morning={{ ...day, next_time: '16:00', next_date: '2026-12-17' }} />)
    expect(dock).toContain('aria-label="Demo clock"')
    expect(dock).toMatch(/popover="auto".*Advance to.*Next day.*Reset demo/)
  })

  it('keeps the study finding separate from the public example and folds its references', () => {
    const finding: Finding = {
      id: 'methods', kind: 'study', idea_id: null, summary: 'The guide asks for two methods.',
      expires_at: '2026-12-18T09:00:00', version: 'v3',
      web: { insight: 'Compare both examples.', next_step: 'Draw both versions.', limit: 'Ask which is expected.', checked_on: '2026-12-16' },
      sources: [{ title: 'Guide', text: 'Two methods' },
        { title: 'Museum', text: 'A public example', url: 'https://example.org/lesson' },
        { title: 'Plain text only', text: 'More context', url: 'javascript:alert(1)' }],
    }
    const html = renderToStaticMarkup(<DayDetails entry={finding} morning={day} change={() => {}} close={() => {}} pick={() => {}} />)
    expect(html).toMatch(/guide asks.*From the web.*Compare both examples.*Ask which is expected.*Try this.*Draw both versions.*Ask Splash.*<details.*Sources \(3\)/)
    expect(html).toContain('href="https://example.org/lesson" target="_blank" rel="noopener noreferrer"')
    expect(html).not.toMatch(/javascript:|<details open/)
  })

  it('offers an edit for a linked reminder and acknowledges the changed time', () => {
    const item = { kind: 'reminder' as const, item_id: 'point', title: 'Return book',
      start: '2026-12-16T17:10:00', end: null, location: null, leave_at: null, update: null }
    const view = { ...day, items: [item] }
    const html = renderToStaticMarkup(<DayDetails entry={item} morning={view} change={() => {}} close={() => {}} pick={() => {}} />)
    expect(html).toContain('>Edit<')
    expect(receiptFor({ action: 'edit_item', item_id: 'point', time: '17:10' }, view)?.message)
      .toBe('Return book updated for ' + clock('17:10') + '.')
  })
})

it('shows the dated local entry once and keeps an open question distinct from an answer', () => {
  const finding: Finding = {
    id: 'project-fair', kind: 'investigation', idea_id: null, version: 'p1', record: 'answer',
    summary: 'Fair · “Checked one table. Two remain.”', expires_at: '2026-12-18T00:00:00',
    sources: [{ title: 'Your question', text: 'Did we check every table?' },
      { title: 'Setup log', text: 'Checked one table. Two remain.', published: '2026-12-16T08:45:00' }],
  }
  function detail(entry: Finding) {
    return renderToStaticMarkup(<DayDetails entry={entry} morning={day} change={() => {}} close={() => {}} pick={() => {}} />)
  }
  const answer = detail(finding)
  expect(answer).toContain('Setup log')
  expect(answer).toContain('dateTime="2026-12-16"')
  expect(answer.match(/Two remain/g)).toHaveLength(1)
  expect(answer).toMatch(/Ask Splash.*Dismiss.*What you asked.*Did we check every table/)
  expect(answer).not.toMatch(/Try this|From the web|Mark handled|<details open/)
  expect(answer).not.toContain('Undo update')
  const question = detail({ ...finding, record: 'question', summary: 'Fair · Which two are left?' })
  expect(question).toMatch(/Which two are left.*Ask Splash.*Sources/)
  expect(question).not.toContain('Why I looked')
})

it('shows a conversation as the reason for a progress check, never as a completed step', () => {
  const check = { title: 'Progress check', text: 'Did I pack the field kits?' }
  const quote = { title: 'Your conversation', text: 'I promised to pack the field kits.', published: '2026-12-15T20:15:00' }
  const note = { title: 'Inventory', text: 'Two kits still need labels.' }
  const entry: Finding = {
    id: 'kits', kind: 'investigation', idea_id: null, version: 'v1', record: 'answer',
    summary: 'Kits · “Two kits still need labels.”', expires_at: '2026-12-18T00:00:00',
    sources: [check, note, quote],
  }
  function detail(finding: Finding) {
    return renderToStaticMarkup(<DayDetails entry={finding} morning={day} change={() => {}} close={() => {}} pick={() => {}} />)
  }
  const html = detail(entry)
  expect(html).toMatch(/Inventory.*Two kits.*Ask Splash.*Why I checked.*Your conversation.*dateTime="2026-12-15".*I promised.*Progress check.*Did I pack/)
  expect(html.match(/I promised/g)).toHaveLength(1)
  expect(html).not.toContain('What you asked')
  const open = detail({ ...entry, record: 'question', summary: 'Kits · Which kits are ready?', sources: [check, quote] })
  expect(open).toMatch(/Which kits are ready.*Ask Splash.*Sources.*Your conversation.*I promised/)
  const missing = detail({ ...entry, sources: [check, quote] })
  expect(missing).toMatch(/matching progress entry.*Why I checked.*I promised/)
})

it('separates the current update from earlier evidence and confirms only the returned task version', () => {
  const text = 'Both repaired <today>!'
  const entry: Finding = {
    id: 'doors', kind: 'investigation', idea_id: null, record: 'answer', version: 'v2',
    summary: 'Barn doors · ' + text, expires_at: '2026-12-18T00:00:00',
    correction: { text, at: '2026-12-16T09:16:00' },
    sources: [{ title: 'Your question', text: 'Which door is still stuck?' }, { title: 'Log', text: 'The red one.' }],
  }
  const current = { ...day, findings: [entry] }
  const html = renderToStaticMarkup(<DayDetails entry={entry} morning={current} change={() => {}} close={() => {}} pick={() => {}} />)
  expect(html).toMatch(/Your update.*dateTime="2026-12-16".*dateTime="2026-12-16T09:16:00".*“Both repaired &lt;today&gt;!”/)
  expect(html.match(/Both repaired/g)).toHaveLength(1)
  expect(html).toMatch(/Ask Splash.*Undo update.*<details.*Earlier evidence.*Which door.*The red one/)
  expect(html).not.toMatch(/<details open|Mark handled|calendar|Dismiss/)
  const keep = { action: 'keep_update', finding_id: entry.id, version: 'v1', update_text: text, keep_token: 'preview' } as const
  expect(receiptFor(keep, current)).toEqual({ revision: current.revision, message: 'Update kept for this task.' })
  expect(receiptFor({ ...keep, update_text: 'Something else' }, current)).toBeNull()
  const undo = { action: 'undo_update', finding_id: entry.id, version: 'v3' } as const
  expect(receiptFor(undo, current)?.message).toBe('Previous update restored.')
  expect(receiptFor(undo, { ...day, findings: [{ ...entry, correction: null }] })?.message).toBe('Original entry restored.')
  expect(receiptFor({ ...undo, version: entry.version }, current)).toBeNull()
  expect(receiptFor(undo, day)).toBeNull()
})

it('recovers an unconfirmed report only for the same task, evidence and day revision', () => {
  const entry: Finding = {
    id: 'shed', kind: 'investigation', idea_id: null, record: 'question', version: 'v1',
    summary: 'Shed · Which door?', expires_at: '2026-12-18T00:00:00', sources: [],
  }
  const keep = { action: 'keep_update', finding_id: entry.id, version: 'v1', update_text: 'I fixed  the side door.', keep_token: 'expired' } as const
  const current = { ...day, findings: [entry] }
  expect(recoverReport(keep, day.revision, current)).toBe(keep.update_text)
  expect(recoverReport(keep, day.revision, { ...current, revision: day.revision + 1 })).toBeNull()
  for (const changed of [{ version: 'v2' }, { id: 'other' }, { record: null }]) {
    expect(recoverReport(keep, day.revision, { ...day, findings: [{ ...entry, ...changed }] })).toBeNull()
  }
  expect(recoverReport(keep, day.revision, day)).toBeNull()
  expect(recoverReport(keep, day.revision, null)).toBeNull()
})

it('keeps one first step for the active project and distinguishes its goal from web evidence', () => {
  const finding: Finding = {
    id: 'project-tape', kind: 'investigation', idea_id: null, version: 'p1',
    summary: 'Rough cut · Check the join between the two recordings.',
    expires_at: '2026-12-18T00:00:00',
    sources: [{ title: 'Your goal', text: 'My edit still sounds abrupt.' },
      { title: 'Audio guide', text: 'A short transition.', url: 'https://example.org/audio' }],
    web: { insight: 'Crossfade the clips.', next_step: 'Check the join between the two recordings.',
      limit: 'Listen to your own recording.', checked_on: '2026-12-16' },
  }
  const html = renderToStaticMarkup(<DayDetails entry={finding} morning={day} change={() => {}} close={() => {}} pick={() => {}} />)
  expect(html).toMatch(/Rough cut.*Why I looked.*My edit.*From the web.*Crossfade.*Try this.*Check the join.*Ask Splash.*Dismiss.*Sources \(2\)/)
  expect(html.match(/Check the join/g)).toHaveLength(1)
  expect(html).not.toMatch(/Study guide|Add to calendar|<details open/)
  const trial = { ...finding, practice: { start: 'Use a copy.', check: 'Is the click gone?', adjust: 'If voices overlap, shorten the transition.' } }
  const steps = renderToStaticMarkup(<DayDetails entry={trial} morning={day} change={() => {}} close={() => {}} pick={() => {}} />)
  expect(steps).toMatch(/Try this.*Use a copy.*How to tell.*Is the click gone.*<details.*If it doesn’t work.*shorten the transition.*<details.*Why this might help.*My edit.*From the web.*Ask Splash/)
  expect(steps).not.toMatch(/Check the join|<details open|Add to calendar/)
})
