import { describe, expect, it } from 'vitest'
import { answerStart, applyEvent, joinStart, momentOf, startTurn, type LiveTurn } from '../src/core/turn'
import type { Source, StopCode, TurnEvent } from '../src/core/types'
import { asked, reminder, text } from './helpers'

function run(events: TurnEvent[], turn: LiveTurn = startTurn('Hi')): LiveTurn {
  return events.reduce(applyEvent, turn)
}

const turnEvent: TurnEvent = { id: 1, event: 'turn', data: { thread_id: 't', client_id: 'c' } }

describe('the live turn', () => {
  it('starts waiting, with your message and nothing back', () => {
    const turn = startTurn('What is on today?')
    expect(turn).toEqual({
      user: 'What is on today?',
      user_attachments: [],
      parts: [],
      jobs: [],
      steps: [],
      label: null,
      lastId: 0,
      ended: false,
      stopped: null,
      ending: null,
      sources: [],
      early: null,
    })
    expect(momentOf(turn)).toEqual({ kind: 'waiting' })
  })

  it('keeps what the answer read, the cited first, as their event sends them', () => {
    const sources: Source[] = [
      {
        n: 1,
        kind: 'mail',
        name: "Mark's email",
        detail: 'Re: Your lease renewal · November 3',
        text: 'I need written notice by December 31.',
        ref: { kind: 'mail', id: '18c24a9b7e01d55' },
        url: null,
        cited: true,
      },
      {
        n: 2,
        kind: 'file',
        name: 'Lease 2026.pdf',
        detail: 'Added November 18',
        text: "At least 30 days' written notice.",
        ref: { kind: 'file', id: 'file-lease' },
        url: null,
        cited: false,
      },
    ]
    const turn = run([
      turnEvent,
      { id: 2, event: 'delta', data: { text: 'Notice by December 31 [S1], 30 days ahead.' } },
      { id: 3, event: 'sources', data: { sources } },
      { id: 4, event: 'done', data: { stopped: null } },
    ])
    expect(turn.sources).toEqual(sources)
    expect(turn.parts).toEqual([{ type: 'text', text: 'Notice by December 31 [S1], 30 days ahead.' }])
    expect(turn.ended).toBe(true)
  })

  it("keeps the sentence of an ending delta as the turn's ending, not as its text", () => {
    const sentence = "qwen3.5 can't see pictures."
    const turn = run([
      turnEvent,
      { id: 2, event: 'delta', data: { text: sentence, ending: true } },
      { id: 3, event: 'done', data: { stopped: 'unsupported' } },
    ])
    expect(turn.parts).toEqual([])
    expect(turn.ending).toBe(sentence)
    expect(turn.stopped).toBe('unsupported')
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

    const afterResult = applyEvent(working, {
      id: 3,
      event: 'tool_result',
      data: { name: 'calendar', ok: true, line: 'Checked your calendar' },
    })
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
    expect(turn.parts).toEqual([{ type: 'text', text: 'Saturday is mostly open.' }])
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
    expect(replayed.parts).toEqual([{ type: 'text', text: 'one two three' }])
    expect(replayed.lastId).toBe(4)
    expect(applyEvent(replayed, { id: 3, event: 'delta', data: { text: 'two ' } })).toBe(replayed)
  })

  it('ends on `done` and keeps the text that arrived', () => {
    const turn = run([
      turnEvent,
      { id: 2, event: 'delta', data: { text: 'Saturday is' } },
      { id: 3, event: 'done', data: { stopped: 'cancelled' } },
    ])
    expect(turn).toMatchObject({
      ended: true,
      stopped: 'cancelled',
      parts: [{ type: 'text', text: 'Saturday is' }],
      label: null,
    })
    expect(momentOf(turn)).toEqual({ kind: 'ended' })
  })

  it('makes no part of the island closed: it has nothing to open again', () => {
    const turn = run([turnEvent, { id: 2, event: 'show', data: { app: null, open: null } }])
    expect(turn.parts).toEqual([])
    expect(turn.lastId).toBe(2)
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

describe("a step's early line", () => {
  const LINE = 'Here are your 6 unread emails.'
  const texts = (turn: LiveTurn) => turn.parts.filter((part) => part.type === 'text')
  // A list shown alone, after `before` (ids from 2): its step, the list, then code's line
  // while the model is asked once more. The next event's id is 10.
  const stepped = (before: TurnEvent[] = []): LiveTurn =>
    run([
      turnEvent,
      ...before,
      { id: 6, event: 'tool_call', data: { name: 'find_emails', label: 'Searching your email…' } },
      { id: 7, event: 'tool_result', data: { name: 'find_emails', ok: true, line: 'Searched your email' } },
      {
        id: 8,
        event: 'show',
        data: {
          id: 's1',
          app: 'mail',
          what: { tab: 'unread', q: null, label: 'unread' },
          rows: [],
          open: null,
          next: null,
        },
      },
      { id: 9, event: 'early', data: { text: LINE } },
    ])

  it('is drawn as the answer at once and ends the working line of its step', () => {
    const turn = stepped()
    expect(texts(turn)).toEqual([text(LINE)])
    expect(turn.label).toBeNull()
    expect(turn.early).not.toBeNull()
    expect(momentOf(turn)).toEqual({ kind: 'answering' })
    expect(turn.ended).toBe(false)
  })

  it('stays when the turn ends on it: the same line takes its place, as the chat reads back', () => {
    const turn = run(
      [
        { id: 10, event: 'delta', data: { text: LINE } },
        { id: 11, event: 'done', data: { stopped: null } },
      ],
      stepped(),
    )
    expect(texts(turn)).toEqual([text(LINE)])
    expect(turn.early).toBeNull()
  })

  it('after earlier text, stays through the blank lines that set off the text taking its place', () => {
    const gap = applyEvent(stepped([{ id: 2, event: 'delta', data: { text: 'Sure.' } }]), {
      id: 10,
      event: 'delta',
      data: { text: '\n\n' },
    })
    expect(texts(gap)).toEqual([text('Sure.'), text(LINE)])
    const ended = run(
      [
        { id: 11, event: 'delta', data: { text: LINE } },
        { id: 12, event: 'done', data: { stopped: null } },
      ],
      gap,
    )
    // as the turn is drawn with no early line: the text after the list is a part of its own
    expect(texts(ended)).toEqual([text('Sure.'), text(`\n\n${LINE}`)])
    expect(ended.parts.at(-1)).toEqual(text(`\n\n${LINE}`))
  })

  it("gives its place to the assistant's own words when it has more to say", () => {
    const words = 'Six unread: two are from Dana, and one asks you to reply by Friday.'
    const turn = run(
      [
        { id: 10, event: 'delta', data: { text: words } },
        { id: 11, event: 'done', data: { stopped: null } },
      ],
      stepped(),
    )
    expect(texts(turn)).toEqual([text(words)])
  })

  it("stands above the next step's working line when the turn goes on, and that step's line takes its place", () => {
    const going = applyEvent(stepped(), {
      id: 10,
      event: 'tool_call',
      data: { name: 'screen', label: 'Opening Calendar…' },
    })
    expect(texts(going)).toEqual([text(LINE)])
    expect(momentOf(going)).toEqual({ kind: 'working', label: 'Opening Calendar…' })

    const next = run(
      [
        { id: 11, event: 'tool_result', data: { name: 'screen', ok: true, line: 'Opened Calendar' } },
        { id: 12, event: 'early', data: { text: 'Opened Calendar.' } },
      ],
      going,
    )
    expect(texts(next)).toEqual([text('Opened Calendar.')])
    expect(next.label).toBeNull()
  })

  it('is gone at the end of a turn that went on and ended with no text in its place', () => {
    const question = reminder('call_1')
    const turn = run(
      [
        { id: 10, event: 'decision', data: question },
        { id: 11, event: 'done', data: { stopped: 'needs_decision' } },
      ],
      stepped(),
    )
    expect(turn.parts.filter((part) => part.type !== 'shown')).toEqual([asked(question)])
    expect(turn.early).toBeNull()
  })
})

describe('a live turn that asks before a change', () => {
  const question = reminder('call_1')

  it('adds a question as a waiting card after the text before it, and ends needing a decision', () => {
    const turn = run([
      turnEvent,
      { id: 2, event: 'delta', data: { text: 'I can add that.' } },
      { id: 3, event: 'decision', data: question },
    ])
    expect(turn.parts).toEqual([text('I can add that.'), asked(question)])
    expect(momentOf(turn)).toEqual({ kind: 'asking' })

    const ended = applyEvent(turn, { id: 4, event: 'done', data: { stopped: 'needs_decision' } })
    expect(ended).toMatchObject({ ended: true, stopped: 'needs_decision' })
  })

  it('after a yes: the card shows the dot, then the label, then its outcome; the text after it is a new part', () => {
    let turn = startTurn('Remind me', answerStart([asked(question)], 'call_1', 'yes')!)
    expect(momentOf(turn)).toEqual({ kind: 'doing', label: null })

    turn = applyEvent(turn, { id: 1, event: 'tool_call', data: { name: 'reminder_add', label: 'Adding the reminder…' } })
    expect(momentOf(turn)).toEqual({ kind: 'doing', label: 'Adding the reminder…' })

    turn = applyEvent(turn, { id: 2, event: 'outcome', data: { request_id: 'call_1', outcome: 'done' } })
    expect(turn.parts).toEqual([asked(question, 'done')])
    // The change's sentence goes with it: no working line under the receipt.
    expect(turn.label).toBeNull()
    expect(momentOf(turn)).toEqual({ kind: 'waiting' })

    turn = run(
      [
        { id: 3, event: 'delta', data: { text: 'Done. ' } },
        { id: 4, event: 'delta', data: { text: "I'll remind you." } },
      ],
      turn,
    )
    expect(turn.parts).toEqual([asked(question, 'done'), text("Done. I'll remind you.")])
  })

  it('sets an outcome once: a replayed outcome changes nothing, a later one for another question only that one', () => {
    const other = reminder('call_2')
    const turn = run(
      [{ id: 1, event: 'outcome', data: { request_id: 'call_1', outcome: 'declined' } }],
      startTurn('Remind me', [asked(question), asked(other)]),
    )
    expect(turn.parts).toEqual([asked(question, 'declined'), asked(other)])
    expect(applyEvent(turn, { id: 1, event: 'outcome', data: { request_id: 'call_1', outcome: 'declined' } })).toBe(turn)
    const again = applyEvent(turn, { id: 2, event: 'outcome', data: { request_id: 'call_1', outcome: 'declined' } })
    expect(again.parts).toEqual(turn.parts)
  })

  it('keeps each step that ended, in order, through the answer and its end', () => {
    const searched = { name: 'web_search', ok: true, line: 'Searched the web: tide times' }
    const unread = { name: 'web_fetch', ok: false, line: 'tides.example.com: could not be read' }
    const turn = run([
      turnEvent,
      { id: 2, event: 'tool_call', data: { name: 'web_search', label: 'Searching the web: tide times…' } },
      { id: 3, event: 'tool_result', data: searched },
      { id: 4, event: 'tool_call', data: { name: 'web_fetch', label: 'Reading tides.example.com…' } },
      { id: 5, event: 'tool_result', data: unread },
      { id: 6, event: 'delta', data: { text: 'High tide is at 4.' } },
      { id: 7, event: 'done', data: { stopped: null } },
    ])
    expect(turn.steps).toEqual([searched, unread])
    expect(turn.ended).toBe(true)
    // a replayed result adds nothing
    expect(applyEvent(run([turnEvent, { id: 2, event: 'tool_result', data: searched }]), { id: 2, event: 'tool_result', data: searched }).steps).toEqual([searched])
  })

  it('a step in progress is no step: only its sentence shows until its result', () => {
    const turn = run([turnEvent, { id: 2, event: 'tool_call', data: { name: 'web_search', label: 'Searching the web: tides…' } }])
    expect(turn.steps).toEqual([])
    expect(momentOf(turn)).toEqual({ kind: 'working', label: 'Searching the web: tides…' })
  })

  it('after a yes, the change is the receipt and no step; the steps before the question and after it are kept', () => {
    const before = { name: 'list_reminders', ok: true, line: 'Checked your reminders for Thursday, May 16' }
    const after = { name: 'find_people', ok: true, line: 'Looked for Mark in People' }
    let turn = startTurn('Remind me', answerStart([asked(question)], 'call_1', 'yes')!, [], [], [before])
    turn = run(
      [
        { id: 1, event: 'tool_call', data: { name: 'add_reminder', label: 'Adding the reminder "buy milk"…' } },
        { id: 2, event: 'outcome', data: { request_id: 'call_1', outcome: 'done' } },
        { id: 3, event: 'tool_call', data: { name: 'find_people', label: 'Looking for Mark in People…' } },
        { id: 4, event: 'tool_result', data: after },
        { id: 5, event: 'done', data: { stopped: null } },
      ],
      turn,
    )
    expect(turn.steps).toEqual([before, after])
    expect(turn.parts).toEqual([asked(question, 'done')])
  })

  it('ignores an outcome for a question it does not hold', () => {
    const turn = run(
      [{ id: 1, event: 'outcome', data: { request_id: 'call_9', outcome: 'done' } }],
      startTurn('Remind me', [asked(question)]),
    )
    expect(turn.parts).toEqual([asked(question)])
  })
})

describe('where a live turn starts', () => {
  const first = reminder('call_1')
  const second = reminder('call_2')

  it('joins a running turn from its last question that is no longer waiting, or from nothing', () => {
    expect(joinStart([])).toEqual([])
    expect(joinStart([text('Looking.')])).toEqual([])
    expect(joinStart([text('Sure.'), asked(first)])).toEqual([])
    expect(joinStart([text('Sure.'), asked(first, 'doing')])).toEqual([text('Sure.'), asked(first, 'doing')])
    expect(
      joinStart([asked(first, 'done'), text('Done.'), asked(second, 'declined'), text('Okay.')]),
    ).toEqual([asked(first, 'done'), text('Done.'), asked(second, 'declined')])
  })

  it('answers a question from the recorded parts up to it: doing after a yes, as it was after a no', () => {
    const parts = [text('Sure.'), asked(first), text('ignored')]
    expect(answerStart(parts, 'call_1', 'yes')).toEqual([text('Sure.'), asked(first, 'doing')])
    expect(answerStart(parts, 'call_1', 'no')).toEqual([text('Sure.'), asked(first)])
    expect(answerStart(parts, 'call_9', 'yes')).toBeNull()
  })
})
