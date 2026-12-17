import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router'
import { expect, it } from 'vitest'
import { MorningView } from '../src/components/MorningView'
import type { Finding, Morning } from '../src/core/day'

const comparison: Finding = {
  kind: 'comparison', id: 'question', version: '1', summary: 'The delays differ.', idea_id: null,
  expires_at: '2026-12-22T00:00:00',
  sources: [{ title: 'Practice', text: 'Notes <one>', published: '2026-12-13' }],
  comparison: {
    as_of: '2026-12-16',
    question: 'Did practice help?', condition: '2 days', state: 'gap',
    explanation: 'Compare after the same delay.',
    rows: [
      { option: 'Intervals', condition: '3 days', score: 2, total: 5, comparable: false },
      { option: 'Slow practice', condition: '2 days', score: 3, total: 5, comparable: true },
    ],
    steps: ['Try two new passages.'],
  },
}
function brief(findings: Finding[]) {
  const day: Morning = {
    at: '2026-12-16T08:48:00', revision: 7, name: 'Mira', mail_available: true, night_status: 'ready',
    phase: 'brief', ideas: [], nudge: null, can_start: false, minutes_free: null, items: [], exercise: null, next_time: null,
    findings,
  }
  return renderToStaticMarkup(
    <MemoryRouter><MorningView morning={day} disabled={false} change={() => {}} /></MemoryRouter>,
  )
}

it('leaves the decision, evidence, test and conversation at progressive levels of detail', () => {
  const [first, table, plan, sources] = brief([comparison]).split('<details')
  expect(first).toContain('Ask Splash about The delays differ.')
  expect(first).not.toContain('3 days')
  expect(table).toContain('Compare notes')
  expect(table).toContain('3 days')
  expect(table).toContain('2/5')
  expect(table).toContain('3/5')
  expect(table).toContain('Compare after the same delay.')
  expect(plan).toContain('A fairer test')
  expect(plan).toContain('Try two new passages.')
  expect(sources).toContain('Sources (1)')
  expect(sources).toContain('Notes &lt;one&gt;')
  expect(sources).toContain('dateTime="2026-12-13"')
  expect(sources).toContain('href="/"')
  expect(sources).toContain('Discuss in new chat')
  expect(sources).toContain('Dismiss comparison')
  expect(brief([comparison])).not.toMatch(/<details[^>]* open/)
})

it('keeps schedule changes visible and offers more research on demand', () => {
  const plain = { ...comparison, comparison: null }
  const [primary, more] = brief([comparison,
    { ...plain, kind: 'study', id: 'other', summary: 'More study tips' },
    { ...plain, kind: 'update', id: 'room', summary: 'Room moved' },
  ]).split('More from overnight')
  expect(primary).toContain('Room moved')
  expect(primary).toContain('The delays differ.')
  expect(primary).not.toContain('More study tips')
  expect(more).toContain('More study tips')
  expect(brief([])).not.toContain('Compare notes')
})

it('shows one invitation to reply and keeps background findings folded', () => {
  const lead: Finding = {
    ...comparison,
    initiative: { surface: 'brief', reason: 'Your recital is tomorrow.', question: 'Do you have a later score?' },
    comparison: {
      ...comparison.comparison!,
      motivation: { title: 'From your conversation', text: 'I want steadier timing.', published: '2026-12-14' },
    },
  }
  const other: Finding = {
    ...comparison, id: 'other', kind: 'study', summary: 'Check these notes', comparison: null,
    initiative: { surface: 'context', reason: 'This can wait.', question: null },
  }
  const [visible, background] = brief([lead, other]).split('More to explore')
  expect(visible).toContain('Do you have a later score?')
  expect(visible).toContain('Reply')
  expect(visible).toContain('Your recital is tomorrow.')
  expect(visible).toContain('I want steadier timing.')
  expect(visible).not.toContain('Check these notes')
  expect(background).toContain('Check these notes')
  expect(brief([other])).toContain('No new findings to share.')
  expect(brief([other])).not.toContain('Reply')
})
