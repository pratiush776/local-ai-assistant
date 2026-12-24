import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { DayAgenda } from '../src/components/DayAgenda'
import { DayControls } from '../src/components/dayNotices'
import { DayDetails, type DayEntry } from '../src/components/DayDetails'
import { MorningView } from '../src/components/MorningView'
import { createApi } from '../src/core/api'
import type { Activity, Finding, Morning, MorningItem } from '../src/core/day'
import { ServicesContext, type Services } from '../src/services'

const day = '2026-12-16T'
const event: MorningItem = {
  title: 'Open studio', kind: 'event', start: day + '10:00:00', end: day + '11:00:00',
  leave_at: day + '09:50:00', location: 'Workshop 2',
  update: { subject: 'Room change', location: 'Workshop 4', received: day + '07:00:00', body: 'Meet in Workshop 4.' },
}
const reminder: MorningItem = {
  title: 'Renew membership', kind: 'reminder', start: day + '17:00:00', end: null,
  leave_at: null, location: null, update: null,
}
const update: Finding = {
  id: 'change', kind: 'update', version: '1', idea_id: null, expires_at: event.end!,
  summary: 'Open studio moved to Workshop 4. Your calendar still says Workshop 2.',
  sources: [{ title: 'Room change', text: event.update!.body }],
  initiative: { surface: 'brief', reason: 'Changes a commitment.', question: null },
}
const finding: Finding = {
  ...update, kind: 'logistics', id: 'timing', summary: 'The workshop closes early. Try the library before noon.',
  sources: [{ title: 'Opening hours', text: 'Open until noon.' }],
  logistics: { state: 'fallback', reason: 'Your class ends too late.', next_step: 'You have a break at eleven.',
    subject: 'Poster pickup', event_title: event.title, primary: 'Workshop', providers: ['Library'], question: null },
}
const idea: Activity = {
  id: 'sketch', title: 'Light and shade', minutes: 8, summary: 'Sketch in two lights.', reason: 'Practice contrast.',
  can_start: true, completed: false, steps: ['Draw a door.'], slots: ['09:00'], scheduled_at: null,
}
const morning: Morning = {
  practical: true, at: day + '08:48:00', phase: 'brief', name: 'Mira', revision: 1,
  can_start: true, next_time: null, minutes_free: 62, nudge: null,
  mail_available: true, items: [reminder, event], ideas: [idea], exercise: null, night_status: 'ready',
  findings: [update, finding],
}
function draw(changes: Partial<Morning> = {}) {
  return renderToStaticMarkup(
    <ServicesContext value={{ api: createApi('') } as Services}>
      <QueryClientProvider client={new QueryClient()}>
        <MorningView morning={{ ...morning, ...changes }} disabled={false} change={() => {}} />
      </QueryClientProvider>
    </ServicesContext>,
  )
}
function details(entry: DayEntry, at = morning.at) {
  return renderToStaticMarkup(<DayDetails morning={{ ...morning, at }} entry={entry} close={() => {}} pick={() => {}} change={() => {}} />)
}

describe('Practical Today', () => {
  it('shows a local date-only reminder in the brief and its note once in the Island', () => {
    const due: Finding = {
      id: 'parcel', kind: 'reminder', version: '1', expires_at: event.end!, idea_id: null,
      summary: 'Return parcel', sources: [{ title: 'Notes', text: 'Bring the blue bag' }],
    }
    const live = { ...morning, live: true, name: '', items: [], ideas: [], findings: [due] }
    const home = draw(live)
    expect(home).toContain('Due today · Return parcel')
    expect(home).not.toContain('Bring the blue bag')
    expect(home).not.toContain('Demo clock')
    expect(home).not.toContain('overnight')
    const empty = draw({ ...live, findings: [] })
    expect(empty).toContain('Nothing scheduled today')
    expect(empty).not.toContain('Plan your day')
    expect(empty).not.toContain('Plan today or tomorrow')
    const open = renderToStaticMarkup(
      <DayDetails morning={live} entry={due} close={() => {}} pick={() => {}} change={() => {}} />,
    )
    expect(open.match(/Bring the blue bag/g)).toHaveLength(1)
    expect(open).not.toContain('Ask Splash')
  })

  it('shows the next commitment before the suggestion, without duplicate evidence', () => {
    const other = { ...idea, id: 'other', title: 'Piano break' }
    const source: Finding = {
      ...update, kind: 'personal', id: 'learn', idea_id: idea.id, summary: 'Details belong with the activity.',
      initiative: { surface: 'context', reason: 'Activity evidence.', question: null },
    }
    const html = draw({ continuity: true, suggested_id: idea.id, ideas: [other, idea], findings: [update, source] })
    expect(html).toMatch(/changed rooms.*Up next.*Open studio.*Suggested.*Light and shade/)
    expect(html).not.toContain(other.title)
    expect(html).not.toContain(source.summary)
    expect(html).not.toContain('More to explore')
    expect(html.split('role="tabpanel"')[1]).not.toContain('grid-cols-2')
    expect(html).not.toContain('min-h-0 overflow-y-auto')
  })

  it('explains a suggestion with its current short rationale and keeps source material in details', () => {
    const personal = { title: idea.title, minutes: idea.minutes, steps: [], material: 'Saved excerpt.', rationale: 'Build confidence before class.' }
    const source: Finding = { ...update, kind: 'personal', id: 'learn', idea_id: idea.id, personal }
    const preview = draw({ findings: [source] })
    expect(preview).toContain(personal.rationale)
    expect(preview).not.toContain(personal.material)
    expect(preview).not.toContain(idea.reason)
    for (const other of [{ ...source, expires_at: morning.at }, { ...source, idea_id: 'other' }]) {
      const fallback = draw({ findings: [other] })
      expect(fallback).toContain(idea.summary)
      expect(fallback).not.toContain(personal.rationale)
    }
  })

  it('does not fill a deliberate gap in Overview or guess a replacement for a withdrawn option', () => {
    for (const suggested_id of [null, 'withdrawn']) {
      const day = { ...morning, continuity: true, suggested_id }
      expect(draw(day)).not.toContain(idea.title)
      const schedule = renderToStaticMarkup(<DayAgenda morning={day} openDetail={() => {}} change={() => {}} onDrag={() => {}} disabled={false} />)
      expect(schedule).toContain(idea.title)
      expect(schedule.indexOf(reminder.title)).toBeLessThan(schedule.indexOf('Proposed activities'))
    }
    expect(draw({ continuity: false, suggested_id: null })).toContain(idea.title)
  })

  it('opens an Island request in the same detail only while its invitation is current', () => {
    const viewRequest = { id: idea.id, revision: morning.revision }
    const offer: Morning = { ...morning, phase: 'offer', nudge: idea.id, continuity: true, suggested_id: idea.id }
    function view(changes: Partial<Morning> = {}) {
      return renderToStaticMarkup(<DayControls.Provider value={{ ask: () => {}, setBusy: () => {}, viewRequest }}>
        <MorningView morning={{ ...offer, ...changes }} disabled={false} change={() => {}} />
      </DayControls.Provider>)
    }
    const region = 'Splash island: Details'
    expect(view().split(region)).toHaveLength(2)
    expect(view()).not.toContain('<dialog')
    expect(view()).toContain(idea.reason)
    expect(view({ revision: morning.revision + 1 })).not.toContain(region)
    expect(view({ nudge: null })).not.toContain(region)
    expect(view({ phase: 'quiet' })).not.toContain(region)
    expect(view({ ideas: [{ ...idea, scheduled_at: event.start }] })).not.toContain(region)
    expect(view({ ideas: [] })).not.toContain(region)
  })

  it('emphasizes the last feasible start without adding a second deadline', () => {
    const urgent = { ...finding, summary: 'Start your request by 9:20 AM today.',
      logistics: { ...finding.logistics!, last_start: day + '09:20:00' } }
    const html = draw({ findings: [urgent] })
    expect(html.split('9:20 AM')).toHaveLength(2)
    expect(html).toContain('>9:20 AM</time></strong>')
  })

  it('opens on Overview with two tabs and explains a change without repeating the next card', () => {
    const html = draw()
    expect(html.match(/role="tab"/g)).toHaveLength(2)
    expect(html).toMatch(/aria-selected="true"[^>]*><svg[^>]*>.*?<\/svg>Overview</)
    expect(html).toMatch(/aria-selected="false"[^>]*><svg[^>]*>.*?<\/svg>Schedule</)
    expect(html).toContain('Leave by')
    expect(html).toContain(finding.summary)
    expect(html).toContain('changed rooms')
    expect(html).not.toContain(event.location!)
    for (const text of [event.title, event.update!.location, idea.title, idea.summary]) {
      expect(html.split(text)).toHaveLength(2)
    }
    expect(html).not.toMatch(/Renew membership|Proposed activities|Mark handled|Ask Splash|Add to calendar/)
  })

  it('yields a suggestion to the Island only while that prompt is visible', () => {
    const offer = { ...morning, nudge: idea.id, phase: 'offer' as const }
    const html = renderToStaticMarkup(<DayControls.Provider value={{ ask: () => {}, setBusy: () => {}, offeredId: idea.id }}>
      <MorningView morning={offer} disabled={false} change={() => {}} />
    </DayControls.Provider>)
    expect(html).toContain(event.title)
    expect(html).not.toContain(idea.title)
    expect(draw(offer)).toContain(idea.title)
  })

  it('keeps a protected opening free of suggestions without hiding a user’s controls', () => {
    const protectedDay = { ...morning, suggestions_paused: true }
    const html = draw(protectedDay)
    expect(html).toContain(finding.summary)
    expect(html).toContain(event.title)
    expect(html).not.toContain(idea.title)
    expect(html).not.toContain('Suggested')
    const schedule = renderToStaticMarkup(<DayAgenda morning={protectedDay} openDetail={() => {}} change={() => {}} onDrag={() => {}} disabled={false} />)
    expect(schedule).toContain(idea.title)
    expect(schedule).toContain('draggable="true"')
    expect(schedule).toContain('data-slot="08:48"')
    const paused = draw({ ...protectedDay, phase: 'paused', ideas: [{ ...idea, id: 'bridge' }] })
    expect(paused).toContain('Paused')
    expect(paused).toContain(idea.title)
  })

  it('leaves even paused work in Schedule when there is no time to resume', () => {
    const short: Morning = { ...morning, phase: 'paused', minutes_free: 4, at: day + '09:46:00',
      ideas: [{ ...idea, id: 'bridge', can_start: false }] }
    const html = draw(short)
    expect(html).toMatch(/Up next.*Open studio/)
    expect(html).not.toMatch(/Paused|Suggested|Light and shade/)
    const schedule = renderToStaticMarkup(<DayAgenda morning={short} openDetail={() => {}} change={() => {}} onDrag={() => {}} disabled={false} />)
    expect(schedule).toContain(idea.title)
  })

  it('keeps one scheduled activity and its supporting line when suggestions are paused', () => {
    const html = draw({
      suggestions_paused: true, findings: [], ideas: [{ ...idea, scheduled_at: event.start }],
      items: [{ ...event, title: idea.title, idea_id: idea.id, location: null, update: null }],
    })
    expect(html).toContain('Up next')
    expect(html.split(idea.title)).toHaveLength(2)
    expect(html.split(idea.summary)).toHaveLength(2)
    expect(html).not.toContain('Suggested')
  })

  it('leaves Up next alone if the selected activity is unavailable or cannot fit the current opening', () => {
    const changes: Partial<Morning>[] = [
      { ideas: [{ ...idea, can_start: false, slots: ['11:30'] }] },
      { ideas: [{ ...idea, expires_at: morning.at }] },
      { ideas: [{ ...idea, minutes: 65 }] },
      { minutes_free: null }, { minutes_free: 0 }, { minutes_free: 61 },
      { phase: 'later' }, { phase: 'quiet' }, { brief_quiet: true },
    ]
    for (const change of changes) {
      const html = draw({ continuity: true, suggested_id: idea.id, ...change })
      expect(html).toMatch(/Up next.*Open studio/)
      expect(html).not.toMatch(/For later|Suggested|Light and shade/)
    }
    expect(draw({ ideas: [{ ...idea, can_start: false }] })).not.toContain(idea.title)
    expect(draw({ items: [], minutes_free: 912 })).toContain(idea.title)
  })

  it('uses a quiet morning to describe verified openings without inventing a task', () => {
    const clear = { continuity: true, findings: [], items: [], ideas: [], minutes_free: 900 }
    expect(draw(clear)).toContain('calendar is clear')
    expect(draw({ ...clear, items: [reminder] })).toContain('morning is open')
    expect(draw({ ...clear, minutes_free: null })).not.toContain('calendar is clear')
    expect(draw({ ...clear, night_status: 'missed' })).not.toContain('calendar is clear')
  })

  it('keeps Mail coverage in a sources popover on a ready day, with incomplete checks visible', () => {
    const html = draw({ findings: [], mail_available: false })
    expect(html).toMatch(/Morning brief<\/h2>.*aria-label="Brief sources"[^>]*popovertarget="([^"]+)".*<p id="\1" popover="auto"[^>]*>I didn’t check Mail overnight\..*<\/p>/i)
    expect(html.match(/I didn’t check Mail overnight\./g)).toHaveLength(1)
    expect(html).not.toContain('Mail is unavailable.')
    expect(html).not.toContain('No new findings')
    const missed = draw({ mail_available: false, night_status: 'missed' })
    expect(missed).toContain('I missed last night’s check.')
    expect(missed).not.toMatch(/Brief sources|I checked/)
    const partial = draw({ mail_available: false, night_status: 'partial' })
    expect(partial).toMatch(/couldn’t finish every check.*I didn’t check Mail overnight\./)
    expect(partial).not.toContain('Brief sources')
    expect(draw()).not.toContain('Brief sources')
    expect(draw({ findings: [] })).toContain('longest gap')
    expect(draw({ findings: [], items: [] })).toContain('No new findings')
  })

  it('links current related items directly after the main brief and picks just one activity', () => {
    const html = draw({
      findings: [
        { ...finding, initiative: { surface: 'context', reason: 'Saved.', question: null } },
        { ...finding, id: 'old', summary: 'Stale result', expires_at: morning.at },
        update,
      ],
      ideas: [
        { ...idea, title: 'Timed', id: 'x', scheduled_at: event.start },
        { ...idea, title: 'Finished', id: 'y', completed: true },
        { ...idea, title: 'Long session', id: 'z', can_start: false }, idea,
      ],
    })
    expect(html).toMatch(/changed rooms.*aria-label="Related items".*<button.*The workshop closes early.*<\/button>.*Up next.*Suggested/)
    expect(html).not.toMatch(/More to explore|<details|Stale result|No new findings|Open until noon/)
    expect(html).toContain(idea.title)
    expect(html).not.toMatch(/Timed|Finished|Long session/)
  })

  it('compares openings and surfaces conflicts without reciting the agenda or quoting a diary', () => {
    const progress: Finding = {
      ...update, kind: 'investigation', record: 'answer', summary: 'Travel kit · “I packed the blue bag.”',
      initiative: { surface: 'context', reason: 'A note.', question: null },
      sources: [{ title: 'Progress check', text: 'Did I pack?' }, { title: 'Trip diary', text: 'I packed the blue bag.' }],
    }
    const train = { ...event, title: 'Train home', update: null, location: 'Central', leave_at: day + '13:10:00',
      start: day + '13:25:00', end: day + '14:20:00' }
    const later = { ...reminder, start: day + '11:50:00' }
    const base = { continuity: true, findings: [progress], items: [later, train, event], mail_available: false }
    const html = draw(base)
    const [lead, background] = html.split('aria-label="Related items"')
    expect(lead).toMatch(/longest gap.*1 h 19 min.*11:51 AM.*1:10 PM/)
    expect(lead).not.toMatch(/Renew membership|Train home at Central|1:25 PM|2:20 PM/)
    expect(lead).not.toMatch(/Travel kit|Trip diary|Open studio|Workshop 4/)
    expect(html).toContain('Progress checks')
    expect(background).toMatch(/Did I pack\?.*Trip diary.*Up next.*Open studio/)
    expect(html).not.toMatch(/packed the blue bag|<details|More to explore/)
    expect(details(progress)).toContain('I packed the blue bag.')
    const changed = draw({ ...base, items: [{ ...event, end: day + '11:55:00' }, later] })
    expect(changed).toMatch(/Renew membership is due.*11:50 AM.*before Open studio ends/)
    expect(changed).not.toContain('minutes after')
    expect(draw({ ...base, at: day + '11:30:00' })).not.toMatch(/Open studio|minutes after/)
    const meal = { ...train, leave_at: null, title: 'Dinner', start: day + '14:55:00', end: day + '15:30:00' }
    expect(draw({ ...base, items: [event, train, { ...meal, location: 'Bistro' }] })).toMatch(/35 min.*get from Central to Bistro/)
  })

  it('offers just the topic for optional items on quiet, missed and partial days', () => {
    const context: Finding = { ...finding, initiative: { surface: 'context', reason: 'Saved.', question: null } }
    const base = { findings: [context, update], continuity: true, suggested_id: idea.id }
    for (const change of [{ brief_quiet: true }, { phase: 'quiet' as const }, { night_status: 'missed' as const }, { night_status: 'partial' as const }]) {
      const html = draw({ ...base, ...change })
      expect(html).toMatch(/changed rooms.*aria-label="Related items".*<button.*Poster pickup.*<\/button>/)
      expect(html).not.toMatch(/The workshop closes early|Try the library|Suggested|More to explore/)
    }
  })

  it('uses the local day clock for active and elapsed events and leaves an empty day empty', () => {
    const active = draw({ at: day + '10:10:00' })
    expect(active).toContain('Now')
    expect(active).not.toContain('Suggested')
    expect(active).not.toContain('Leave by')
    expect(details(event)).toContain('Leave by')
    expect(details(event, day + '10:10:00')).not.toContain('Leave by')
    const later = draw({ at: event.end!, findings: [] })
    expect(later).toContain(reminder.title)
    expect(later).not.toContain(event.title)
    expect(draw({ at: day + '20:00:00', findings: [], ideas: [], items: [reminder, { ...event, kind: 'upcoming' }] }))
      .not.toMatch(/Up next|Suggested|Open studio|Renew membership/)
  })

  it('keeps Schedule rows keyboard operable and draggable with real calendar openings', () => {
    const html = renderToStaticMarkup(<DayAgenda morning={morning} openDetail={() => {}} change={() => {}} onDrag={() => {}} disabled={false} />)
    expect(html).not.toContain('aria-haspopup="dialog"')
    const buttons = html.match(/<button[^>]*>.*?<\/button>/g) ?? []
    for (const item of [event, reminder, idea]) {
      expect(buttons.some(button => button.includes(item.title))).toBe(true)
    }
    expect(html).toContain('draggable="true"')
    expect(html).toContain('data-slot="11:00"')
    expect(html).toContain('10 min travel')
    expect(html.split(event.title)).toHaveLength(2)
    expect(html).not.toContain('border-dashed')
    expect(html).not.toContain('1.15fr')
    expect(html).not.toContain('Add to calendar')
  })

  it('lets Mira inspect the plan, reason and linked sources before starting without inventing evidence', () => {
    const note: Finding = {
      ...update, id: 'drawing', kind: 'personal', idea_id: idea.id, summary: 'A matched drawing exercise.',
      sources: [{ title: 'Workshop notes', text: 'An exercise from my drawing class.' }],
    }
    function render(link: Finding) {
      return renderToStaticMarkup(<DayDetails morning={{ ...morning, findings: [link] }}
        entry={idea} close={() => {}} pick={() => {}} change={() => {}} />)
    }
    const panel = render(note)
    for (const text of [idea.title, idea.reason, idea.steps[0], 'Workshop notes', 'Ask Splash', 'Dismiss']) {
      expect(panel.split(text)).toHaveLength(2)
    }
    expect(panel).not.toContain(note.summary)
    expect(panel).not.toContain('<details open')
    const personal = { ...idea, rationale: 'To see how the shadow changes.', material: 'I have a sketchbook.' }
    const plan = render({ ...note, personal })
    expect(plan).toContain(personal.rationale)
    expect(plan).not.toContain(idea.reason)
    const different = render({ ...note, idea_id: 'retired' })
    expect(different).not.toMatch(/Workshop notes|Ask Splash|Dismiss/)
    const study = render({ ...note, kind: 'study' })
    expect(study).toContain('Ask Splash')
    expect(study).not.toContain('Dismiss')
  })

  it('reveals actions only inside the shared detail depending on item and decision state', () => {
    const panel = details(finding)
    expect(panel).not.toContain('<dialog')
    for (const copy of ['Splash island: Details', 'Close details', 'Ask Splash', 'Sources (1)', 'Opening hours', 'Mark handled', 'Dismiss',
      finding.logistics!.reason, finding.logistics!.next_step!]) expect(panel).toContain(copy)
    const question = details({ ...finding, logistics: { ...finding.logistics!, state: 'question', question: 'When will you be ready?' } })
    expect(question).toContain('When will you be ready?')
    expect(question).toContain('Reply')
    expect(question).not.toContain('Ask Splash')
    expect(details(update)).not.toContain('Mark handled')
    expect(details(idea)).toContain('Add to calendar')
    expect(details({ ...event, idea_id: 'retired' })).toContain('Remove from calendar')
  })
})
