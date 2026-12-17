import { QueryClient, QueryClientProvider, type InfiniteData } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { KnowledgeOpen, NewSpaceFromTab } from '../src/components/KnowledgePage'
import { PageTrail, TickRow } from '../src/components/KnowledgeParts'
import { AddKnowledge, FileTextScreen, SpaceFormScreen, SpacesFor } from '../src/components/KnowledgeScreens'
import type { SpaceChanges } from '../src/components/SpacesApp'
import { createApi } from '../src/core/api'
import { APP_CLOSE_ID, APP_SWITCHER_ID } from '../src/core/apps'
import {
  CUT_LINE,
  FILE_START_CHARS,
  fileState,
  fileTextQuery,
  ITEM_HEADING_ID,
  knowledgeLinkId,
  knowledgeRowId,
  NO_TEXT,
  noTextLine,
  paragraphs,
  spaceLine,
  trailBefore,
  type TrailStep,
} from '../src/core/knowledge'
import type { Look } from '../src/core/looks'
import { MOST_ADDED } from '../src/core/spaces'
import type { Items, KnowledgeRow, OpenKnowledge, Ref } from '../src/core/types'
import { itemsQuery, ServicesContext, type Services } from '../src/services'

/*
 * Knowledge's pages (web/DESIGN.md, "Knowledge's pages"): the trail, the header, the cards
 * and the foot of an item opened, and the screens of a choice.
 */

const noop = () => {}
const done = async () => ({ done: true }) as const
const spaces: SpaceChanges = { change: done, file: done, add: done, place: done, make: done }
const api = createApi('http://backend')

/**
 * The pieces of text of `html` in sight of a reader, in order: its tags, and the copy of the
 * trail kept out of sight to be measured, taken out.
 */
const words = (html: string) =>
  html
    .replace(/<ol[^>]*aria-hidden="true"[\s\S]*?<\/ol>/g, '')
    .replace(/<!-- -->/g, '')
    .replace(/<[^>]+>/g, '|')
    .replaceAll('&#x27;', "'")
    .replaceAll('&amp;', '&')
    .split('|')
    .filter(Boolean)

/** `node` drawn with the page's services and a cache of its own (`cache`, seeded by a test). */
function drawn(node: ReactNode, cache = new QueryClient()) {
  return renderToStaticMarkup(
    <ServicesContext value={{ api } as unknown as Services}>
      <QueryClientProvider client={cache}>{node}</QueryClientProvider>
    </ServicesContext>,
  )
}

const STEPS: TrailStep[] = [
  { label: 'Knowledge', onGo: noop },
  { label: 'Spaces', onGo: noop },
]

/** An item opened, as AppShell draws it. */
function page(open: OpenKnowledge | undefined, offered: SpaceChanges | null = spaces, steps = STEPS) {
  return drawn(
    <KnowledgeOpen
      steps={steps}
      open={open}
      failure={null}
      arriving={false}
      onFollow={noop}
      onOpenChat={noop}
      onChange={done}
      spaces={offered ?? undefined}
    />,
  )
}

const person = (id: string): Ref => ({ kind: 'person', id })
const memory = (id: string): Ref => ({ kind: 'memory', id })
const file = (id: string): Ref => ({ kind: 'file', id })
const HEALTH_REF: Ref = { kind: 'space', id: 'space-1' }

const HELD = [
  { ref: person('person-4'), title: 'Dr. Amara Okoye', line: 'My dentist' },
  { ref: memory('memory-39'), title: 'Your knee hurts at around 3 km, so runs stay at 3 km for now.', line: 'Saved Friday, December 4' },
  { ref: memory('memory-40'), title: 'You want to run a 10K in April.', line: 'Saved Thursday, December 10' },
  { ref: memory('memory-1'), title: 'Your dentist is Dr. Okoye at Harbor Dental.', line: 'Saved Friday, November 20' },
  { ref: file('file-10k'), title: '10K plan.pdf', line: 'Added Friday, December 11' },
]

/** Health opened, as the backend draws it (web/API.md). */
const HEALTH: OpenKnowledge = {
  ref: HEALTH_REF,
  kind: 'space',
  title: 'Health',
  subtitle: null,
  sections: [
    { heading: "What it's for", count: null, blocks: [{ type: 'text', text: 'Check-ups, my knee, and training for a 10K in April.' }] },
    { heading: 'In this space', count: 5, blocks: [{ type: 'links', items: HELD }] },
  ],
  actions: ['edit', 'archive', 'delete', 'add'],
}

/** A memory from a chat, in no space. */
const KNEE: OpenKnowledge = {
  ref: memory('memory-39'),
  kind: 'memory',
  title: 'Your knee hurts at around 3 km, so runs stay at 3 km for now.',
  subtitle: null,
  sections: [
    {
      heading: 'Came from',
      count: null,
      blocks: [{ type: 'chat', thread_id: 't-run', title: 'Running plan', date: '2026-12-04T10:00:00Z', exists: true }],
    },
    { heading: 'Spaces', count: 0, blocks: [] },
  ],
  actions: ['correct', 'erase', 'file', 'unfile', 'spaces'],
}

/** Dr. Okoye, filed in Health. */
const OKOYE: OpenKnowledge = {
  ref: person('person-4'),
  kind: 'person',
  title: 'Dr. Amara Okoye',
  subtitle: 'My dentist',
  sections: [
    {
      heading: 'How to reach them',
      count: null,
      blocks: [
        {
          type: 'lines',
          rows: [
            { label: 'Email', value: 'amara.okoye@harbordental.example', state: 'Confirmed' },
            { label: 'Phone', value: '555 0142', state: null },
          ],
        },
      ],
    },
    { heading: 'Notes', count: 1, blocks: [{ type: 'text', text: 'Checkups every six months.' }] },
    {
      heading: 'Spaces',
      count: 1,
      blocks: [{ type: 'links', items: [{ ref: HEALTH_REF, title: 'Health', line: '5 things · Check-ups, my knee' }] }],
    },
  ],
  actions: ['file', 'unfile', 'spaces'],
}

/** A file, ready, with a memory from it. */
const LEASE: OpenKnowledge = {
  ref: file('file-lease'),
  kind: 'file',
  title: 'Lease 2026.pdf',
  subtitle: 'Added Friday, December 11',
  sections: [
    {
      heading: 'Memories from it',
      count: 1,
      blocks: [{ type: 'links', items: [{ ref: memory('memory-8'), title: 'Rent is due on the 1st.', line: 'Saved Friday, December 11' }] }],
    },
    { heading: 'Spaces', count: 0, blocks: [] },
  ],
  actions: ['file', 'unfile', 'spaces'],
}

describe('the trail', () => {
  const list = { tab: 'memories' }
  const atMemory: Look = { app: 'knowledge', list, open: { ref: memory('memory-39'), pos: 3, trail: [] } }
  const TABS = [
    { id: 'all', label: 'All' },
    { id: 'spaces', label: 'Spaces' },
    { id: 'memories', label: 'Memories' },
  ]

  it('starts at Knowledge, then the list the item was opened from, each going back with the focus on the row opened', () => {
    expect(trailBefore(atMemory, TABS, null)).toEqual([
      { label: 'Knowledge', to: { ...atMemory, list: { tab: 'all' }, open: null }, focus: APP_SWITCHER_ID },
      { label: 'Memories', to: { ...atMemory, open: null }, focus: knowledgeRowId(3) },
    ])
    // All is Knowledge itself: no step of its own.
    const onAll: Look = { ...atMemory, list: { tab: 'all' } }
    expect(trailBefore(onAll, TABS, null)).toEqual([
      { label: 'Knowledge', to: { ...onAll, open: null }, focus: knowledgeRowId(3) },
    ])
  })

  it("names a search by its words and a list the assistant showed by its name", () => {
    const searched: Look = { ...atMemory, list: { q: 'knee', from: 'memories' } }
    expect(trailBefore(searched, TABS, null).map((stop) => stop.label)).toEqual(['Knowledge', 'knee'])
    const shown: Look = { ...atMemory, list: { shown: { app: 'knowledge', rows: [], what: null } } } as unknown as Look
    expect(trailBefore(shown, TABS, 'Your memories').map((stop) => stop.label)).toEqual(['Knowledge', 'Your memories'])
  })

  it('holds each item come through by a link, going back to it with the focus on the link followed', () => {
    const atFile: Look = {
      ...atMemory,
      open: {
        ref: file('file-lease'),
        pos: null,
        trail: [
          { ref: memory('memory-39'), pos: 3, title: 'Your knee hurts…' },
          { ref: person('person-4'), pos: null, title: 'Dr. Amara Okoye' },
        ],
      },
    }
    const stops = trailBefore(atFile, TABS, null)
    expect(stops.map((stop) => stop.label)).toEqual(['Knowledge', 'Memories', 'Your knee hurts…', 'Dr. Amara Okoye'])
    expect(stops[2]).toEqual({
      label: 'Your knee hurts…',
      to: { ...atFile, open: { ref: memory('memory-39'), pos: 3, trail: [] } },
      focus: knowledgeLinkId(person('person-4')),
    })
    expect(stops[3]!.focus).toBe(knowledgeLinkId(file('file-lease')))
    // An item opened with no list position goes back to the list with the focus on the close button.
    const loose: Look = { ...atMemory, open: { ref: memory('memory-1'), pos: null, trail: [] } }
    expect(trailBefore(loose, TABS, null)[1]!.focus).toBe(APP_CLOSE_ID)
    expect(trailBefore({ ...atMemory, app: 'mail' }, TABS, null)).toEqual([])
  })

  it('is a nav of an ordered list, every step but the last a link, the last where you are; narrow, the way back to the parent', () => {
    const html = renderToStaticMarkup(<PageTrail steps={STEPS} here="Health" />)
    expect(html).toMatch(/^<nav aria-label="Where you are" data-island-tall=""/)
    const [shown] = html.match(/<ol class="flex[\s\S]*?<\/ol>/) ?? ['']
    expect(words(shown)).toEqual(['Knowledge', 'Spaces', 'Health'])
    expect(shown.match(/<button/g)).toHaveLength(2)
    expect(shown).toContain('<li aria-current="page"')
    // The narrow way back: hidden but where the island is narrow, its words for a screen reader.
    expect(html).toMatch(/<button type="button" class="hidden [^"]*@max-\[32rem\]:inline-flex"[\s\S]*Back to <\/span><span class="truncate">Spaces</)
  })
})

describe('a space opened', () => {
  it("has the trail, its name, What it's for, then one list of what is filed in it, each with Remove; no kind over it", () => {
    const html = page(HEALTH)
    const said = words(html)
    // The trail (and its narrow way back), then the name alone.
    expect(said.slice(0, 7)).toEqual(['Knowledge', 'Spaces', 'Health', 'Back to ', 'Spaces', 'Health', "What it's for"])
    expect(html).toContain(`<h3 id="${ITEM_HEADING_ID}" tabindex="-1"`)
    expect(said).not.toContain('Space')
    expect(said.indexOf("What it's for")).toBeLessThan(said.indexOf('In this space'))
    // One list: no group headings.
    for (const group of ['People', 'Memories', 'Files']) expect(said).not.toContain(group)
    expect(said[said.indexOf('In this space') + 1]).toBe(' · 5')
    expect(html).toContain('aria-label="Add knowledge to Health"')
    expect(said.filter((each) => each === 'Remove')).toHaveLength(5)
    expect(html).toContain('aria-label="Remove Dr. Amara Okoye from Health"')
    // A memory is named by what it is: its words may be long.
    expect(html).toContain('aria-label="Remove this memory from Health"')
    expect(html).toContain('aria-label="Remove 10K plan.pdf from Health"')
    // The foot: Edit and Archive, Delete apart.
    expect(said.slice(-3)).toEqual(['Edit', 'Archive', 'Delete'])
    expect(html).toMatch(/class="[^"]*ms-auto"[^>]*>(<svg[\s\S]*?<\/svg>)<span class="@max-\[32rem\]:sr-only">Delete/)
    expect(said).not.toContain('Bring back')
  })

  it('says Archived under its name, is brought back, and takes nothing in or out while it is', () => {
    const archived = { ...HEALTH, subtitle: 'Archived', actions: ['edit', 'restore', 'delete'] }
    const html = page(archived)
    const said = words(html)
    expect(said).toContain('Archived')
    expect(said).toContain('Bring back')
    expect(said).not.toContain('Archive')
    expect(said).not.toContain('Remove')
    expect(html).not.toContain('Add knowledge to Health')
  })

  it('shows five rows of a long list, then "Show all n"', () => {
    const more = [...HELD, { ref: file('file-a'), title: 'a.md', line: '' }, { ref: file('file-b'), title: 'b.md', line: '' }]
    const long = { ...HEALTH, sections: [{ heading: 'In this space', count: 7, blocks: [{ type: 'links' as const, items: more }] }] }
    const said = words(page(long))
    expect(said.filter((each) => each === 'Remove')).toHaveLength(5)
    expect(said).toContain('Show all 7')
    expect(said).not.toContain('a.md')
  })

  it('has only the trail while it is being read', () => {
    expect(words(page(undefined))).toEqual(['Knowledge', 'Spaces', 'Back to ', 'Spaces'])
  })

  it('has no count on a card that holds nothing', () => {
    const empty = { ...HEALTH, sections: [{ heading: 'In this space', count: 0, blocks: [] }] }
    const said = words(page(empty))
    expect(said[said.indexOf('In this space') + 1]).toBe('Add')
  })
})

describe('a memory opened', () => {
  it('says where it came from as one row to the chat, with no count; its Spaces card is its heading and Add', () => {
    const html = page(KNEE, spaces, [{ label: 'Knowledge', onGo: noop }, { label: 'Memories', onGo: noop }])
    const said = words(html)
    expect(said).toContain('Came from')
    expect(html).toContain('aria-label="Open the chat Running plan"')
    expect(said).toEqual(expect.arrayContaining(['Running plan', 'A chat on December 4', 'Open chat']))
    expect(said[said.indexOf('Spaces', 3) + 1]).toBe('Add')
    expect(html).toContain('aria-label="Add this memory to a space"')
    expect(said.slice(-2)).toEqual(['Correct', 'Erase'])
  })

  it("has Change on the spaces it is in, each a row with what it holds; without spaces offered, no card", () => {
    const filed = { ...KNEE, sections: [KNEE.sections[0]!, OKOYE.sections[2]!] }
    const html = page(filed)
    expect(html).toContain('aria-label="Change the spaces this memory is in"')
    expect(words(html)).toEqual(expect.arrayContaining(['Health', '5 things']))
    expect(words(html)).not.toContain('5 things · Check-ups, my knee')
    expect(page(KNEE, null)).not.toMatch(/<h4[^>]*>Spaces/)
  })
})

describe('a person opened', () => {
  it('has their ways to reach them, each its value over its kind and state; notes as words; no foot', () => {
    const html = page(OKOYE)
    const said = words(html)
    expect(said).toEqual(
      expect.arrayContaining(['amara.okoye@harbordental.example', 'Email · Confirmed', '555 0142', 'Phone', 'Checkups every six months.']),
    )
    expect(html).toContain('aria-label="Change the spaces Dr. Amara Okoye is in"')
    for (const action of ['Correct', 'Erase', 'Download original', 'Edit']) expect(said).not.toContain(action)
  })
})

describe('a file opened', () => {
  it('opens with "In the file", holding its height while it is read, and has "Download original" in its foot', () => {
    const html = page(LEASE, spaces, [{ label: 'Knowledge', onGo: noop }, { label: 'Files', onGo: noop }])
    const said = words(html)
    expect(said.indexOf('In the file')).toBeLessThan(said.indexOf('Memories from it'))
    expect(html).toContain('<div aria-busy="true"')
    expect(html).toContain('<a href="http://backend/v0/apps/knowledge/items/file-lease/original" download=""')
    expect(said.at(-1)).toBe('Download original')
  })

  it('shows its first lines, the last cut, with "Read all"', () => {
    const cache = new QueryClient()
    cache.setQueryData(fileTextQuery(api.fileText, LEASE, FILE_START_CHARS).queryKey, {
      text: 'Lease summary\n\nRent is 1,450 dollars, due on the first',
      cut: true,
    })
    const html = drawn(
      <KnowledgeOpen steps={STEPS} open={LEASE} failure={null} arriving={false} onFollow={noop} onOpenChat={noop} onChange={done} spaces={spaces} />,
      cache,
    )
    expect(html).toContain('aria-label="Read all of Lease 2026.pdf"')
    expect(html).toMatch(/<p class="whitespace-pre-wrap wrap-break-word ">Lease summary<\/p>/)
    expect(html).toMatch(/<p class="whitespace-pre-wrap wrap-break-word line-clamp-2">Rent is/)
  })

  it('says its state in one line when it has no text to show', () => {
    expect(noTextLine('being_read')).toBe('Being read')
    expect(noTextLine('not_read')).toBe('Could not be read')
    expect(noTextLine(null)).toBe("Couldn't read the text just now.")
  })

  it('says "No text in this file." with no "Read all" when its text has no words', () => {
    const cache = new QueryClient()
    cache.setQueryData(fileTextQuery(api.fileText, LEASE, FILE_START_CHARS).queryKey, { text: '', cut: false })
    const html = drawn(
      <KnowledgeOpen steps={STEPS} open={LEASE} failure={null} arriving={false} onFollow={noop} onOpenChat={noop} onChange={done} spaces={spaces} />,
      cache,
    )
    expect(words(html)).toContain(NO_TEXT)
    expect(NO_TEXT).toBe('No text in this file.')
    expect(html).not.toContain('Read all')
  })

  it("asks for its text once while the file is unchanged, keyed by the file's state so the card is read again as reading ends", () => {
    const reading = { ...LEASE, subtitle: 'Added Friday, December 11 · Being read' }
    expect(fileState(LEASE.subtitle)).toBe('Ready')
    expect(fileState(reading.subtitle)).toBe('Being read')
    expect(fileState(null)).toBe('Ready')
    const start = fileTextQuery(api.fileText, LEASE, FILE_START_CHARS)
    expect(start.queryKey).toEqual(['file-text', 'file-lease', 'Ready', FILE_START_CHARS])
    expect(fileTextQuery(api.fileText, reading, FILE_START_CHARS).queryKey).toEqual(['file-text', 'file-lease', 'Being read', FILE_START_CHARS])
    expect(fileTextQuery(api.fileText, LEASE, null).queryKey).toEqual(['file-text', 'file-lease', 'Ready', null])
    expect(start).toMatchObject({ staleTime: Infinity, refetchOnWindowFocus: false, refetchOnMount: false, retry: false })
  })
})

/** A list of Knowledge, as the backend answers it, kept in `cache`. */
function listed(cache: QueryClient, ask: Parameters<typeof itemsQuery>[2], rows: Partial<KnowledgeRow>[]) {
  const page: InfiniteData<Items> = {
    pages: [{ rows: rows.map((row, at) => ({ pos: at + 1, date: null, progress: null, line: '', ...row })) as KnowledgeRow[], next: null, what: 'all' }],
    pageParams: [null],
  }
  cache.setQueryData(itemsQuery(api, 'knowledge', ask).queryKey, page)
}

describe('the screens of a choice', () => {
  it('Add knowledge: search, chips, rows with a tick; what is in the space is ticked, dimmed and said so; Add n waits for a tick', () => {
    const cache = new QueryClient()
    listed(cache, { tab: 'all' }, [
      { ref: HEALTH_REF, kind: 'space', title: 'Health' },
      { ref: person('person-4'), kind: 'person', title: 'Dr. Amara Okoye', line: 'My dentist' },
      { ref: memory('memory-9'), kind: 'memory', title: 'You run on Tuesdays.', line: 'Saved Monday, December 7' },
    ])
    const html = drawn(<AddKnowledge space={HEALTH} spaces={spaces} onClose={noop} />, cache)
    const said = words(html)
    expect(said.slice(0, 1)).toEqual(['Add knowledge'])
    expect(html).toContain('aria-label="Search"')
    expect(html).toMatch(/role="group" aria-label="Show"/)
    expect([...html.matchAll(/aria-pressed="(true|false)"[^>]*>(All|Memories|People|Files)</g)].map((m) => [m[2], m[1]])).toEqual([
      ['All', 'true'],
      ['Memories', 'false'],
      ['People', 'false'],
      ['Files', 'false'],
    ])
    // A space is not filed into a space.
    expect(said).not.toContain('Health')
    expect(html).toMatch(/aria-pressed="true" aria-disabled="true"[\s\S]*?Dr\. Amara Okoye[\s\S]*?In this space/)
    expect(html).toMatch(/aria-pressed="false" class[\s\S]*?You run on Tuesdays\./)
    expect(html).toMatch(/aria-disabled="true" class="[^"]*">Add (<!-- -->)?0<\/button>/)
    expect(said.at(-1)).toBe('Cancel')
  })

  it('Spaces: every active space with a tick, what it holds, then New space…; Save waits for a change', () => {
    const cache = new QueryClient()
    listed(cache, { tab: 'spaces' }, [
      { ref: HEALTH_REF, kind: 'space', title: 'Health', line: '5 things · Check-ups, my knee' },
      { ref: { kind: 'space', id: 'space-2' }, kind: 'space', title: 'Moving house', line: '2 things' },
      { ref: { kind: 'space', id: 'space-3' }, kind: 'space', title: 'Old job', line: 'Archived · Nothing filed', archived: true },
    ])
    const html = drawn(
      <SpacesFor start={[]} thing={KNEE} ticked={[]} onTick={noop} spaces={spaces} onMake={noop} onClose={noop} />,
      cache,
    )
    const said = words(html)
    expect(said).toEqual(['Spaces for this memory', 'Health', '5 things', 'Moving house', '2 things', 'New space…', 'Save', 'Cancel'])
    expect(html).toMatch(/aria-disabled="true" class="[^"]*">Save</)
    const changed = drawn(
      <SpacesFor start={[]} thing={KNEE} ticked={[HEALTH_REF]} onTick={noop} spaces={spaces} onMake={noop} onClose={noop} />,
      cache,
    )
    expect(changed).toMatch(/<button type="button" class="[^"]*">Save</)
    expect(changed).toMatch(/aria-pressed="true"[\s\S]*?Health/)
    expect(words(drawn(<SpacesFor start={[]} thing={OKOYE} ticked={[]} onTick={noop} spaces={spaces} onMake={noop} onClose={noop} />, cache))[0]).toBe(
      'Spaces for Dr. Amara Okoye',
    )
  })

  it("New space and Edit: a name, and what it's for in a box three lines tall; Create or Save, and Cancel", () => {
    const made = drawn(<SpaceFormScreen form="make-space" onSave={done} onClose={noop} />)
    expect(words(made)).toEqual(['New space', 'Name', "What it's for", 'Create', 'Cancel'])
    expect(made).toMatch(/<textarea id="make-space-description" rows="3"[^>]*placeholder="Check-ups, my knee, and training for a 10K in April\."/)
    const edited = drawn(<SpaceFormScreen form="edit-space" space={HEALTH} onSave={done} onClose={noop} />)
    expect(words(edited)).toEqual(['Edit Health', 'Name', "What it's for", 'Check-ups, my knee, and training for a 10K in April.', 'Save', 'Cancel'])
    expect(edited).toContain('value="Health"')
    expect(edited).not.toContain('placeholder=')
    // Edit's Save waits for a field to differ; New space's Create does not.
    expect(edited).toMatch(/aria-disabled="true" class="[^"]*">Save</)
    expect(made).toMatch(/<button type="submit" form="make-space-form" class="[^"]*">Create</)
  })

  it('New space from the Spaces tab: the trail Knowledge › Spaces › New space, then the form', () => {
    const html = drawn(<NewSpaceFromTab list="Spaces" spaces={spaces} onAll={noop} onClose={noop} onMade={noop} />)
    expect(words(html)).toEqual(['Knowledge', 'Spaces', 'New space', 'Back to ', 'Spaces', 'New space', 'Name', "What it's for", 'Create', 'Cancel'])
    expect(html).toMatch(/<li aria-current="page"[^>]*><span[^>]*>New space</)
  })

  it('Add knowledge: a row not ticked can not be ticked once the most are', () => {
    expect(MOST_ADDED).toBe(50)
    const off = renderToStaticMarkup(<TickRow kind="memory" title="You run on Tuesdays." line={null} ticked={false} off onToggle={noop} />)
    expect(off).toMatch(/aria-pressed="false" aria-disabled="true"/)
    expect(words(off)).not.toContain('In this space')
    const on = renderToStaticMarkup(<TickRow kind="memory" title="You run on Tuesdays." line={null} ticked={false} onToggle={noop} />)
    expect(on).not.toContain('aria-disabled')
  })

  it("Text: the file's whole text, paragraph by paragraph, and Download original", () => {
    const cache = new QueryClient()
    cache.setQueryData(fileTextQuery(api.fileText, LEASE, null).queryKey, {
      text: 'Lease summary\n\nRent and payments\n\nMonthly rent.',
      cut: false,
    })
    const said = words(drawn(<FileTextScreen file={LEASE} onClose={noop} />, cache))
    expect(said).toEqual(['Lease 2026.pdf', 'Lease summary', 'Rent and payments', 'Monthly rent.', 'Download original'])
  })

  it('Text: a text cut at its most ends with one quiet line; the whole of it held by the card is not asked for again', () => {
    const cut = new QueryClient()
    cut.setQueryData(fileTextQuery(api.fileText, LEASE, null).queryKey, { text: 'Lease summary', cut: true })
    expect(words(drawn(<FileTextScreen file={LEASE} onClose={noop} />, cut))).toEqual([
      'Lease 2026.pdf',
      'Lease summary',
      CUT_LINE,
      'Download original',
    ])
    expect(CUT_LINE).toBe('Cut here. The original has the rest.')
    // The card holds the whole text (not cut): the screen draws it at once, with nothing asked.
    const held = new QueryClient()
    held.setQueryData(fileTextQuery(api.fileText, LEASE, FILE_START_CHARS).queryKey, { text: 'Short lease.', cut: false })
    expect(words(drawn(<FileTextScreen file={LEASE} onClose={noop} />, held))).toEqual(['Lease 2026.pdf', 'Short lease.', 'Download original'])
    // The card holds only the start (cut): the screen waits for the whole.
    const start = new QueryClient()
    start.setQueryData(fileTextQuery(api.fileText, LEASE, FILE_START_CHARS).queryKey, { text: 'Lease', cut: true })
    expect(words(drawn(<FileTextScreen file={LEASE} onClose={noop} />, start))).toEqual(['Lease 2026.pdf', 'Download original'])
  })
})

describe("a page's words", () => {
  it("cut a space's line to what it holds, and a file's text into paragraphs", () => {
    expect(spaceLine('5 things · Check-ups, my knee')).toBe('5 things')
    expect(spaceLine('Archived · 1 thing · Old')).toBe('Archived · 1 thing')
    expect(spaceLine('Nothing filed')).toBe('Nothing filed')
    expect(paragraphs('One\n\n\nTwo\n  \nThree\nstill three')).toEqual(['One', 'Two', 'Three\nstill three'])
  })
})
