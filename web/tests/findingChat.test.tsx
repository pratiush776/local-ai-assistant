import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, expect, it, vi } from 'vitest'
import { FindingChatLog, KeepReport } from '../src/components/DayIsland'
import { createApi, type FindingReply } from '../src/core/api'
import type { Finding } from '../src/core/day'
import { appendExchange, keepUpdate, priorReport } from '../src/core/findingChat'

const update: FindingReply = { record_reply: 'update', answer: 'Thanks for the update.', sources: [] }
const recall: FindingReply = {
  record_reply: 'recall', answer: 'Two panels needed another coat.',
  sources: [{ title: 'Workshop log', text: 'Two remain.' }],
}
const first = appendExchange([], 'answer', 'One panel left.', update)
const finding: Finding = {
  id: 'panels', kind: 'investigation', idea_id: null, version: 'v1', record: 'question',
  summary: 'Set · Which panel is left?', expires_at: '2026-12-18T00:00:00',
  sources: recall.sources, linked_idea: 'Repaint the backdrop',
}
const eligible = { ...update, can_keep: true, keep_token: 'preview-key' }

afterEach(() => vi.unstubAllGlobals())

it('offers only the latest approved report, with its consequence and no automatic save', () => {
  const turns = appendExchange(first, 'question', 'I finished both.', eligible)
  const change = vi.fn()
  const draw = (entry: Finding) => renderToStaticMarkup(<KeepReport finding={entry} turns={turns} disabled={false} change={change} />)
  const html = draw(finding)
  expect(html).toMatch(/Pauses “Repaint the backdrop”\..*type="button".*Keep for this task/)
  expect(html).not.toMatch(/preview-key|calendar|I finished both/)
  const corrected = { ...finding, record: 'answer' as const, correction: { text: 'One left.', at: '2026-12-16T08:10:00' } }
  expect(draw(corrected)).toMatch(/Replaces your previous update.*Keeps “Repaint the backdrop” paused/)
  expect(draw({ ...finding, record: null })).toBe('')
  expect(change).not.toHaveBeenCalled()
  for (const reply of [update, { ...eligible, can_keep: false }, { ...eligible, keep_token: null }, recall,
    { ...eligible, record_reply: 'stop' as const }]) {
    expect(keepUpdate(finding, appendExchange(turns, 'question', 'Wait.', reply))).toBeNull()
  }
})

it('uses the exact preview text and version for Keep, never sending the token again on Undo', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json(eligible))
    .mockResolvedValueOnce(Response.json({})).mockResolvedValueOnce(Response.json({}))
  vi.stubGlobal('fetch', fetch)
  const api = createApi('')
  const question = 'Actually, both  done.\nThe <left> one too!'
  const turns = appendExchange(first, 'question', question, await api.askFinding(7, 'panels', 'v1', question))
  const action = keepUpdate(finding, turns)
  expect(fetch).toHaveBeenCalledTimes(1)
  await api.changeMorning(7, action!)
  expect(fetch).toHaveBeenNthCalledWith(2, '/v0/day/morning', expect.objectContaining({ method: 'POST' }))
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({
    revision: 7, action: 'keep_update', finding_id: 'panels', version: 'v1', update_text: question, keep_token: 'preview-key',
  })
  await api.changeMorning(8, { action: 'undo_update', finding_id: 'panels', version: 'v2' })
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({ revision: 8, action: 'undo_update', finding_id: 'panels', version: 'v2' })
})

it('quotes only the latest report available at each recall and keeps citations with the saved note', () => {
  const past = appendExchange(first, 'answer', 'Where are we?', recall)
  const reports = appendExchange(past, 'answer', 'Both done <finally>!', update)
  const more = appendExchange(reports, 'answer', 'Which shop?', { answer: 'Unknown.', sources: [] })
  const turns = appendExchange(more, 'answer', 'What remains?', recall)
  expect(turns[1].update).toBe('One panel left.')
  expect(turns.at(-1)?.update).toBe('Both done <finally>!')
  const html = renderToStaticMarkup(<FindingChatLog turns={turns.slice(-1)} record="answer" />)
  expect(html).toMatch(/Your latest chat update.*<blockquote[^>]*>“Both done &lt;finally&gt;!”<\/blockquote>.*<details>.*Saved note.*Two panels.*Sources \(1\).*Workshop log/)
  expect(html).not.toMatch(/One panel left|Thanks for the update|<details open/)
})

it('does not label a clarification as a saved fact', () => {
  const turns = appendExchange(first, 'question', 'What was the question?', {
    record_reply: 'recall', answer: 'Which panel was it?', sources: [],
  })
  const html = renderToStaticMarkup(<FindingChatLog turns={turns} record="question" />)
  expect(html).toContain('Earlier question')
  expect(html).not.toMatch(/Saved note|Sources/)
})

it('clears reports on stop and starts a new context without any prior update', () => {
  const stopped = appendExchange(first, 'answer', 'Stop', { record_reply: 'stop', answer: 'Okay.', sources: [] })
  expect(stopped).toHaveLength(1)
  for (const turns of [stopped, []]) {
    const next = appendExchange(turns, 'answer', 'What remains?', recall)
    const html = renderToStaticMarkup(<FindingChatLog turns={next} record="answer" />)
    expect(html).toContain('Workshop log')
    expect(html).not.toMatch(/latest chat update|One panel left|Saved note/)
  }
  expect(appendExchange(first, null, 'Another topic?', recall).at(-1)?.update).toBeUndefined()
})

it('does not send the previous update back with the question', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json(update)).mockResolvedValueOnce(Response.json(recall))
  vi.stubGlobal('fetch', fetch)
  const api = createApi('')
  const report = 'The paint is dry.'
  const turns = appendExchange([], 'answer', report, await api.askFinding(7, 'panels', 'v1', report))
  const question = 'What remains?'
  const next = appendExchange(turns, 'answer', question, await api.askFinding(7, 'panels', 'v1', question))
  expect(next[1].update).toBe(report)
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ revision: 7, id: 'panels', version: 'v1', question })
})

it.each(['who', 'which'] as const)('sends one owner report after a %s clarification, with no transcript', async clarify => {
  const report = 'We finished the panels.'
  const question = 'I did both.'
  const pending = appendExchange(first, 'question', report, { answer: 'Who painted them?', sources: [], clarify })
  expect(keepUpdate(finding, pending)).toBeNull()
  expect(priorReport(null, pending)).toBeUndefined()
  expect(priorReport('answer', [])).toBeUndefined()
  const fetch = vi.fn().mockResolvedValue(Response.json(eligible))
  vi.stubGlobal('fetch', fetch)
  const reply = await createApi('').askFinding(7, finding.id, finding.version, question, priorReport(finding.record, pending))
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
    revision: 7, id: finding.id, version: finding.version, question, prior_report: report,
  })
  const turns = appendExchange(pending, finding.record, question, reply)
  expect(priorReport(finding.record, turns)).toBeUndefined()
  expect(priorReport(finding.record, turns.slice(0, -1))).toBeUndefined()
  const stopped = appendExchange(pending, 'question', 'Stop', { ...update, record_reply: 'stop' })
  expect(priorReport(finding.record, stopped)).toBeUndefined()
})

it('previews, keeps and recalls the same reviewed words after a short reply', () => {
  const reviewed_text = 'Both done. I painted the two <left> panels.'
  const asked = appendExchange([], 'question', 'Both done.', { clarify: 'which', answer: 'Which ones?', sources: [] })
  const turns = appendExchange(asked, 'question', 'The left ones.', { ...eligible, reviewed_text })
  const html = renderToStaticMarkup(<KeepReport finding={finding} turns={turns} disabled={false} change={vi.fn()} />)
  expect(html).toMatch(/<blockquote[^>]*>“Both done\. I painted the two &lt;left&gt; panels\.”<\/blockquote>.*Keep for this task/)
  expect(html).not.toContain('preview-key')
  expect(keepUpdate(finding, turns)?.update_text).toBe(reviewed_text)
  expect(appendExchange(turns, finding.record, 'What did I say?', recall).at(-1)?.update).toBe(reviewed_text)
})
