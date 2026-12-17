import { createRef } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DraftFoot } from '../src/components/MailDrafts'
import { createApi } from '../src/core/api'
import { FOOT_AT_START, footAfter, type Foot } from '../src/core/hand'
import { draftIds, GMAIL_ASKS, refusedSend, UNANSWERED_LINE, type DraftFields } from '../src/core/mail'
import type { OpenDraft } from '../src/core/types'

// Gmail's own confirmation of a send, put to the person in the draft's foot: the send
// pressed (no question of the app's own first), Gmail's question with Cancel and Send, the
// answer on its way, and how it ended. Every state is drawn in one block of the same
// parts, the ones not shown invisible, so the foot keeps its size.

afterEach(() => {
  vi.unstubAllGlobals()
})

const DRAFT: OpenDraft = {
  ref: { kind: 'draft', id: 'draft-2' },
  to: 'priya.shah@example.com',
  subject: 'Garden plan for spring',
  body: 'Hi Priya',
  when: '9:27 AM',
  reply: null,
  confirms: true,
}
const ASKS = { id: 'ask-1', text: 'Send this email to priya.shah@example.com?', choices: null }
const run = (events: Parameters<typeof footAfter<DraftFields>>[1][], from: Foot<DraftFields> = FOOT_AT_START) =>
  events.reduce(footAfter<DraftFields>, from)

/** The foot of `open` in the state `foot`, as drawn. */
function foot(state: Foot<DraftFields>, open: OpenDraft = DRAFT) {
  const ref = () => createRef<HTMLButtonElement>()
  const noop = () => {}
  return renderToStaticMarkup(
    <DraftFoot
      open={open}
      foot={state}
      ids={draftIds(null)}
      waiting={false}
      sendRef={ref()}
      editRef={ref()}
      deleteRef={ref()}
      cancelRef={ref()}
      onSend={noop}
      onAnswer={noop}
      onEdit={noop}
      onDelete={noop}
      onKeep={noop}
    />,
  )
}

/** Whether the question's words and buttons are shown, and whether the actions are. */
function layers(html: string) {
  const words = /<div class="min-w-0 ?(invisible)?">/.exec(html)
  const question = /<div role="group" aria-labelledby="send-question" class="[^"]*?( invisible)?">/.exec(html)
  const actions = /<div [^>]*class="flex flex-wrap gap-2 ?(invisible)?">/.exec(html)
  expect([words, question, actions].every((found) => found !== null), 'every layer is laid out').toBe(true)
  return { question: !words![1] && !question![1], actions: !actions![1] }
}

describe("Gmail's own confirmation, in the draft's foot", () => {
  it('a press of Send goes at once, and Gmail’s question takes the foot; its answer goes, then the foot closes', () => {
    const pressed = run([{ type: 'press' }])
    expect(pressed).toEqual({ mode: 'confirming', line: null, saving: true })
    const asked = footAfter(pressed, { type: 'answer', outcome: { done: false, line: null, close: false, asks: ASKS } })
    expect(asked).toEqual({ mode: 'confirming', line: null, saving: false, asks: ASKS })
    const answering = run([{ type: 'send' }], asked)
    expect(answering).toEqual({ mode: 'confirming', line: null, saving: true, asks: ASKS })
    expect(run([{ type: 'cancel' }], answering), 'not while the answer goes').toBe(answering)
    expect(footAfter(answering, { type: 'answer', outcome: { done: true } })).toEqual(FOOT_AT_START)
    // not from the form, nor from a delete asked
    expect(run([{ type: 'correct', text: { to: '', subject: '', body: '' } }, { type: 'press' }]).mode).toBe('correcting')
    expect(run([{ type: 'erase' }, { type: 'press' }]).mode).toBe('erasing')
  })

  it('Cancel closes it saying nothing; unanswered or unanswerable, the foot says nothing was sent', () => {
    const answering: Foot<DraftFields> = { mode: 'confirming', line: null, saving: true, asks: ASKS }
    expect(footAfter(answering, { type: 'answer', outcome: refusedSend('declined') })).toEqual(FOOT_AT_START)
    expect(footAfter(answering, { type: 'answer', outcome: refusedSend('unanswered') })).toEqual({
      mode: 'actions',
      line: UNANSWERED_LINE,
    })
    expect(UNANSWERED_LINE).toBe("Not sent: the confirmation wasn't answered.")
    expect(refusedSend('unanswerable')).toEqual({
      done: false,
      line: "Gmail asked for something Splash can't answer here. Nothing was sent.",
      close: true,
    })
    expect(footAfter(answering, { type: 'answer', outcome: refusedSend('mailbox_changed') })).toEqual({
      mode: 'actions',
      line: 'Your Gmail sign-in changed. Nothing was sent. Check the account before trying again.',
    })
    // a refusal before the question, as before
    const pressed: Foot<DraftFields> = { mode: 'confirming', line: null, saving: true }
    expect(footAfter(pressed, { type: 'answer', outcome: refusedSend('not_connected') })).toEqual({
      mode: 'actions',
      line: "Gmail isn't connected, so nothing was sent.",
    })
  })

  it('shows Gmail’s question: whom it goes to, the subject muted, Gmail’s words under them, Cancel and Send', () => {
    const html = foot({ mode: 'confirming', line: null, saving: false, asks: ASKS })
    expect(layers(html)).toEqual({ question: true, actions: false })
    expect(html).toContain(
      '<p id="send-question" title="Send to priya.shah@example.com · Garden plan for spring" class="truncate text-row text-ink">' +
        'Send to priya.shah@example.com<span class="text-ink-muted"> · Garden plan for spring</span></p>',
    )
    expect(html).toContain(`line-clamp-2 min-h-[2lh] text-meta wrap-break-word text-ink-muted">${GMAIL_ASKS} ${ASKS.text}</p>`)
    expect(GMAIL_ASKS).toBe('Gmail asks:')
    // Cancel quiet and shown, Send filled, the only filled button seen
    expect(html).toMatch(/<button type="button" class="[^"]*text-ink-muted[^"]*">Cancel<\/button>/)
    expect(html).not.toMatch(/class="[^"]* invisible">Cancel<\/button>/)
    const seen = html.replace(/<div class="flex flex-wrap gap-2 invisible">.*?<\/button><\/div>/, '')
    expect(seen.match(/bg-ink text-paper/g)).toHaveLength(1)
  })

  it('a choice Gmail asks shows its own options as buttons of one weight, with Cancel, and no Send of ours', () => {
    const choices = ['Allow once', 'Always allow this tool', "Don't allow", '<i>Never</i>']
    const asks = { id: 'a', text: 'Allow mcp to use send_message?', choices }
    const html = foot({ mode: 'confirming', line: null, saving: false, asks })
    const group = /<div role="group" aria-labelledby="send-question" class="([^"]*)">(.*?)<\/div>/.exec(html)
    expect(group, 'the question is laid out').not.toBeNull()
    const [, classes, buttons] = group!
    expect(classes).not.toContain('invisible')
    expect(classes).toContain('flex-wrap')
    const labels = [...buttons.matchAll(/<button[^>]*>(?:<span[^>]*>)?(.*?)(?:<\/span>)?<\/button>/g)].map((m) => m[1])
    expect(labels).toEqual(['Cancel', 'Allow once', 'Always allow this tool', 'Don&#x27;t allow', '&lt;i&gt;Never&lt;/i&gt;'])
    expect(buttons).not.toContain('bg-ink text-paper') // none is drawn as the one that sends
    expect(buttons).not.toContain('<i>')
  })

  it('a choice is answered with the position of the option picked, in figures', async () => {
    const sent: unknown[] = []
    vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
      sent.push(JSON.parse(String(init.body)))
      return Response.json({ changed: [DRAFT.ref], line: null, note: null })
    })
    const api = createApi('http://backend')
    await api.sendDraft('draft-2', null, { answer: { id: 'a', accept: true, choice: 1 } })
    await api.sendDraft('draft-2', null, { answer: { id: 'a', accept: false, choice: 1 } })
    expect(sent).toMatchObject([
      { action: 'send_answer', text: 'a', fields: { answer: '1' } },
      { action: 'send_answer', text: 'a', fields: { answer: 'cancel' } },
    ])
  })

  it('the question the backend sends carries its options, or none', async () => {
    const asks = { id: 'a', text: 'Allow?', choices: [{ label: 'Allow once' }, { label: "Don't allow" }, { nope: 1 }] }
    vi.stubGlobal('fetch', async () => Response.json({ asks }))
    const fields = { to: DRAFT.to, subject: DRAFT.subject, body: DRAFT.body }
    expect(await createApi('http://backend').sendDraft('draft-2', null, { fields })).toEqual({
      kind: 'asks',
      asks: { id: 'a', text: 'Allow?', choices: ['Allow once', "Don't allow"] },
    })
    vi.stubGlobal('fetch', async () => Response.json({ asks: { id: 'b', text: 'Send?' } }))
    expect(await createApi('http://backend').sendDraft('draft-2', null, { fields })).toEqual({
      kind: 'asks',
      asks: { id: 'b', text: 'Send?', choices: null },
    })
  })

  it('Gmail’s words are text: no markup is drawn from them, and they are cut to two lines', () => {
    const html = foot({ mode: 'confirming', line: null, saving: false, asks: { id: 'a', text: 'Send <b>now</b>?', choices: null } })
    expect(html).toContain(`${GMAIL_ASKS} Send &lt;b&gt;now&lt;/b&gt;?`)
    expect(html).not.toContain('<b>')
  })

  it('the app’s own question is the same block, without Gmail’s line (its place kept)', () => {
    const own = foot({ mode: 'confirming', line: null, saving: false }, { ...DRAFT, confirms: false })
    expect(layers(own)).toEqual({ question: true, actions: false })
    expect(own).toContain('Send to priya.shah@example.com<span class="text-ink-muted"> · Garden plan for spring</span>')
    expect(own).not.toContain(GMAIL_ASKS)
    expect(own).toContain('line-clamp-2 min-h-[2lh] text-meta wrap-break-word text-ink-muted"></p>')
  })

  it('pressed, Send says "Sending…" in place and the actions are off; answering, Cancel goes and Send says "Sending…"', () => {
    const pressed = foot({ mode: 'confirming', line: null, saving: true })
    expect(layers(pressed)).toEqual({ question: false, actions: true })
    expect(pressed).toMatch(/aria-disabled="true"[^>]*><span class="grid"><span class="[^"]* invisible">/)
    expect(pressed.match(/aria-disabled="true"/g)).toHaveLength(3)

    const answering = foot({ mode: 'confirming', line: null, saving: true, asks: ASKS })
    expect(layers(answering)).toEqual({ question: true, actions: false })
    expect(answering).toMatch(/class="[^"]* invisible">Cancel<\/button>/)
    expect(answering).toMatch(/justify-center ">Sending…<\/span>/)
  })

  it('a refusal shows its line where the question’s words were, the actions back', () => {
    const html = foot({ mode: 'actions', line: UNANSWERED_LINE })
    expect(layers(html)).toEqual({ question: false, actions: true })
    expect(html).toContain('<p class="wrap-break-word">Not sent: the confirmation wasn&#x27;t answered.</p>')
    expect(html).not.toContain(GMAIL_ASKS)
  })

  it('every state lays out both layers, the question’s and the actions’, so the foot keeps its size', () => {
    const states: Foot<DraftFields>[] = [
      FOOT_AT_START,
      { mode: 'confirming', line: null, saving: true },
      { mode: 'confirming', line: null, saving: false, asks: ASKS },
      { mode: 'confirming', line: null, saving: true, asks: ASKS },
      { mode: 'actions', line: UNANSWERED_LINE },
      { mode: 'erasing', line: null, saving: false },
    ]
    for (const state of states) {
      const html = foot(state)
      layers(html)
      // the two lines kept for Gmail's words are laid out in every state, shown or not
      expect(html).toContain('line-clamp-2 min-h-[2lh] text-meta')
      expect(html.match(/<button/g)).toHaveLength(5)
    }
  })
})

describe("Gmail's own confirmation, sent", () => {
  it('a send answers the question Gmail asks; the answer goes as `send_answer`, with the question’s id', async () => {
    const sent: RequestInit[] = []
    const answers = [
      Response.json({ asks: ASKS }),
      Response.json({ changed: [DRAFT.ref], line: 'You sent the email to priya.shah@example.com.' }),
    ]
    vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
      sent.push(init)
      return answers.shift()!
    })
    const api = createApi('http://backend')
    const fields = { to: DRAFT.to, subject: DRAFT.subject, body: DRAFT.body }
    expect(await api.sendDraft('draft-2', 't1', { fields })).toEqual({ kind: 'asks', asks: ASKS })
    expect(JSON.parse(sent[0]!.body as string)).toEqual({ action: 'send', thread_id: 't1', fields })
    expect(await api.sendDraft('draft-2', 't1', { answer: { id: 'ask-1', accept: true } })).toEqual({
      kind: 'done',
      changed: [DRAFT.ref],
      line: 'You sent the email to priya.shah@example.com.',
      note: null,
    })
    expect(JSON.parse(sent[1]!.body as string)).toEqual({
      action: 'send_answer',
      thread_id: 't1',
      text: 'ask-1',
      fields: { answer: 'send' },
    })
    expect(sent[1]!.keepalive).toBe(false)
  })

  it('Cancel goes as `cancel`, and goes with the page as it is left', async () => {
    const sent: RequestInit[] = []
    vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
      sent.push(init)
      return Response.json({ error: 'declined' }, { status: 409 })
    })
    const thrown = await createApi('http://backend')
      .sendDraft('draft-2', null, { answer: { id: 'ask-1', accept: false } }, true)
      .catch((error: unknown) => error)
    expect((thrown as { error: string }).error).toBe('declined')
    expect(JSON.parse(sent[0]!.body as string)).toEqual({ action: 'send_answer', text: 'ask-1', fields: { answer: 'cancel' } })
    expect(sent[0]!.keepalive).toBe(true)
  })

  it('a send Gmail did not ask about carries its note for the person', async () => {
    const note = "Sent. Gmail didn't ask to confirm this time, so Splash will ask you itself before the next send."
    vi.stubGlobal('fetch', async () => Response.json({ changed: [DRAFT.ref], line: null, note }))
    const fields = { to: DRAFT.to, subject: DRAFT.subject, body: DRAFT.body }
    expect(await createApi('http://backend').sendDraft('draft-2', null, { fields })).toEqual({
      kind: 'done',
      changed: [DRAFT.ref],
      line: null,
      note,
    })
  })
})
