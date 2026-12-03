import { describe, expect, it } from 'vitest'
import { applyEvent, momentOf, startTurn, type LiveTurn } from '../src/core/turn'
import type { StopCode, TurnEvent } from '../src/core/types'

function run(events: TurnEvent[], turn: LiveTurn = startTurn('Hi')): LiveTurn {
  return events.reduce(applyEvent, turn)
}

const turnEvent: TurnEvent = { id: 1, event: 'turn', data: { thread_id: 't', client_id: 'c' } }

describe('the live turn', () => {
  it('starts waiting, with your message and nothing back', () => {
    const turn = startTurn('What is on today?')
    expect(turn).toEqual({ user: 'What is on today?', text: '', label: null, lastId: 0, ended: false, stopped: null })
    expect(momentOf(turn)).toEqual({ kind: 'waiting' })
  })

  it('stays waiting after `turn`: the backend has the message, nothing is back yet', () => {
    const turn = run([turnEvent])
    expect(turn.lastId).toBe(1)
    expect(momentOf(turn)).toEqual({ kind: 'waiting' })
  })

  it('shows the label of a `tool_call` until text arrives', () => {
    const label = 'Checking your calendar…'
    const working = run([turnEvent, { id: 2, event: 'tool_call', data: { name: 'calendar', label } }])
    expect(momentOf(working)).toEqual({ kind: 'working', label })

    const afterResult = applyEvent(working, { id: 3, event: 'tool_result', data: { name: 'calendar', ok: true } })
    expect(momentOf(afterResult)).toEqual({ kind: 'working', label })

    const answering = applyEvent(afterResult, { id: 4, event: 'delta', data: { text: 'Saturday' } })
    expect(momentOf(answering)).toEqual({ kind: 'answering' })
    expect(answering.label).toBeNull()
  })

  it('lets a second `tool_call` replace the first label', () => {
    const turn = run([
      turnEvent,
      { id: 2, event: 'tool_call', data: { name: 'calendar', label: 'Checking your calendar…' } },
      { id: 3, event: 'tool_call', data: { name: 'mail', label: 'Reading your mail…' } },
    ])
    expect(momentOf(turn)).toEqual({ kind: 'working', label: 'Reading your mail…' })
  })

  it('glues the deltas into the answer', () => {
    const turn = run([
      turnEvent,
      { id: 2, event: 'delta', data: { text: 'Saturday is' } },
      { id: 3, event: 'delta', data: { text: ' mostly open.' } },
    ])
    expect(turn.text).toBe('Saturday is mostly open.')
  })

  it('ignores an event at or below the last id, so a replay never doubles text', () => {
    const first: TurnEvent[] = [
      turnEvent,
      { id: 2, event: 'delta', data: { text: 'one ' } },
      { id: 3, event: 'delta', data: { text: 'two ' } },
    ]
    const turn = run(first)
    // Joining again from 0 replays everything, then goes on.
    const replayed = run([...first, { id: 4, event: 'delta', data: { text: 'three' } }], turn)
    expect(replayed.text).toBe('one two three')
    expect(replayed.lastId).toBe(4)
    expect(applyEvent(replayed, { id: 3, event: 'delta', data: { text: 'two ' } })).toBe(replayed)
  })

  it('ends on `done` and keeps the text that arrived', () => {
    const turn = run([
      turnEvent,
      { id: 2, event: 'delta', data: { text: 'Saturday is' } },
      { id: 3, event: 'done', data: { stopped: 'cancelled' } },
    ])
    expect(turn).toMatchObject({ ended: true, stopped: 'cancelled', text: 'Saturday is', label: null })
    expect(momentOf(turn)).toEqual({ kind: 'ended' })
  })

  it('takes nothing after `done`', () => {
    const ended = run([turnEvent, { id: 2, event: 'done', data: { stopped: null } }])
    expect(applyEvent(ended, { id: 3, event: 'delta', data: { text: 'late' } })).toBe(ended)
  })

  const codes: (StopCode | null)[] = [
    null,
    'cancelled',
    'cut_off',
    'time',
    'repeat',
    'empty',
    'model_error',
    'context_overflow',
    'max_steps',
    'working_room',
    'needs_decision',
  ]
  it.each(codes)('ends with `%s`, the code its ending line is chosen by', (stopped) => {
    const turn = run([turnEvent, { id: 2, event: 'delta', data: { text: 'a' } }, { id: 3, event: 'done', data: { stopped } }])
    expect(turn).toMatchObject({ ended: true, stopped, label: null })
    expect(momentOf(turn)).toEqual({ kind: 'ended' })
  })
})
