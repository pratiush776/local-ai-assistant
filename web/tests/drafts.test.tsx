import { QueryClient, type InfiniteData } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ListFeed } from '../src/components/AppList'
import { AppShell, type RowWait } from '../src/components/AppShell'
import { MailOpen, MailRows } from '../src/components/MailApp'
import { ActionsLine, DraftOpen, DraftRows, NewSubjectLine } from '../src/components/MailDrafts'
import { ApiError, createApi } from '../src/core/api'
import { REFUSED_LINE } from '../src/core/apps'
import { FOOT_AT_START, footAfter, type Foot } from '../src/core/hand'
import { listName, type Look } from '../src/core/looks'
import {
  DELETE_DRAFT_QUESTION,
  DRAFT_MARK,
  draftFields,
  DRAFTS_TAB,
  fieldsChanged,
  NEW_SUBJECT_LINE,
  NO_DRAFTS,
  plainSubject,
  refusedDraft,
  refusedSend,
  SENDING,
  sendQuestion,
  startsNewEmail,
  UNCONFIRMED_LINE,
  type DraftFields,
} from '../src/core/mail'
import type { DraftRow, Items, MailRow, OpenDraft, OpenEmail, Ref } from '../src/core/types'
import { itemsGone } from '../src/services'

const noop = () => {}
const free: RowWait = () => null
const feed: ListFeed = { batch: null, ready: true, loaded: null, onMore: noop, onSeen: noop, asking: null }
const draft = (id: string): Ref => ({ kind: 'draft', id })
const mailRef = (id: string): Ref => ({ kind: 'mail', id })
/** The end of the foot's Edit: its word, with "Cancel" laid unseen in its cell (said while a delete confirms). */
const EDIT = 'Edit</span><span class="col-start-1 row-start-1 flex items-center justify-center invisible">Cancel</span></span></button>'

const ROWS: DraftRow[] = [
  { ref: draft('draft-3'), pos: 1, to: 'mark.davies@example.com', subject: 'Re: Hiking', preview: '8:00 works.', when: '9:27 AM' },
  { ref: draft('draft-2'), pos: 2, to: 'priya@example.com', subject: 'Garden plan', preview: '', when: 'Yesterday' },
]

const OPEN: OpenDraft = {
  ref: draft('draft-3'),
  to: 'mark.davies@example.com',
  subject: 'Re: Hiking',
  body: '8:00 works.\n\n<b>Sam</b>',
  when: '9:27 AM',
  reply: { ref: mailRef('m1'), subject: 'Hiking trip Saturday' },
  confirms: false,
}

const TABS = [
  { id: 'all', label: 'All' },
  { id: 'unread', label: 'Unread' },
  { id: 'starred', label: 'Starred' },
  { id: 'drafts', label: 'Drafts' },
]

/**
 * Mail in the island, as ChatApp draws it: a list, or a draft open on it, with the
 * conversation it answers (`undefined` while that is read).
 */
function mail(rows: DraftRow[], open: Look['open'] = null, item?: OpenDraft, read: OpenEmail | null | 'reading' = null) {
  const conversation = read === 'reading' ? undefined : read
  const look: Look = { app: 'mail', list: { tab: DRAFTS_TAB }, open }
  return renderToStaticMarkup(
    <AppShell
      look={look}
      name={listName(look)}
      rows={rows}
      rowsIn
      tabs={TABS}
      chosen={DRAFTS_TAB}
      more={false}
      back="Drafts"
      open={item ? { app: 'mail', item } : undefined}
      conversation={conversation}
      arriving={false}
      failure={null}
      feed={feed}
      wait={free}
      changing={[]}
      onOpen={noop}
      onFollow={noop}
      onOpenChat={noop}
      onTick={async () => true}
      onChange={async () => ({ done: true })}
      onReminder={async () => ({ done: true })}
      onEvent={async () => ({ done: true })}
      onDraft={async () => ({ done: true })}
      leavingRef={{ current: null }}
      adding={false}
      onAddFile={noop}
      heard=""
      onBack={noop}
      onTab={noop}
      onSearch={noop}
      onSwitch={noop}
      onClose={noop}
    />,
  )
}

/** A draft open, as AppShell draws it; `waiting` when a question waits on it. */
const opened = (item: OpenDraft | undefined, waiting = false) =>
  renderToStaticMarkup(
    <DraftOpen
      back="Drafts"
      pos={1}
      open={item}
      failure={null}
      waiting={waiting}
      onBack={noop}
      onChange={async () => ({ done: true })}
      leavingRef={{ current: null }}
    />,
  )

afterEach(() => {
  vi.unstubAllGlobals()
})

describe("Mail's Drafts tab", () => {
  it('draws each draft: its position, whom it is to, its subject with its first words, when it was changed', () => {
    const html = renderToStaticMarkup(<DraftRows rows={ROWS} name="drafts" wait={free} onOpen={noop} />)
    expect(html).toContain('id="mail-row-1"')
    expect(html).toContain('<span class="sr-only">To </span>mark.davies@example.com')
    expect(html).toContain('Re: Hiking</span> · 8:00 works.')
    expect(html).toContain('9:27 AM')
    // A draft with no words after its subject shows its subject alone.
    expect(html).toContain('Garden plan</span></span>')
  })

  it('locks a row a question waits on, and says so under it', () => {
    const wait: RowWait = (ref) => (ref.id === 'draft-2' ? { onGoTo: null } : null)
    const html = renderToStaticMarkup(<DraftRows rows={ROWS} name="drafts" wait={wait} onOpen={noop} />)
    expect(html.match(/aria-disabled="true"/g)).toHaveLength(1)
    expect(html).toContain('Splash is asking about this one')
  })

  it('is drawn by AppShell when its rows are drafts, and says "No drafts." when it holds none', () => {
    expect(mail(ROWS)).toContain('<span class="sr-only">To </span>')
    expect(mail([])).toContain(NO_DRAFTS)
    expect(mail([])).not.toContain('No emails here.')
  })
})

describe('a draft open', () => {
  it('shows its subject, whom it is to, the subject of the email it answers, and its text as plain text', () => {
    const html = opened(OPEN)
    expect(html).toContain('id="draft-heading"')
    expect(html).toContain('>Re: Hiking</h3>')
    expect(html).toContain('To <span class="text-ink">mark.davies@example.com</span>')
    expect(html).toContain('A reply to “Hiking trip Saturday”')
    expect(html).toContain('&lt;b&gt;Sam&lt;/b&gt;')
    expect(html).toContain('Draft 1')
    expect(html).toContain(EDIT)
    expect(html).toContain('>Delete</button>')
  })

  it("offers Send first, as the foot's one filled button, named as sending this email", () => {
    const html = opened(OPEN)
    const send = html.indexOf('id="draft-send"')
    expect(send).toBeGreaterThan(-1)
    expect(send).toBeLessThan(html.indexOf('id="draft-edit"'))
    expect(html).toContain('Send<span class="sr-only"> this email</span>')
    // the question's own Send is laid out with it, so the foot keeps its height, but unseen
    const seen = html.replace(/<div role="group" aria-labelledby="send-question" class="[^"]*invisible">.*?<\/div>/, '')
    expect(seen.match(/bg-ink text-paper/g)).toHaveLength(1)
  })

  it('does not offer Send while a question waits on the draft, nor while it is being read', () => {
    expect(opened(OPEN, true)).not.toContain('id="draft-send"')
    expect(opened(OPEN, true)).toContain(EDIT)
    expect(opened(undefined)).not.toContain('id="draft-send"')
    const wait: RowWait = (ref) => (ref.id === 'draft-3' ? { onGoTo: null } : null)
    const look: Look = { app: 'mail', list: { tab: DRAFTS_TAB }, open: { ref: OPEN.ref, pos: 1 } }
    const shell = renderToStaticMarkup(
      <AppShell
        look={look}
        name={listName(look)}
        rows={ROWS}
        rowsIn
        tabs={TABS}
        chosen={DRAFTS_TAB}
        more={false}
        back="Drafts"
        open={{ app: 'mail', item: OPEN }}
        conversation={null}
        arriving={false}
        failure={null}
        feed={feed}
        wait={wait}
        changing={[]}
        onOpen={noop}
        onFollow={noop}
        onOpenChat={noop}
        onTick={async () => true}
        onChange={async () => ({ done: true })}
        onReminder={async () => ({ done: true })}
        onEvent={async () => ({ done: true })}
        onDraft={async () => ({ done: true })}
        leavingRef={{ current: null }}
        adding={false}
        onAddFile={noop}
        heard=""
        onBack={noop}
        onTab={noop}
        onSearch={noop}
        onSwitch={noop}
        onClose={noop}
      />,
    )
    expect(shell).toContain('id="draft-heading"')
    expect(shell).not.toContain('id="draft-send"')
    expect(mail(ROWS, look.open, OPEN)).toContain('id="draft-send"')
  })

  it('keeps the message visible and hides unsafe actions until a send is resolved', () => {
    const active = opened({ ...OPEN, sending: true })
    const uncertain = opened({ ...OPEN, unconfirmed: 'private-attempt' })
    for (const html of [active, uncertain]) {
      expect(html).toContain(OPEN.to)
      expect(html).not.toContain('id="draft-send"')
      expect(html).not.toContain('id="draft-edit"')
      expect(html).not.toContain('id="draft-delete"')
      expect(html).not.toContain('private-attempt')
    }
    expect(active).toContain('Check again')
    expect(active).not.toContain('I checked Sent')
    expect(uncertain).toContain('I checked Sent')
  })

  it('says a reply whose email the copy does not hold is a reply, and says nothing of one that is not', () => {
    expect(opened({ ...OPEN, reply: { ref: mailRef('m1'), subject: null } })).toContain('A reply to an email')
    expect(opened({ ...OPEN, reply: null, subject: 'Hiking' })).not.toContain('A reply')
  })

  it('says nothing of a draft that reads as a reply but answers no email: it is an email, as in Gmail', () => {
    const html = opened({ ...OPEN, reply: null, subject: 'RE:  Hiking' })
    expect(html).not.toContain('A reply')
    expect(html).not.toContain('new email')
  })

  it('shows only the way back while it is being read', () => {
    const html = opened(undefined)
    expect(html).toContain('Back to </span>')
    expect(html).not.toContain(EDIT)
  })

  it('is drawn by AppShell for a ref of kind draft, in place of an email', () => {
    const html = mail(ROWS, { ref: OPEN.ref, pos: 1 }, OPEN)
    expect(html).toContain('id="draft-heading"')
    expect(html).not.toContain('Search mail')
  })
})

describe('a reply draft in its conversation, as in Gmail', () => {
  const OTHER: OpenDraft = { ...OPEN, ref: draft('draft-5'), body: 'Or 9:00?', when: '10:02 AM' }
  const HIKE: OpenEmail = {
    ref: mailRef('m1'),
    subject: 'Hiking trip Saturday',
    messages: [
      { who: 'Mark Davies', when: 'Today, 9:02 AM', text: 'Still on for 8:00?', unread: false },
      { who: 'Mark Davies', when: 'Mon, 7:48 PM', text: 'Want to do the ridge loop?', unread: false },
    ],
    drafts: [OPEN, OTHER],
  }
  const at = (html: string, text: string) => {
    const found = html.indexOf(text)
    expect(found, text).toBeGreaterThan(-1)
    return found
  }

  it('shows each draft that answers it at its end, after its last message, oldest first, with its own foot', () => {
    const html = renderToStaticMarkup(
      <MailOpen
        back="Latest"
        pos={{ noun: 'Email', at: 2 }}
        open={HIKE}
        failure={null}
        arriving={null}
        wait={free}
        onBack={noop}
        onDraft={async () => ({ done: true })}
        leavingRef={{ current: null }}
      />,
    )
    expect(html).toContain('Email 2')
    const last = at(html, 'Want to do the ridge loop?')
    const first = at(html, 'id="draft-block-draft-3"')
    const second = at(html, 'id="draft-block-draft-5"')
    expect(last).toBeLessThan(first)
    expect(first).toBeLessThan(second)
    expect(html.match(new RegExp(`>${DRAFT_MARK}</span>`, 'g'))).toHaveLength(2)
    // each its own foot, by ids of its own
    for (const id of ['draft-3', 'draft-5']) {
      expect(html).toContain(`id="draft-send-${id}"`)
      expect(html).toContain(`id="draft-edit-${id}"`)
    }
    expect(html.match(/>Delete<\/button>/g)).toHaveLength(2)
    // the conversation is its own context: no "A reply to" line, no heading of the draft's own
    expect(html).not.toContain('A reply to')
    expect(html).not.toContain('id="draft-heading"')
    expect(html).toContain('8:00 works.')
  })

  it('locks the Send of a draft in it that a question waits on', () => {
    const wait: RowWait = (ref) => (ref.id === 'draft-5' ? { onGoTo: null } : null)
    const html = renderToStaticMarkup(
      <MailOpen
        back="Latest"
        pos={null}
        open={HIKE}
        failure={null}
        arriving={null}
        wait={wait}
        onBack={noop}
        onDraft={async () => ({ done: true })}
        leavingRef={{ current: null }}
      />,
    )
    expect(html).toContain('id="draft-send-draft-3"')
    expect(html).not.toContain('id="draft-send-draft-5"')
  })

  it('opened from the Drafts tab, opens its conversation at the draft; the way back goes to Drafts', () => {
    const html = mail(ROWS, { ref: OPEN.ref, pos: 1 }, OPEN, HIKE)
    expect(html).toContain('>Hiking trip Saturday</h3>')
    expect(html).toContain('Still on for 8:00?')
    expect(html).toContain('id="draft-block-draft-3"')
    expect(html).toContain('Draft 1')
    expect(html).toContain('Back to </span><span class="truncate">Drafts</span>')
    expect(html).not.toContain('id="draft-heading"')
  })

  it('opens alone while its conversation is read, and alone when it can not be read or no longer holds it', () => {
    const reading = mail(ROWS, { ref: OPEN.ref, pos: 1 }, OPEN, 'reading')
    expect(reading).toContain('Back to </span>')
    expect(reading).not.toContain(EDIT)
    expect(reading).not.toContain('Still on for 8:00?')
    for (const conversation of [null, { ...HIKE, drafts: [OTHER] }]) {
      const alone = mail(ROWS, { ref: OPEN.ref, pos: 1 }, OPEN, conversation)
      expect(alone).toContain('id="draft-heading"')
      expect(alone).toContain('A reply to “Hiking trip Saturday”')
      expect(alone).not.toContain('Still on for 8:00?')
    }
  })

  it('a draft that answers nothing opens alone, as a new email', () => {
    const html = mail(ROWS, { ref: OPEN.ref, pos: 1 }, { ...OPEN, reply: null }, null)
    expect(html).toContain('id="draft-heading"')
    expect(html).not.toContain(`>${DRAFT_MARK}</span>`)
  })

  it("marks a list's row of a conversation a draft answers, quietly", () => {
    const row: MailRow = {
      ref: mailRef('m1'),
      pos: 1,
      sender: 'Mark Davies',
      subject: 'Hiking trip Saturday',
      when: '9:27 AM',
      count: 2,
      unread: false,
      starred: false,
      draft: true,
    }
    const marked = renderToStaticMarkup(<MailRows rows={[row]} name="latest" wait={free} onOpen={noop} />)
    expect(marked).toContain(`<span class="shrink-0 text-meta font-normal text-ink-muted">${DRAFT_MARK}</span>`)
    const plain = renderToStaticMarkup(<MailRows rows={[{ ...row, draft: false }]} name="latest" wait={free} onOpen={noop} />)
    expect(plain).not.toContain(DRAFT_MARK)
  })
})

describe("a reply's new subject", () => {
  const line = (typed: string, open: OpenDraft = OPEN) =>
    renderToStaticMarkup(<NewSubjectLine open={open} typed={typed} id="draft-subject-line" />)

  it('says under the Subject field that a subject not its conversation’s sends it as a new email', () => {
    expect(NEW_SUBJECT_LINE).toBe('A new subject sends this as a new email.')
    expect(line('Dinner on Sunday')).toBe(`<p id="draft-subject-line" class="text-meta wrap-break-word text-ink-muted">${NEW_SUBJECT_LINE}</p>`)
    // the conversation's subject, however it starts or is spaced, keeps it a reply
    expect(line('RE: fwd:  hiking TRIP saturday ')).toBe('')
    expect(line('Fw: Hiking trip Saturday')).toBe('')
    // the subject as stored is not a change, whatever it says
    expect(line('Re: Hiking', { ...OPEN, subject: 'Re: Hiking' })).toBe('')
    expect(line('  Re: Hiking  ', { ...OPEN, subject: 'Re: Hiking' })).toBe('')
  })

  it('says nothing for a draft that answers no email, or whose conversation the copy does not hold', () => {
    expect(line('Dinner', { ...OPEN, reply: null })).toBe('')
    expect(line('Dinner', { ...OPEN, reply: { ref: mailRef('m1'), subject: null } })).toBe('')
  })

  it('compares subjects as the backend does', () => {
    expect(plainSubject('  Re: FWD: Fw:   Hiking   trip ')).toBe('hiking trip')
    expect(startsNewEmail(OPEN, 'Hiking trip saturday')).toBe(false)
    expect(startsNewEmail(OPEN, 'Hiking')).toBe(true)
  })
})

describe("a draft's foot", () => {
  const fields: DraftFields = draftFields(OPEN)
  const run = (events: Parameters<typeof footAfter<DraftFields>>[1][], from: Foot<DraftFields> = FOOT_AT_START) =>
    events.reduce(footAfter<DraftFields>, from)

  it('opens the form with the fields as stored, takes edits, and knows when they differ', () => {
    const open = run([{ type: 'correct', text: fields }, { type: 'edit', draft: { ...fields, subject: 'New' } }])
    expect(open).toEqual({ mode: 'correcting', draft: { ...fields, subject: 'New' }, line: null, saving: false })
    expect(fieldsChanged(open.mode === 'correcting' ? open.draft : fields, fields)).toBe(true)
    expect(fieldsChanged({ ...fields }, fields)).toBe(false)
    expect(run([{ type: 'cancel' }], open)).toEqual(FOOT_AT_START)
  })

  it('keeps unsaved fields after a refusal or concurrent edit and closes on unchanged values', () => {
    const saving = run([{ type: 'correct', text: fields }, { type: 'send' }])
    const refused = footAfter(saving, { type: 'answer', outcome: refusedDraft('edit', 'to') })
    expect(refused).toEqual({ mode: 'correcting', draft: fields, line: "That isn't an email address.", saving: false })
    expect(footAfter(saving, { type: 'answer', outcome: refusedDraft('edit', 'unchanged') })).toEqual(FOOT_AT_START)
    expect(footAfter(saving, { type: 'answer', outcome: refusedDraft('edit', 'changed') })).toEqual({
      mode: 'correcting',
      draft: fields,
      line: 'This draft changed elsewhere. Copy your edits, then cancel and review the latest draft.',
      saving: false,
    })
    expect(refusedDraft('delete', 'changed')).toMatchObject({ close: true })
  })

  it('confirms a delete, and keeps the confirm with the line of a refusal', () => {
    const confirm = run([{ type: 'erase' }])
    expect(confirm).toEqual({ mode: 'erasing', line: null, saving: false })
    const refused = footAfter(run([{ type: 'send' }], confirm), { type: 'answer', outcome: refusedDraft('delete', 'waiting') })
    expect(refused).toEqual({ mode: 'erasing', line: REFUSED_LINE.waiting, saving: false })
    expect(DELETE_DRAFT_QUESTION).toBe('Delete this draft?')
  })

  it('asks before a send, naming whom it goes to; not from the form or another confirm', () => {
    const asked = run([{ type: 'confirm' }])
    expect(asked).toEqual({ mode: 'confirming', line: null, saving: false })
    expect(run([{ type: 'cancel' }], asked)).toEqual(FOOT_AT_START)
    expect(run([{ type: 'correct', text: fields }, { type: 'confirm' }]).mode).toBe('correcting')
    expect(run([{ type: 'erase' }, { type: 'confirm' }]).mode).toBe('erasing')
    // while it is sent, "Not yet" and Escape do nothing
    const sending = run([{ type: 'send' }], asked)
    expect(sending).toEqual({ mode: 'confirming', line: null, saving: true })
    expect(run([{ type: 'cancel' }], sending)).toBe(sending)
    expect(footAfter(sending, { type: 'answer', outcome: { done: true } })).toEqual(FOOT_AT_START)
    expect(sendQuestion('mark.davies@example.com', false)).toBe('Send this email to mark.davies@example.com?')
    expect(sendQuestion('mark.davies@example.com', true)).toBe('Send this reply to mark.davies@example.com?')
    expect(SENDING).toBe('Sending…')
  })

  it('closes the question on a refused send, its line under the actions', () => {
    const sending = run([{ type: 'confirm' }, { type: 'send' }])
    expect(footAfter(sending, { type: 'answer', outcome: refusedSend('unconfirmed') })).toEqual({
      mode: 'actions',
      line: "Couldn't confirm it was sent. Check Gmail before sending again.",
    })
  })

  it('says why a send was refused, by its word; an outcome not known says to look in Gmail', () => {
    const said = (word: string | null) => {
      const outcome = refusedSend(word)
      expect(outcome).toMatchObject({ done: false, close: true })
      return outcome.done ? null : outcome.line
    }
    expect(said('changed')).toBe('This draft just changed. Look at it again.')
    expect(said('not_found')).toBe('This draft is no longer there.')
    expect(said('to')).toBe('This draft has no email address. Edit it first.')
    expect(said('body')).toBe('This draft has no text. Edit it first.')
    expect(said('sending')).toBe('This email is already being sent.')
    expect(said('not_connected')).toBe("Gmail isn't connected, so nothing was sent.")
    expect(said('sign_in')).toBe("Gmail's sign-in doesn't allow sending, so nothing was sent.")
    expect(said('reply')).toBe('The email this answers is no longer in Gmail, so nothing was sent.')
    expect(said('unreachable')).toBe("Couldn't reach Gmail. Nothing was sent.")
    expect(said('not_sent')).toBe("Gmail didn't send it. The draft is kept.")
    for (const word of ['waiting', 'busy', 'away'] as const) expect(said(word)).toBe(REFUSED_LINE[word])
    for (const word of ['unconfirmed', 'fields', null]) expect(said(word)).toBe(UNCONFIRMED_LINE)
  })

  it('says why an edit or a delete was refused, by its word, with the field it is about', () => {
    expect(refusedDraft('edit', 'to')).toEqual({ done: false, line: "That isn't an email address.", close: false, field: 'to' })
    expect(refusedDraft('edit', 'subject')).toEqual({ done: false, line: 'A draft needs a subject.', close: false, field: 'subject' })
    expect(refusedDraft('edit', 'body')).toEqual({ done: false, line: 'A draft needs some text.', close: false, field: 'body' })
    expect(refusedDraft('edit', 'unchanged')).toEqual({ done: false, line: null, close: true })
    expect(refusedDraft('delete', 'not_found')).toEqual({ done: false, line: 'This draft is no longer there.', close: true })
    for (const word of ['waiting', 'busy', 'away'] as const) {
      expect(refusedDraft('edit', word)).toEqual({ done: false, line: REFUSED_LINE[word], close: false, field: undefined })
    }
    expect(refusedDraft('edit', 'fields')).toEqual({ done: false, line: "Couldn't save that just now.", close: false, field: undefined })
    expect(refusedDraft('delete', null)).toEqual({ done: false, line: "Couldn't delete that just now.", close: false, field: undefined })
  })
})

describe("a draft's change, sent", () => {
  it('carries the fields of an edit, and no text', async () => {
    const sent: RequestInit[] = []
    vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
      sent.push(init)
      return Response.json({ changed: [draft('draft-3')], line: 'You edited the draft to mark.davies@example.com.' })
    })
    const api = createApi('http://backend')
    const fields = { to: 'a@example.com', subject: 'S', body: 'B' }
    expect(await api.act('mail', 'draft-3', 'edit', 't1', undefined, fields)).toEqual({
      kind: 'done',
      changed: [draft('draft-3')],
      line: 'You edited the draft to mark.davies@example.com.',
    })
    expect(JSON.parse(sent[0]!.body as string)).toEqual({ action: 'edit', thread_id: 't1', fields })
    await api.act('mail', 'draft-3', 'delete', null)
    expect(JSON.parse(sent[1]!.body as string)).toEqual({ action: 'delete' })
    await api.act('mail', 'draft-3', 'send', 't1', undefined, fields)
    expect(JSON.parse(sent[2]!.body as string)).toEqual({ action: 'send', thread_id: 't1', fields })
  })

  it('a refused send carries what Gmail said to the line under the actions, as plain text', async () => {
    const said = 'Invalid To header <a href="x">here</a>'
    vi.stubGlobal('fetch', async () => Response.json({ error: 'not_sent', detail: said }, { status: 409 }))
    const api = createApi('http://backend')
    const thrown = await api.act('mail', 'draft-3', 'send', 't1').catch((error: unknown) => error)
    expect(thrown).toBeInstanceOf(ApiError)
    expect([(thrown as ApiError).error, (thrown as ApiError).detail]).toEqual(['not_sent', said])

    const outcome = refusedSend('not_sent', said)
    const sending: Foot = { mode: 'confirming', line: null, saving: true }
    const foot = footAfter(sending, { type: 'answer', outcome })
    expect(foot).toEqual({ mode: 'actions', line: "Gmail didn't send it. The draft is kept.", detail: said })
    const html = renderToStaticMarkup(<ActionsLine line={foot.line ?? ''} detail={foot.mode === 'actions' ? foot.detail : undefined} />)
    // a second line, Gmail's words as text: no link is drawn from them
    expect(html).toContain('Gmail said: Invalid To header &lt;a href=&quot;x&quot;&gt;here&lt;/a&gt;')
    expect(html).not.toContain('<a ')
    expect(html.match(/<p/g)).toHaveLength(2)
  })

  it('a refusal with no words of Gmail keeps its line alone', async () => {
    vi.stubGlobal('fetch', async () => Response.json({ error: 'unconfirmed' }, { status: 409 }))
    const thrown = (await createApi('http://backend')
      .act('mail', 'draft-3', 'send', 't1')
      .catch((error: unknown) => error)) as ApiError
    expect(thrown.detail).toBeNull()
    expect(refusedSend('unconfirmed', thrown.detail)).toEqual({ done: false, line: UNCONFIRMED_LINE, close: true })
    const html = renderToStaticMarkup(<ActionsLine line={UNCONFIRMED_LINE} />)
    expect(html).not.toContain('Gmail said')
    expect(html.match(/<p/g)).toHaveLength(1)
  })

  it('a draft deleted leaves the lists the page keeps of Mail, and its open item is dropped', () => {
    const client = new QueryClient()
    const page = (rows: DraftRow[]): InfiniteData<Items> => ({ pages: [{ rows, next: null, what: 'drafts' }], pageParams: [null] })
    client.setQueryData(['items', 'mail', { tab: DRAFTS_TAB }], page(ROWS))
    client.setQueryData(['item', 'mail', 'draft-3'], OPEN)
    itemsGone(client, 'mail', [draft('draft-3')])
    const kept = client.getQueryData<InfiniteData<Items>>(['items', 'mail', { tab: DRAFTS_TAB }])
    expect(kept?.pages[0]?.rows.map((row) => row.ref.id)).toEqual(['draft-2'])
    expect(client.getQueryData(['item', 'mail', 'draft-3'])).toBeUndefined()
  })
})
