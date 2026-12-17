import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { DayIsland } from '../src/components/DayIsland'
import { MorningView } from '../src/components/MorningView'
import { receiptFor } from '../src/components/dayNotices'
import type { Finding, Morning } from '../src/core/day'
import { Looks } from '../src/core/looks'
import { ServicesContext, type Services } from '../src/services'

const research = {
  decision: 'confirmed', checked_on: '2026-12-14',
  why: 'You like photography and birds.',
  check: 'The two calendars agree on Saturday morning.',
  next_step: 'Take two photos of a moving bird.',
} satisfies NonNullable<Finding['research']>
const finding: Finding = {
  id: 'notice-a', version: 'v2', kind: 'discovery', idea_id: null,
  summary: 'A free bird walk this Saturday.', expires_at: '2026-12-19T09:00:00',
  research, sources: [
    { title: 'Organizers', text: 'Meet at the park.', published: '2026-12-13' },
    { title: 'Park calendar', text: 'Open walk <Saturday>.', published: null },
  ],
}
const day: Morning = {
  at: '2026-12-16T08:48:00', revision: 5, name: 'Mira', mail_available: true, night_status: 'ready',
  phase: 'brief', ideas: [], nudge: null, can_start: false, minutes_free: null, items: [], exercise: null, next_time: null,
  findings: [finding],
}
function brief(item: Finding, disabled = false) {
  return renderToStaticMarkup(
    <MorningView morning={{ ...day, findings: [item] }} disabled={disabled} change={() => {}} />,
  )
}

describe('Research in the brief', () => {
  it('keeps the summary and question entry visible while evidence and sources are collapsed', () => {
    const html = brief(finding)
    const [first, detail, sources] = html.split('<details')
    expect(first).toContain('Ask Splash about ' + finding.summary)
    expect(first).not.toContain(research.check)
    expect(detail).toContain('What I checked')
    expect(detail).toContain('dateTime="2026-12-14"')
    for (const text of [research.why, research.check, research.next_step]) expect(detail).toContain(text)
    expect(detail).not.toContain('Meet at the park.')
    expect(sources).toContain('Sources (2)')
    expect(sources).toContain('dateTime="2026-12-13"')
    expect(sources).toContain('Meet at the park.')
    expect(sources).toContain('Open walk &lt;Saturday&gt;.')
    expect(html).not.toMatch(/<details[^>]* open|Invalid Date/)
    expect(html).toContain('Dismiss this finding')
  })

  it.each(['blocked', 'uncertain'] as const)('withholds the exercise when the result is %s', decision => {
    const check = 'The organizers changed their start time.'
    const html = brief({ ...finding, research: { ...research, decision, check } })
    expect(html).toContain(check)
    expect(html).not.toContain(research.next_step)
    expect(html).not.toContain('One way to start')
  })

  it('keeps carried findings in the earlier section and limits dismissal to researched findings', () => {
    const html = brief({ ...finding, carried: true }, true)
    expect(html).toMatch(/<fieldset disabled=""[^>]*>[\s\S]*From earlier this week[\s\S]*What I checked[\s\S]*Dismiss this finding/)
    const simple = brief({ ...finding, research: null })
    expect(simple).toContain('Ask Splash about ' + finding.summary)
    expect(simple).not.toMatch(/What I checked|Dismiss this finding|Sources \(/)
  })

  it('shows a receipt only in the Island once the lead is gone', () => {
    const action = { action: 'dismiss_finding', finding_id: finding.id, version: finding.version } as const
    expect(receiptFor(action, day)).toBeNull()
    const after = { ...day, findings: [], revision: day.revision + 1 }
    const html = renderToStaticMarkup(
      <ServicesContext value={{ looks: new Looks() } as Services}>
        <DayIsland morning={after} receipt={receiptFor(action, after)} disabled={false} change={() => {}}>
          <MorningView morning={after} disabled={false} change={() => {}} />
        </DayIsland>
      </ServicesContext>,
    )
    const [island, brief] = html.split('<fieldset')
    expect(island).toContain('Finding dismissed.')
    expect(brief).not.toContain('Finding dismissed.')
    expect(island).not.toMatch(/calendar|Undo|Marked done/i)
  })
})
