import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { KnowledgeLead, KnowledgeOpen } from '../src/components/KnowledgeApp'
import { SpaceOpen, type SpaceChanges } from '../src/components/SpacesApp'
import { ApiError, createApi } from '../src/core/api'
import { REFUSED_LINE } from '../src/core/apps'
import { emptyLine } from '../src/core/knowledge'
import { listName, listQuery, type Look } from '../src/core/looks'
import {
  fieldsOf,
  onSpacesTab,
  refusedFiling,
  refusedSpace,
  SEARCH_SPACES,
  spacesHolding,
} from '../src/core/spaces'
import type { AppInfo, OpenKnowledge } from '../src/core/types'

const noop = () => {}
const done = async () => ({ done: true }) as const
const spaces: SpaceChanges = { change: done, file: done, make: done }

/** Knowledge as `/v0/apps` lists it. */
const KNOWLEDGE: AppInfo = {
  app: 'knowledge',
  title: 'Knowledge',
  kind: 'memory',
  kinds: ['memory', 'person', 'file', 'space'],
  search: true,
  open: true,
  actions: ['correct', 'erase', 'edit', 'archive', 'restore', 'delete', 'file', 'unfile'],
  tabs: [
    { id: 'all', label: 'All' },
    { id: 'spaces', label: 'Spaces' },
    { id: 'memories', label: 'Memories' },
  ],
}

/** Health opened, as the backend draws it (web/API.md). */
const HEALTH: OpenKnowledge = {
  ref: { kind: 'space', id: 'space-1' },
  kind: 'space',
  title: 'Health',
  subtitle: null,
  sections: [
    { heading: "What it's for", blocks: [{ type: 'text', text: 'Check-ups and the 10K' }] },
    {
      heading: 'In this space',
      blocks: [
        { type: 'links', items: [{ ref: { kind: 'person', id: 'person-4' }, title: 'Dr. Amara Okoye', line: 'My dentist' }] },
        {
          type: 'links',
          items: [{ ref: { kind: 'memory', id: 'memory-1' }, title: 'Your dentist is Dr. Okoye.', line: 'Saved Friday' }],
        },
        { type: 'links', items: [{ ref: { kind: 'file', id: 'file-10k' }, title: '10K plan.pdf', line: 'Added Monday' }] },
      ],
    },
  ],
  actions: ['edit', 'archive', 'delete'],
}

/** A memory filed in Health. */
const DENTIST: OpenKnowledge = {
  ref: { kind: 'memory', id: 'memory-1' },
  kind: 'memory',
  title: 'Your dentist is Dr. Okoye.',
  subtitle: 'Saved Friday',
  sections: [
    {
      heading: 'Spaces',
      blocks: [{ type: 'links', items: [{ ref: HEALTH.ref, title: 'Health', line: '3 things · Check-ups and the 10K' }] }],
    },
  ],
  actions: ['correct', 'erase', 'file', 'unfile'],
}

/** The text of `html` with its tags taken out, its pieces joined by `|`. */
const words = (html: string) => html.replace(/<[^>]+>/g, '|').split('|').filter(Boolean)

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('the Spaces tab', () => {
  it('searches the spaces alone: the tab goes with the words, and the list has a name of its own', () => {
    const searched: Look = { app: 'knowledge', list: { q: 'knee', from: 'spaces' }, open: null }
    expect(listQuery(searched, KNOWLEDGE)).toEqual({ tab: 'spaces', q: 'knee' })
    // From any other tab, a search reads every kind Splash keeps.
    expect(listQuery({ ...searched, list: { q: 'knee', from: 'memories' } }, KNOWLEDGE)).toEqual({ q: 'knee' })
    expect(listQuery({ ...searched, app: 'mail', list: { q: 'knee', from: 'spaces' } }, KNOWLEDGE)).toEqual({ q: 'knee' })
    const ask = listQuery(searched, KNOWLEDGE)!
    expect(listName({ ...searched, list: ask })).toBe('knowledge|tab:spaces|q:knee')
    expect(listName({ ...searched, list: { q: 'knee' } })).toBe('knowledge|q:knee')
    expect(onSpacesTab(searched)).toBe(true)
    expect(onSpacesTab({ ...searched, list: { tab: 'spaces' } })).toBe(true)
    expect(onSpacesTab({ ...searched, list: { tab: 'all' } })).toBe(false)
    expect(emptyLine(false, 'spaces')).toBe('No spaces yet.')
  })

  it('has "New space" in place of "Add a file", and its search box is named for spaces', () => {
    const html = renderToStaticMarkup(
      <KnowledgeLead q={null} adding={false} onSearch={noop} onClear={noop} onAdd={noop} spaces={spaces} />,
    )
    expect(html).toContain(`aria-label="${SEARCH_SPACES}"`)
    expect(words(html)).toContain('New space')
    expect(words(html)).not.toContain('Add a file')
    expect(html).toContain('aria-expanded="false"')
  })

  it('is asked for with both the tab and the words; a space is made, its refusal thrown with its word', async () => {
    const sent: { url: string; init?: RequestInit }[] = []
    let answer = () => Response.json({ changed: [{ kind: 'space', id: 'space-4' }], line: 'You made the space Garden.' }, { status: 201 })
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
      sent.push({ url, init })
      return answer()
    })
    const api = createApi('http://backend')
    expect(await api.makeSpace({ name: 'Garden', description: '' }, 't1')).toEqual({
      kind: 'done',
      changed: [{ kind: 'space', id: 'space-4' }],
      line: 'You made the space Garden.',
    })
    expect(sent[0]!.url).toBe('http://backend/v0/apps/knowledge/spaces')
    expect(JSON.parse(sent[0]!.init!.body as string)).toEqual({ name: 'Garden', description: '', thread_id: 't1' })
    answer = () => Response.json({ error: 'busy' }, { status: 409 })
    expect(await api.makeSpace({ name: 'Garden', description: '' }, null)).toEqual({ kind: 'refused', reason: 'busy' })
    expect(JSON.parse(sent[1]!.init!.body as string)).toEqual({ name: 'Garden', description: '' })
    answer = () => Response.json({ error: 'exists' }, { status: 409 })
    const refused = await api.makeSpace({ name: 'Garden', description: '' }, null).catch((error: unknown) => error)
    expect(refused).toBeInstanceOf(ApiError)
    expect((refused as ApiError).error).toBe('exists')
    answer = () => Response.json({ rows: [], next: null, what: 'spaces matching "knee"' })
    await api.items('knowledge', { tab: 'spaces', q: 'knee' })
    expect(sent[3]!.url).toBe('http://backend/v0/apps/knowledge/items?tab=spaces&q=knee')
  })
})

describe('a space opened', () => {
  it('draws what it is for, then what is filed in it by group, each with a way out of the space; its foot', () => {
    const html = renderToStaticMarkup(
      <SpaceOpen back="Spaces" open={HEALTH} failure={null} arriving={false} onBack={noop} onFollow={noop} spaces={spaces} />,
    )
    const said = words(html)
    expect(said.indexOf("What it's for")).toBeLessThan(said.indexOf('In this space'))
    expect(said.filter((each) => ['People', 'Memories', 'Files'].includes(each))).toEqual(['People', 'Memories', 'Files'])
    expect(html).toContain('aria-label="Take Dr. Amara Okoye out of Health"')
    // A memory is named by what it is: its words may be long.
    expect(html).toContain('aria-label="Take this memory out of Health"')
    expect(html).toContain('aria-label="Take 10K plan.pdf out of Health"')
    expect(said).toEqual(expect.arrayContaining(['Edit', 'Archive', 'Delete']))
    expect(said).not.toContain('Bring back')
  })

  it('says "Archived" under its name and is brought back, not archived, while it is', () => {
    const archived = { ...HEALTH, subtitle: 'Archived', actions: ['edit', 'restore', 'delete'] }
    const said = words(
      renderToStaticMarkup(
        <SpaceOpen back="Spaces" open={archived} failure={null} arriving={false} onBack={noop} onFollow={noop} spaces={spaces} />,
      ),
    )
    expect(said).toContain('Archived')
    expect(said).toContain('Bring back')
    expect(said).not.toContain('Archive')
  })

  it("starts its form from its name and what it's for", () => {
    expect(fieldsOf(HEALTH)).toEqual({ name: 'Health', description: 'Check-ups and the 10K' })
    expect(fieldsOf({ ...HEALTH, sections: [] })).toEqual({ name: 'Health', description: '' })
  })
})

describe('a thing filed into spaces', () => {
  it('has "Add to a space" in its foot, beside its own actions; the spaces it is in are its Spaces section', () => {
    const html = renderToStaticMarkup(
      <KnowledgeOpen
        back="Knowledge"
        open={DENTIST}
        failure={null}
        arriving={false}
        onBack={noop}
        onFollow={noop}
        onOpenChat={noop}
        onChange={async () => ({ done: true })}
        spaces={spaces}
      />,
    )
    expect(words(html)).toEqual(expect.arrayContaining(['Correct', 'Erase', 'Add to a space', 'Spaces', 'Health']))
    expect(spacesHolding(DENTIST)).toEqual([HEALTH.ref])
    // A person or a file has the one action: its foot is there for it.
    const person = { ...DENTIST, kind: 'person' as const, ref: { kind: 'person', id: 'person-4' }, actions: ['file', 'unfile'] }
    const alone = renderToStaticMarkup(
      <KnowledgeOpen
        back="Knowledge"
        open={person}
        failure={null}
        arriving={false}
        onBack={noop}
        onFollow={noop}
        onOpenChat={noop}
        onChange={async () => ({ done: true })}
        spaces={spaces}
      />,
    )
    expect(words(alone)).toContain('Add to a space')
    expect(words(alone)).not.toContain('Correct')
    // Not offered without the hand changes of spaces.
    const without = renderToStaticMarkup(
      <KnowledgeOpen
        back="Knowledge"
        open={person}
        failure={null}
        arriving={false}
        onBack={noop}
        onFollow={noop}
        onOpenChat={noop}
        onChange={async () => ({ done: true })}
      />,
    )
    expect(words(without)).not.toContain('Add to a space')
  })
})

describe('a change of a space refused', () => {
  const sent = (name: string, description = '') => ({ name, description })
  it('says why under the form, on the field it is about', () => {
    expect(refusedSpace('make', 'text', sent('   '))).toEqual({ done: false, line: 'A space needs a name.', close: false, field: 'name' })
    expect(refusedSpace('make', 'text', sent('x'.repeat(61)))).toMatchObject({ line: 'A name can be 60 characters at most.', field: 'name' })
    expect(refusedSpace('edit', 'text', sent('Ok', 'x'.repeat(501)))).toMatchObject({
      line: "What it's for can be 500 characters at most.",
      field: 'description',
    })
    expect(refusedSpace('make', 'text', sent('Two\nlines'))).toMatchObject({ line: 'A name is one line of words.', field: 'name' })
    expect(refusedSpace('make', 'exists', sent('Health'))).toMatchObject({ line: "There's already a space with that name.", field: 'name' })
  })

  it('closes saying nothing as it was, and closes saying so when it changed or is gone', () => {
    expect(refusedSpace('edit', 'unchanged')).toEqual({ done: false, line: null, close: true })
    expect(refusedSpace('archive', 'changed')).toEqual({ done: false, line: 'This space just changed. Look at it again.', close: true })
    expect(refusedSpace('delete', 'not_found')).toMatchObject({ line: 'This space is no longer there.', close: true })
  })

  it("has the three refusals of any hand change, and a line for anything else, by what was done", () => {
    for (const word of ['waiting', 'busy', 'away'] as const) {
      expect(refusedSpace('edit', word)).toMatchObject({ line: REFUSED_LINE[word], close: false })
      expect(refusedFiling(word)).toMatchObject({ line: REFUSED_LINE[word], close: false })
    }
    expect(refusedSpace('make', null)).toMatchObject({ line: "Couldn't save that just now." })
    expect(refusedSpace('archive', 'fields')).toMatchObject({ line: "Couldn't change that just now." })
    expect(refusedSpace('delete', null)).toMatchObject({ line: "Couldn't delete that just now." })
    expect(refusedFiling('changed')).toMatchObject({ line: 'This space just changed. Look at it again.', close: false })
    expect(refusedFiling('not_found')).toMatchObject({ line: 'That is no longer there.' })
    expect(refusedFiling(null)).toMatchObject({ line: "Couldn't change that just now." })
  })
})
