import { QueryClient, type InfiniteData } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ListFeed } from '../src/components/AppList'
import { AppShell, type RowWait } from '../src/components/AppShell'
import { KnowledgeLead, KnowledgeOpen, KnowledgeRows, Sections } from '../src/components/KnowledgeApp'
import { ApiError, createApi, type Api } from '../src/core/api'
import { failureLine, REFUSED_LINE } from '../src/core/apps'
import {
  ADD_FILE,
  afterErase,
  backName,
  debounce,
  DELETED_CHAT,
  emptyLine,
  FILE_KINDS,
  followed,
  ITEM_HEADING_ID,
  KNOWLEDGE_BACK_ID,
  knowledgeLinkId,
  knowledgeRowId,
  listAfterAdding,
  NOTHING_KEPT,
  NOTHING_MATCHES,
  progressShare,
  READING_POLL_MS,
  readingEnded,
  readingEndedLine,
  refusedChange,
  refusedFile,
  SEARCH_WORDS,
  shortDate,
  stepBack,
  stillReading,
  tabAfterSearch,
} from '../src/core/knowledge'
import { FOOT_AT_START, footAfter, type Foot } from '../src/core/hand'
import { listName, type ListName, type Look } from '../src/core/looks'
import type { AppInfo, Items, KnowledgeBlock, KnowledgeRow, OpenKnowledge, Ref } from '../src/core/types'
import { invalidateRefs, itemQuery, itemsQuery, knowledgeChanged, LIST_REFRESH_MS } from '../src/services'

const noop = () => {}
const free: RowWait = () => null
const feed: ListFeed = { batch: null, ready: true, loaded: null, onMore: noop, onSeen: noop, asking: null }

const memory = (id: string): Ref => ({ kind: 'memory', id })
const person = (id: string): Ref => ({ kind: 'person', id })

/** One row of each kind, and a file whose size is not known yet. */
const knowledgeRows: KnowledgeRow[] = [
  {
    ref: { kind: 'file', id: 'file-guide' },
    pos: 1,
    kind: 'file',
    title: 'Tenancy deposit guide.pdf',
    line: 'Indexing it, stage 3 of 4',
    date: '2026-12-11T09:55:00Z',
    progress: { done: 6, of: 12 },
  },
  {
    ref: { kind: 'file', id: 'file-quote' },
    pos: 2,
    kind: 'file',
    title: 'Bayline Movers quote.pdf',
    line: 'Waiting to be read, stage 1 of 4',
    date: '2026-12-11T09:58:00Z',
    progress: { done: 0, of: 0 },
  },
  {
    ref: person('person-1'),
    pos: 3,
    kind: 'person',
    title: 'Mark Ostrow',
    line: 'My landlord',
    date: '2026-12-10T09:00:00Z',
    progress: null,
  },
  {
    ref: memory('memory-1'),
    pos: 4,
    kind: 'memory',
    title: 'Your dentist is Dr. Okoye at Harbor Dental.',
    line: 'From the chat Dentist appointment',
    date: '2026-12-09T09:00:00Z',
    progress: null,
  },
]

/** The markup of each list row, in order. */
const rowsOf = (html: string) => html.match(/<li[^>]*>[\s\S]*?<\/li>/g) ?? []
/** The text of `html` with its tags taken out, its pieces joined by `|`. */
const words = (html: string) => html.replace(/<[^>]+>/g, '|').split('|').filter(Boolean)

/** Knowledge's tabs, as `/v0/apps` lists them. */
const TABS = [
  { id: 'all', label: 'All' },
  { id: 'memories', label: 'Memories' },
  { id: 'people', label: 'People' },
  { id: 'files', label: 'Files' },
]

/** The tabs of `html`, each by its words and whether it is the chosen one. */
const tabsOf = (html: string) =>
  [...html.matchAll(/<button type="button" aria-pressed="(true|false)"[^>]*>([^<]*)<\/button>/g)].map(
    ([, pressed, label]) => [label, pressed === 'true'],
  )

/** Knowledge's list in the island, as ChatApp draws it. */
function front(rows: KnowledgeRow[], list: ListName = { tab: 'all' }) {
  const look: Look = { app: 'knowledge', list, open: null }
  return renderToStaticMarkup(
    <AppShell
      look={look}
      name={listName(look)}
      rows={rows}
      rowsIn
      tabs={TABS}
      chosen={'tab' in list ? list.tab : null}
      more={false}
      back="Knowledge"
      open={undefined}
      conversation={null}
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

/** A Knowledge item opened, as AppShell draws it. */
function opened(item: OpenKnowledge | undefined, back = 'Knowledge') {
  return renderToStaticMarkup(
    <KnowledgeOpen
      back={back}
      open={item}
      failure={null}
      arriving={false}
      onBack={noop}
      onFollow={noop}
      onOpenChat={noop}
      onChange={async () => ({ done: true })}
    />,
  )
}

const dentist: OpenKnowledge = {
  ref: memory('memory-1'),
  kind: 'memory',
  title: 'Your dentist is Dr. Okoye at Harbor Dental.',
  subtitle: 'Saved Wednesday, December 9',
  sections: [
    {
      heading: 'Where it came from',
      blocks: [{ type: 'chat', thread_id: 't1', title: 'Dentist appointment', date: '2026-11-14T10:00:00Z', exists: true }],
    },
    { heading: 'Linked', blocks: [{ type: 'links', items: [{ ref: person('person-4'), title: 'Dr. Amara Okoye', line: 'My dentist' }] }] },
  ],
  actions: ['correct', 'erase'],
}

const mark: OpenKnowledge = {
  ref: person('person-1'),
  kind: 'person',
  title: 'Mark Ostrow',
  subtitle: 'My landlord',
  sections: [
    {
      heading: 'How to reach them',
      blocks: [
        {
          type: 'lines',
          rows: [
            { label: 'Email', value: 'mark@ostrowproperties.example', state: 'Confirmed' },
            { label: 'Phone', value: '+1 415 555 0142', state: null },
          ],
        },
      ],
    },
    { heading: 'Notes', blocks: [{ type: 'text', text: 'Prefers email to phone calls.\nNever before 9.' }] },
  ],
  actions: [],
}

describe("Knowledge's list", () => {
  it('has the search box above the tabs, All chosen, its rows one shape for every kind', () => {
    const html = front(knowledgeRows)
    expect(html).toContain('role="search"')
    expect(html).toContain(`aria-label="${SEARCH_WORDS}" placeholder="${SEARCH_WORDS}"`)
    expect(html.indexOf('role="search"')).toBeLessThan(html.indexOf('aria-label="Lists"'))
    expect(html.indexOf('aria-label="Lists"')).toBeLessThan(html.indexOf('<li'))
    expect(tabsOf(html)).toEqual([
      ['All', true],
      ['Memories', false],
      ['People', false],
      ['Files', false],
    ])
    // No heading over the rows: the tab chosen names the list.
    expect(html).not.toContain('<h3')
    const rows = rowsOf(html)
    expect(rows).toHaveLength(4)
    for (const [index, row] of rows.entries()) {
      expect(row).toContain(`data-row="${index + 1}"`)
      expect(row).toMatch(new RegExp(`<button type="button" id="${knowledgeRowId(index + 1)}"`))
      expect(row).toContain('grid-cols-[1.125rem_minmax(0,1fr)_auto]')
    }
    // Its kind said to a screen reader, its title, its line, its date at the right.
    expect(words(rows[2]!)).toEqual(['Person: ', 'Mark Ostrow', 'My landlord', expect.any(String)])
    expect(words(rows[3]!).slice(0, 3)).toEqual(['Memory: ', 'Your dentist is Dr. Okoye at Harbor Dental.', 'From the chat Dentist appointment'])
  })

  it("wraps a memory's words to two lines, then cuts them; a name or a file's name keeps to one", () => {
    const rows = rowsOf(front(knowledgeRows))
    expect(rows[3]!).toMatch(/class="font-medium text-ink line-clamp-2 wrap-break-word">Your dentist/)
    expect(rows[2]!).toMatch(/class="font-medium text-ink truncate">Mark Ostrow/)
    expect(rows[0]!).toMatch(/class="font-medium text-ink truncate">Tenancy deposit guide\.pdf/)
  })

  it('draws a thin line under a file being read, filled by its passages read; none while their number is not known', () => {
    const rows = rowsOf(front(knowledgeRows))
    expect(rows[0]!).toContain('style="scale:0.5 1"')
    expect(rows[0]!).toMatch(/<span aria-hidden="true" class="mt-1\.5 block h-1 /)
    // No dot, no percentage.
    expect(words(rows[0]!).join(' ')).not.toMatch(/%|·/)
    expect(rows[1]!).not.toContain('scale:')
    expect(rows[2]!).not.toContain('scale:')
    expect(progressShare({ done: 6, of: 12 })).toBe(0.5)
    expect(progressShare({ done: 0, of: 0 })).toBeNull()
    expect(progressShare({ done: 14, of: 12 })).toBe(1)
  })

  it('chooses the tab it is on', () => {
    for (const { id, label } of TABS) {
      expect(tabsOf(front(knowledgeRows, { tab: id })).filter(([, pressed]) => pressed)).toEqual([[label, true]])
    }
  })

  it('says why it is empty: nothing kept yet, none of a tab\'s kind yet, or a search that matches nothing', () => {
    expect(front([])).toContain(NOTHING_KEPT.replace("'", '&#x27;'))
    expect(front([], { tab: 'memories' })).toContain('No memories yet.')
    expect(front([], { tab: 'people' })).toContain('No people yet.')
    expect(front([], { tab: 'files' })).toContain('No files yet.')
    expect(emptyLine(false, null)).toBe(NOTHING_KEPT)
    expect(emptyLine(false, 'all')).toBe(NOTHING_KEPT)
    expect(emptyLine(true, 'memories')).toBe(NOTHING_MATCHES)
  })

  it('has no tab chosen while a search shows, whatever tab it was made from', () => {
    const searched = front([], { q: 'zzzz', from: 'people' })
    expect(searched).toContain(NOTHING_MATCHES)
    expect(tabsOf(searched).map(([label]) => label)).toEqual(['All', 'Memories', 'People', 'Files'])
    expect(tabsOf(searched).some(([, pressed]) => pressed)).toBe(false)
  })

  it('goes back, as the search is emptied, to the tab it was made from, else All; off a search it stays', () => {
    expect(tabAfterSearch({ q: 'mark', from: 'people' }, TABS)).toBe('people')
    expect(tabAfterSearch({ q: 'mark', from: 'files' }, TABS)).toBe('files')
    expect(tabAfterSearch({ q: 'mark' }, TABS)).toBe('all')
    expect(tabAfterSearch({ q: 'mark', from: null }, TABS)).toBe('all')
    expect(tabAfterSearch({ q: 'mark', from: 'recent' }, TABS)).toBe('all')
    expect(tabAfterSearch({ q: 'mark' }, [])).toBeNull()
    expect(tabAfterSearch({ tab: 'memories' }, TABS)).toBeNull()
  })

  it("locks a row a waiting question is about, as Mail's are", () => {
    const html = renderToStaticMarkup(
      <KnowledgeRows
        rows={knowledgeRows}
        name="all"
        wait={(ref) => (ref.id === 'person-1' ? { onGoTo: noop } : null)}
        onOpen={noop}
      />,
    )
    const rows = rowsOf(html)
    expect(rows[2]!).toContain('aria-disabled="true"')
    expect(rows[3]!).not.toContain('aria-disabled')
  })

  it('dates a row Today, Yesterday, or by its day and month, with the year when it is not this one', () => {
    const now = new Date('2026-12-11T15:00:00Z')
    expect(shortDate('2026-12-11T01:00:00Z', now, 'en-US', 'UTC')).toBe('Today')
    expect(shortDate('2026-12-10T23:00:00Z', now, 'en-US', 'UTC')).toBe('Yesterday')
    expect(shortDate('2026-12-09T12:00:00Z', now, 'en-US', 'UTC')).toBe('Dec 9')
    expect(shortDate('2025-12-09T12:00:00Z', now, 'en-US', 'UTC')).toBe('Dec 9, 2025')
    // By the device's own day: in Tokyo, now is just past midnight, and half an hour before midnight was yesterday.
    expect(shortDate('2026-12-11T14:30:00Z', now, 'en-US', 'UTC')).toBe('Today')
    expect(shortDate('2026-12-11T14:30:00Z', now, 'en-US', 'Asia/Tokyo')).toBe('Yesterday')
  })
})

describe('the search box', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('searches once typing pauses, with the last words only; at once when asked', () => {
    vi.useFakeTimers()
    const searched = vi.fn()
    const pause = debounce(searched, 300)
    pause.call('M')
    pause.call('Ma')
    vi.advanceTimersByTime(299)
    pause.call('Mark')
    vi.advanceTimersByTime(299)
    expect(searched).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(searched).toHaveBeenCalledExactlyOnceWith('Mark')
    pause.call('Mark O')
    pause.now()
    expect(searched).toHaveBeenLastCalledWith('Mark O')
    vi.advanceTimersByTime(1000)
    expect(searched).toHaveBeenCalledTimes(2)
    pause.call('gone')
    pause.cancel()
    vi.advanceTimersByTime(1000)
    pause.now()
    expect(searched).toHaveBeenCalledTimes(2)
  })
})

describe('an item opened', () => {
  it('draws each block: text as plain text, lines as label, value and state, links as buttons, a chat with a way to it', () => {
    const html = renderToStaticMarkup(
      <Sections sections={[...dentist.sections, ...mark.sections]} onFollow={noop} onOpenChat={noop} />,
    )
    expect(words(html)).toEqual([
      'Where it came from',
      'Dentist appointment',
      'A chat on November 14',
      'Open chat',
      'Linked',
      'Dr. Amara Okoye',
      'My dentist',
      'How to reach them',
      'Email',
      'mark@ostrowproperties.example',
      'Confirmed',
      'Phone',
      '+1 415 555 0142',
      'Notes',
      'Prefers email to phone calls.\nNever before 9.',
    ])
    expect(html).toContain(`<button type="button" id="${knowledgeLinkId(person('person-4'))}"`)
    expect(html).toMatch(/<dl><div[^>]*><dt[^>]*>Email<\/dt><dd[^>]*>mark@ostrowproperties\.example<\/dd><dd[^>]*>Confirmed<\/dd>/)
    expect(html).toMatch(/<p class="[^"]*whitespace-pre-wrap[^"]*">Prefers email/)
  })

  it('shows its words as text, never markup', () => {
    const html = renderToStaticMarkup(
      <Sections sections={[{ heading: 'Notes', blocks: [{ type: 'text', text: '<b>bold</b>' }] }]} onFollow={noop} onOpenChat={noop} />,
    )
    expect(html).toContain('&lt;b&gt;bold&lt;/b&gt;')
  })

  it("says a chat was deleted, with no way to it", () => {
    const blocks: KnowledgeBlock[] = [{ type: 'chat', thread_id: 'gone', title: null, date: null, exists: false }]
    const html = renderToStaticMarkup(<Sections sections={[{ heading: 'Where it came from', blocks }]} onFollow={noop} onOpenChat={noop} />)
    expect(words(html)).toEqual(['Where it came from', DELETED_CHAT])
    expect(html).not.toContain('<button')
  })

  it('leaves out a block of a type it does not know, and a section left with none', () => {
    const unknown = { type: 'map', places: [] } as unknown as KnowledgeBlock
    const html = renderToStaticMarkup(
      <Sections
        sections={[
          { heading: 'Where it is', blocks: [unknown] },
          { heading: 'Notes', blocks: [unknown, { type: 'text', text: 'Kept' }] },
        ]}
        onFollow={noop}
        onOpenChat={noop}
      />,
    )
    expect(words(html)).toEqual(['Notes', 'Kept'])
  })

  it('has the way back named after where the person came from, its kind at the right, its heading to take the focus', () => {
    const html = opened(mark, 'Your dentist is Dr. Okoye at Harbor Dental.')
    expect(html).toContain(`id="${KNOWLEDGE_BACK_ID}"`)
    expect(words(html).slice(0, 5)).toEqual([
      'Back to ',
      'Your dentist is Dr. Okoye at Harbor Dental.',
      'Person',
      'Mark Ostrow',
      'My landlord',
    ])
    expect(html).toContain(`<h3 id="${ITEM_HEADING_ID}" tabindex="-1"`)
    // A person takes no action: no foot.
    expect(html).not.toContain('>Correct<')
    expect(html).not.toContain('>Erase<')
  })

  it("has a memory's foot: Correct and Erase, each a button", () => {
    const html = opened(dentist)
    expect(words(html).slice(0, 3)).toEqual(['Back to ', 'Knowledge', 'Memory'])
    expect(html).toMatch(/<button type="button" class="[^"]*">.*Correct<\/button>/)
    expect(html).toMatch(/<button type="button" class="[^"]*">.*Erase<\/button>/)
    // The confirm is said politely when it comes; until then the line is empty.
    expect(html).toContain('<p aria-live="polite" class="sr-only"></p>')
  })

  it('shows only the way back while it is being read', () => {
    const html = opened(undefined)
    expect(words(html)).toEqual(['Back to ', 'Knowledge'])
  })
})

describe('the way back through links', () => {
  const list = { tab: 'people' }
  const atList: Look = { app: 'knowledge', list, open: null }
  const atMark: Look = { app: 'knowledge', list, open: { ref: person('person-1'), pos: 3, trail: [] } }

  it('keeps each item a link was followed from, named after it, and steps back one at a time to the list', () => {
    const atMemory = followed(atMark, memory('memory-6'), 'Mark Ostrow')
    expect(atMemory.open).toEqual({
      ref: memory('memory-6'),
      pos: null,
      trail: [{ ref: person('person-1'), pos: 3, title: 'Mark Ostrow' }],
    })
    expect(backName(atMark)).toBeNull()
    expect(backName(atMemory)).toBe('Mark Ostrow')
    const atFile = followed(atMemory, { kind: 'file', id: 'file-lease' }, 'Mark agreed…')
    expect(backName(atFile)).toBe('Mark agreed…')
    expect(stepBack(atFile)).toEqual(atMemory)
    expect(stepBack(stepBack(atFile))).toEqual({ ...atMark, open: { ref: person('person-1'), pos: 3, trail: [] } })
    expect(stepBack(atMark)).toEqual(atList)
  })

  it('goes back past a memory erased, and leaves it out of the way back', () => {
    // Mark → the memory → Maya → the memory again, erased there.
    let look = followed(atMark, memory('memory-6'), 'Mark Ostrow')
    look = followed(look, person('person-3'), 'Mark agreed…')
    look = followed(look, memory('memory-6'), 'Maya Ellison')
    const back = afterErase(look)
    expect(back.open?.ref).toEqual(person('person-3'))
    expect(back.open?.trail).toEqual([{ ref: person('person-1'), pos: 3, title: 'Mark Ostrow' }])
    // Erased where it was opened from the list: back to the list.
    const fromList: Look = { app: 'knowledge', list, open: { ref: memory('memory-1'), pos: 4, trail: [] } }
    expect(afterErase(fromList)).toEqual(atList)
    // Erased right after it was followed: back on the item it was followed from.
    expect(afterErase(followed(atMark, memory('memory-6'), 'Mark Ostrow')).open).toEqual(atMark.open)
  })
})

describe("a memory's foot", () => {
  const run = (events: Parameters<typeof footAfter<string>>[1][], from: Foot = FOOT_AT_START) =>
    events.reduce(footAfter<string>, from)

  it('opens the field with the words, takes edits, and closes on Cancel; a correction made closes it', () => {
    const open = run([{ type: 'correct', text: 'Old words' }, { type: 'edit', draft: 'New words' }])
    expect(open).toEqual({ mode: 'correcting', draft: 'New words', line: null, saving: false })
    expect(run([{ type: 'cancel' }], open)).toEqual(FOOT_AT_START)
    const saving = run([{ type: 'send' }], open)
    expect(saving).toEqual({ ...open, saving: true })
    // While it is sent, it takes no edit, no cancel, no second send.
    expect(run([{ type: 'edit', draft: 'x' }, { type: 'cancel' }, { type: 'send' }], saving)).toBe(saving)
    expect(run([{ type: 'answer', outcome: { done: true } }], saving)).toEqual(FOOT_AT_START)
  })

  it('keeps the field open with the line of a refusal, and the words as written', () => {
    const saving = run([{ type: 'correct', text: 'Old' }, { type: 'edit', draft: '' }, { type: 'send' }])
    const refused = footAfter(saving, { type: 'answer', outcome: refusedChange('correct', 'text', '') })
    expect(refused).toEqual({ mode: 'correcting', draft: '', line: 'Write what Splash should remember.', saving: false })
    // Sent again, the line goes.
    expect(footAfter(refused, { type: 'send' }).line).toBeNull()
  })

  it('closes the field saying nothing on the same words, and says a memory changed meanwhile under the actions', () => {
    const saving = run([{ type: 'correct', text: 'Old' }, { type: 'send' }])
    expect(footAfter(saving, { type: 'answer', outcome: refusedChange('correct', 'unchanged', 'Old') })).toEqual(FOOT_AT_START)
    expect(footAfter(saving, { type: 'answer', outcome: refusedChange('correct', 'changed', 'New') })).toEqual({
      mode: 'actions',
      line: 'This memory just changed. Look at it again.',
    })
  })

  it('puts the confirm in its place on Erase; Keep it, or Escape, goes back; an erase refused says why there', () => {
    const confirm = run([{ type: 'erase' }])
    expect(confirm).toEqual({ mode: 'erasing', line: null, saving: false })
    expect(run([{ type: 'cancel' }], confirm)).toEqual(FOOT_AT_START)
    const sending = run([{ type: 'send' }], confirm)
    expect(sending.mode === 'erasing' && sending.saving).toBe(true)
    expect(run([{ type: 'cancel' }], sending)).toBe(sending)
    const refused = footAfter(sending, { type: 'answer', outcome: refusedChange('erase', 'busy', '') })
    expect(refused).toEqual({ mode: 'erasing', line: REFUSED_LINE.busy, saving: false })
    expect(footAfter(sending, { type: 'answer', outcome: { done: true } })).toEqual(FOOT_AT_START)
  })

  it('opens neither the field nor the confirm while the other is open', () => {
    const confirm = run([{ type: 'erase' }])
    expect(footAfter(confirm, { type: 'correct', text: 'x' })).toBe(confirm)
    const field = run([{ type: 'correct', text: 'x' }])
    expect(footAfter(field, { type: 'erase' })).toBe(field)
  })

  it('has a line for each refusal of a correction', () => {
    const line = (word: string | null, sent = 'words') => {
      const outcome = refusedChange('correct', word, sent)
      return outcome.done ? 'done' : [outcome.line, outcome.close]
    }
    expect(line('text', '  ')).toEqual(['Write what Splash should remember.', false])
    expect(line('text', 'x'.repeat(2001))).toEqual(['That is too long.', false])
    expect(line('text', ` ${'x'.repeat(2000)} `)).toEqual(['Write what Splash should remember.', false])
    expect(line('unchanged')).toEqual([null, true])
    expect(line('exists')).toEqual(['Splash already remembers that.', false])
    expect(line('changed')).toEqual(['This memory just changed. Look at it again.', true])
    expect(line('unreachable')).toEqual(["Couldn't save that just now.", false])
    expect(line(null)).toEqual(["Couldn't save that just now.", false])
    for (const word of ['away', 'busy', 'waiting'] as const) expect(line(word)).toEqual([REFUSED_LINE[word], false])
    expect(refusedChange('erase', 'unreachable', '')).toEqual({ done: false, line: "Couldn't erase that just now.", close: false })
  })
})

describe("Knowledge's lines", () => {
  it('say an item could not be opened in words of no one app', () => {
    expect(failureLine('open', 'knowledge')).toBe("Couldn't open that.")
    expect(failureLine('open', 'mail')).toBe("Couldn't open that email.")
    expect(failureLine('list', 'knowledge')).toBe('Could not reach Knowledge.')
  })
})

describe('a memory changed by hand', () => {
  const api = {} as Api
  const APPS = [
    { app: 'mail', kind: 'mail', kinds: ['mail'] },
    { app: 'knowledge', kind: 'memory', kinds: ['memory', 'person', 'file'] },
  ] as AppInfo[]
  const row = (ref: Ref, pos: number) => ({ ref, pos }) as KnowledgeRow

  function kept() {
    const queryClient = new QueryClient()
    const keys = {
      all: itemsQuery(api, 'knowledge', { tab: 'all' }).queryKey,
      memories: itemsQuery(api, 'knowledge', { tab: 'memories' }).queryKey,
      search: itemsQuery(api, 'knowledge', { q: 'deposit' }).queryKey,
      mail: itemsQuery(api, 'mail', { tab: 'all' }).queryKey,
      erased: itemQuery(api, 'knowledge', 'memory-6').queryKey,
      mark: itemQuery(api, 'knowledge', 'person-1').queryKey,
    }
    const page: InfiniteData<Items> = {
      pages: [{ rows: [row(person('person-1'), 1), row(memory('memory-6'), 2), row(memory('memory-7'), 3)], next: null, what: 'all' }],
      pageParams: [null],
    }
    for (const key of [keys.all, keys.memories, keys.search, keys.mail]) queryClient.setQueryData(key, page)
    queryClient.setQueryData(keys.erased, dentist)
    queryClient.setQueryData(keys.mark, mark)
    const stale = (key: readonly unknown[]) => queryClient.getQueryState(key)?.isInvalidated
    return { queryClient, keys, stale }
  }

  it("reads Knowledge's lists and every item it keeps again, since items link one another; Mail is left alone", async () => {
    const { queryClient, keys, stale } = kept()
    await knowledgeChanged(queryClient, APPS, [memory('memory-6')], false)
    expect([stale(keys.all), stale(keys.memories), stale(keys.search), stale(keys.erased), stale(keys.mark)]).toEqual([
      true,
      true,
      true,
      true,
      true,
    ])
    expect(stale(keys.mail)).toBe(false)
  })

  it("reads Knowledge's lists again when a person or a file changes, by the kinds Knowledge holds; Mail is left alone", async () => {
    for (const ref of [person('person-2'), { kind: 'file', id: 'file-guide' }]) {
      const { queryClient, keys, stale } = kept()
      await invalidateRefs(queryClient, APPS, [ref])
      expect([stale(keys.all), stale(keys.memories), stale(keys.search)], ref.kind).toEqual([true, true, true])
      expect(stale(keys.mail), ref.kind).toBe(false)
    }
  })

  it('takes a memory erased out of every Knowledge list at once, and forgets it', async () => {
    const { queryClient, keys, stale } = kept()
    await knowledgeChanged(queryClient, APPS, [memory('memory-6')], true)
    const ids = (key: readonly unknown[]) =>
      queryClient.getQueryData<InfiniteData<Items>>(key)?.pages.flatMap((page) => page.rows.map((each) => each.ref.id))
    expect(ids(keys.all)).toEqual(['person-1', 'memory-7'])
    expect(ids(keys.memories)).toEqual(['person-1', 'memory-7'])
    expect(ids(keys.search)).toEqual(['person-1', 'memory-7'])
    expect(ids(keys.mail)).toEqual(['person-1', 'memory-6', 'memory-7'])
    expect(queryClient.getQueryState(keys.erased)).toBeUndefined()
    expect(stale(keys.mark)).toBe(true)
  })
})

describe('a file added', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  const lead = (adding: boolean) =>
    renderToStaticMarkup(<KnowledgeLead q={null} adding={adding} onSearch={noop} onClear={noop} onAdd={noop} />)
  const buttonOf = (html: string) => html.match(/<button type="button"[^>]*>[\s\S]*?<\/button>/)?.[0] ?? ''

  it("has \"Add a file\" on the search box's row: a real button, its words hidden where the island is narrow but still its name", () => {
    const html = front(knowledgeRows)
    expect(html.indexOf('role="search"')).toBeLessThan(html.indexOf(ADD_FILE))
    expect(html.indexOf(ADD_FILE)).toBeLessThan(html.indexOf('aria-label="Lists"'))
    const button = buttonOf(lead(false))
    expect(button).toContain(`<span class="@max-[32rem]:sr-only">${ADD_FILE}</span>`)
    expect(button).toContain('rounded-full')
    expect(button).toContain('min-h-11')
    expect(button).not.toContain('aria-disabled="')
    expect(button).not.toContain('animate-ebb')
  })

  it('opens a picker of one file of the kinds Splash reads, which no tab reaches', () => {
    const input = lead(false).match(/<input type="file"[^>]*>/)?.[0] ?? ''
    expect(input).toContain(`accept="${FILE_KINDS.join(',')}"`)
    expect(input).not.toContain('multiple')
    expect(input).toContain('tabindex="-1"')
    expect(FILE_KINDS).toEqual(['.pdf', '.md', '.txt'])
  })

  it('is busy while the file is sent: it takes no press, and ebbs unless motion is reduced', () => {
    const button = buttonOf(lead(true))
    expect(button).toContain('aria-disabled="true"')
    expect(button).toContain('aria-busy="true"')
    expect(button).toContain('animate-ebb motion-reduce:animate-none')
  })

  it('has a line for each refusal, and one for anything else', () => {
    expect(refusedFile('type')).toBe("Splash can't read that kind of file.")
    expect(refusedFile('too_big')).toBe('That file is too big.')
    expect(refusedFile('empty')).toBe('That file is empty.')
    expect(refusedFile('exists')).toBe('That file is already here.')
    expect(refusedFile('busy')).toBe(REFUSED_LINE.busy)
    expect(refusedFile('away')).toBe(REFUSED_LINE.away)
    for (const word of ['file', 'name', 'stand_in_failed', null]) expect(refusedFile(word)).toBe("Couldn't add that file.")
  })

  it('is sent as a form of the one file, with the chat in view; a refusal throws with its word', async () => {
    const sent: { url: string; init?: RequestInit }[] = []
    let answer = () => Response.json({ changed: [{ kind: 'file', id: 'file-9' }], line: 'You added a file.' }, { status: 201 })
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
      sent.push({ url, init })
      return answer()
    })
    const api = createApi('http://backend')
    const file = new File(['# Notes'], 'Boiler notes.md', { type: 'text/markdown' })
    expect(await api.addFile(file, 't1')).toEqual({ changed: [{ kind: 'file', id: 'file-9' }], line: 'You added a file.' })
    expect(sent[0]!.url).toBe('http://backend/v0/apps/knowledge/files')
    expect(sent[0]!.init?.method).toBe('POST')
    const form = sent[0]!.init!.body as FormData
    expect(form.get('file')).toBeInstanceOf(File)
    expect((form.get('file') as File).name).toBe('Boiler notes.md')
    expect(form.get('thread_id')).toBe('t1')
    await api.addFile(file, null)
    expect((sent[1]!.init!.body as FormData).has('thread_id')).toBe(false)
    answer = () => Response.json({ error: 'exists' }, { status: 409 })
    const refused = await api.addFile(file, null).catch((error: unknown) => error)
    expect(refused).toBeInstanceOf(ApiError)
    expect((refused as ApiError).error).toBe('exists')
  })
})

describe('a file being read', () => {
  const file = (id: string, progress: KnowledgeRow['progress'], title = `${id}.pdf`): KnowledgeRow => ({
    ref: { kind: 'file', id },
    pos: 1,
    kind: 'file',
    title,
    line: '',
    date: null,
    progress,
  })

  it("reads Knowledge's list again every 2 seconds while a file in it is being read, and stops when none is", () => {
    const interval = (rows: KnowledgeRow[], ask: { tab: string } | { q: string } = { tab: 'all' }) => {
      const options = itemsQuery({} as Api, 'knowledge', ask)
      const data: InfiniteData<Items> = { pages: [{ rows, next: null, what: 'all' }], pageParams: [null] }
      const every = options.refetchInterval as (query: { state: { data: InfiniteData<Items> | undefined } }) => number | false
      return every({ state: { data } })
    }
    expect(interval([file('file-a', { done: 0, of: 0 }), ...knowledgeRows.slice(2)])).toBe(READING_POLL_MS)
    expect(READING_POLL_MS).toBe(2000)
    expect(interval([file('file-a', null), ...knowledgeRows.slice(2)])).toBe(LIST_REFRESH_MS)
    expect(interval([file('file-a', { done: 1, of: 4 })], { tab: 'files' })).toBe(READING_POLL_MS)
    expect(interval([file('file-a', null)], { tab: 'files' })).toBe(LIST_REFRESH_MS)
    expect(interval([file('file-a', { done: 3, of: 9 })], { q: 'notes' })).toBe(READING_POLL_MS)
    expect(interval([file('file-a', null)], { q: 'notes' })).toBe(false)
    expect(stillReading(knowledgeRows)).toBe(true)
    expect(stillReading(knowledgeRows.slice(2))).toBe(false)
    expect(stillReading([])).toBe(false)
  })

  it('shows All once a file is added from a search, Memories or People; on All or Files it stays', () => {
    expect(listAfterAdding({ q: 'notes', from: 'files' }, 'all')).toEqual({ tab: 'all' })
    expect(listAfterAdding({ tab: 'memories' }, 'all')).toEqual({ tab: 'all' })
    expect(listAfterAdding({ tab: 'people' }, 'all')).toEqual({ tab: 'all' })
    expect(listAfterAdding({ tab: 'all' }, 'all')).toBeNull()
    expect(listAfterAdding({ tab: 'files' }, 'all')).toBeNull()
    expect(listAfterAdding({ tab: null }, 'all')).toBeNull()
    expect(listAfterAdding({ q: 'notes' }, undefined)).toBeNull()
  })

  it('finds the files whose reading ended between two reads of the list', () => {
    const before = [
      file('file-a', { done: 1, of: 4 }),
      file('file-b', { done: 0, of: 0 }),
      file('file-c', null),
      file('file-d', { done: 0, of: 0 }),
    ]
    const after = [file('file-a', null), file('file-b', { done: 2, of: 4 }), file('file-c', null)]
    expect(readingEnded(before, after).map((row) => row.ref.id)).toEqual(['file-a'])
    expect(readingEnded(after, after)).toEqual([])
  })

  it('says a file is ready, or could not be read, from its state opened; nothing for any other state', () => {
    expect(readingEndedLine('Boiler notes.md', 'Added Friday, December 11 · Ready')).toBe('Boiler notes.md is ready.')
    expect(readingEndedLine('Boiler notes.md', 'Added Friday, December 11 · Could not be read')).toBe(
      'Boiler notes.md could not be read.',
    )
    expect(readingEndedLine('a.pdf', 'Added Friday, December 11 · Held for your review')).toBeNull()
    expect(readingEndedLine('a.pdf', null)).toBeNull()
  })

  it('has a polite line in the island, empty until a reading ends', () => {
    expect(front(knowledgeRows)).toContain('<div aria-live="polite" class="sr-only"></div>')
  })
})
