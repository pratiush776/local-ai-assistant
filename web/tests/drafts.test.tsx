import { QueryClient, type InfiniteData } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ListFeed } from '../src/components/AppList'
import { AppShell, type RowWait } from '../src/components/AppShell'
import { DraftOpen, DraftRows } from '../src/components/MailDrafts'
import { createApi } from '../src/core/api'
import { REFUSED_LINE } from '../src/core/apps'
import { FOOT_AT_START, footAfter, type Foot } from '../src/core/hand'
import { listName, type Look } from '../src/core/looks'
import {
  DELETE_DRAFT_QUESTION,
  draftFields,
  DRAFTS_TAB,
  fieldsChanged,
  NO_DRAFTS,
  refusedDraft,
  type DraftFields,
} from '../src/core/mail'
import type { DraftRow, Items, OpenDraft, Ref } from '../src/core/types'
import { itemsGone } from '../src/services'

const noop = () => {}
const free: RowWait = () => null
const feed: ListFeed = { batch: null, ready: true, loaded: null, onMore: noop, onSeen: noop, asking: null }
const draft = (id: string): Ref => ({ kind: 'draft', id })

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
  reply: { subject: 'Hiking trip Saturday' },
}

const TABS = [
  { id: 'all', label: 'All' },
  { id: 'unread', label: 'Unread' },
  { id: 'starred', label: 'Starred' },
  { id: 'drafts', label: 'Drafts' },
]

/** Mail in the island, as ChatApp draws it: a list, or a draft open on it. */
function mail(rows: DraftRow[], open: Look['open'] = null, item?: OpenDraft) {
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

/** A draft open, as AppShell draws it. */
const opened = (item: OpenDraft | undefined) =>
  renderToStaticMarkup(
    <DraftOpen
      back="Drafts"
      pos={1}
      open={item}
      failure={null}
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
  it('shows its subject, whom it is to, the subject of the email it answers, and its text as plain text; no Send', () => {
    const html = opened(OPEN)
    expect(html).toContain('id="draft-heading"')
    expect(html).toContain('>Re: Hiking</h3>')
    expect(html).toContain('To <span class="text-ink">mark.davies@example.com</span>')
    expect(html).toContain('A reply to “Hiking trip Saturday”')
    expect(html).toContain('&lt;b&gt;Sam&lt;/b&gt;')
    expect(html).toContain('Draft 1')
    expect(html).toContain('>Edit</button>')
    expect(html).toContain('>Delete</button>')
    expect(html).not.toContain('Send')
  })

  it('says a reply whose email the copy does not hold is a reply, and says nothing of one that is not', () => {
    expect(opened({ ...OPEN, reply: { subject: null } })).toContain('A reply to an email')
    expect(opened({ ...OPEN, reply: null })).not.toContain('A reply')
  })

  it('shows only the way back while it is being read', () => {
    const html = opened(undefined)
    expect(html).toContain('Back to </span>')
    expect(html).not.toContain('>Edit</button>')
  })

  it('is drawn by AppShell for a ref of kind draft, in place of an email', () => {
    const html = mail(ROWS, { ref: OPEN.ref, pos: 1 }, OPEN)
    expect(html).toContain('id="draft-heading"')
    expect(html).not.toContain('Search mail')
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

  it('keeps the form with the line of a refusal about a field; closes on its own fields, and on a draft changed meanwhile', () => {
    const saving = run([{ type: 'correct', text: fields }, { type: 'send' }])
    const refused = footAfter(saving, { type: 'answer', outcome: refusedDraft('edit', 'to') })
    expect(refused).toEqual({ mode: 'correcting', draft: fields, line: "That isn't an email address.", saving: false })
    expect(footAfter(saving, { type: 'answer', outcome: refusedDraft('edit', 'unchanged') })).toEqual(FOOT_AT_START)
    expect(footAfter(saving, { type: 'answer', outcome: refusedDraft('edit', 'changed') })).toEqual({
      mode: 'actions',
      line: 'This draft just changed. Look at it again.',
    })
  })

  it('confirms a delete, and keeps the confirm with the line of a refusal', () => {
    const confirm = run([{ type: 'erase' }])
    expect(confirm).toEqual({ mode: 'erasing', line: null, saving: false })
    const refused = footAfter(run([{ type: 'send' }], confirm), { type: 'answer', outcome: refusedDraft('delete', 'waiting') })
    expect(refused).toEqual({ mode: 'erasing', line: REFUSED_LINE.waiting, saving: false })
    expect(DELETE_DRAFT_QUESTION).toBe('Delete this draft?')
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
