import { isValidElement, type ReactElement, type ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Trail, TrailLine } from '../src/components/Trail'
import { createApi } from '../src/core/api'
import { summaryOf } from '../src/core/trail'
import type { ShownPart, Step } from '../src/core/types'

const searched: Step = { name: 'web_search', ok: true, line: 'Searched the web: tide times' }
const unread: Step = { name: 'web_fetch', ok: false, line: 'tides.example.com: could not be read' }
const opened: Step = { name: 'read_email', ok: true, line: 'Opened email 4' }
const found: Step = { name: 'find_emails', ok: true, line: 'Searched your email' }

/** A list of `count` rows of the kind `kind` the assistant showed, with any field of its show changed. */
function shownList(count: number, kind = 'mail', changes: Partial<ShownPart['show']> = {}): ShownPart {
  return {
    type: 'shown',
    show: {
      id: 's_1',
      app: 'mail',
      what: { tab: 'all', q: null, label: 'latest emails' },
      rows: Array.from({ length: count }, (_, index) => ({
        ref: { kind, id: `r${index}` },
        pos: index + 1,
        sender: 'Northwind Books',
        subject: 'Your order',
        when: 'Yesterday',
        count: 1,
        unread: false,
        starred: false,
        draft: false,
      })),
      next: null,
      open: null,
      ...changes,
    },
    count,
  }
}

/** The first element of `tree` of the type `type`, found through its children. */
function find(tree: ReactNode, type: string): ReactElement<Record<string, unknown>> | undefined {
  if (Array.isArray(tree)) {
    for (const each of tree) {
      const found = find(each, type)
      if (found) return found
    }
    return undefined
  }
  if (!isValidElement<{ children?: ReactNode }>(tree)) return undefined
  if (tree.type === type) return tree as ReactElement<Record<string, unknown>>
  return find(tree.props.children, type)
}

/** Every button of `html`, its markup. */
const buttons = (html: string) => html.match(/<button\b[\s\S]*?<\/button>/g) ?? []

describe('the summary of what Splash did', () => {
  it('leads with what it showed, then how many steps when more than one', () => {
    expect(summaryOf([found], shownList(6))).toBe('Showed 6 emails')
    expect(summaryOf([found, opened, unread], shownList(6))).toBe('Showed 6 emails · 3 steps')
    expect(summaryOf([found], shownList(1))).toBe('Showed 1 email')
    expect(summaryOf([found], shownList(2, 'event'))).toBe('Showed 2 events')
    expect(summaryOf([found], shownList(3, 'person'))).toBe('Showed 3 people')
  })

  it('names an item opened, a list of mixed kinds, and an app shown with nothing in it', () => {
    expect(summaryOf([opened], shownList(5, 'mail', { open: { kind: 'mail', id: 'r3' } }))).toBe('Opened an email')
    expect(summaryOf([opened], shownList(1, 'reminder', { open: { kind: 'reminder', id: 'r0' } }))).toBe(
      'Opened a reminder',
    )
    const mixed = shownList(2)
    mixed.show.rows[1].ref = { kind: 'memory', id: 'm1' }
    expect(summaryOf([found], mixed)).toBe('Showed 2 items')
    expect(summaryOf([found], shownList(0, 'event', { app: 'calendar', what: null }))).toBe('Opened Calendar')
  })

  it('counts events and reminders shown together each, while every row shown is still there', () => {
    const day = shownList(3, 'event', { app: 'calendar' })
    day.show.rows[2].ref = { kind: 'reminder', id: 'reminder-1' }
    expect(summaryOf([found], day)).toBe('Showed 2 events and 1 reminder')
    // One gone since: how many of each there were is not known any more.
    expect(summaryOf([found], { ...day, count: 4 })).toBe('Showed 4 items')
    expect(summaryOf([found], shownList(2, 'reminder', { app: 'calendar' }))).toBe('Showed 2 reminders')
  })

  it('counts a list whose rows are no longer held by its app’s kind, as many as were shown', () => {
    expect(summaryOf([found], { ...shownList(0), count: 5 })).toBe('Showed 5 emails')
    expect(summaryOf([found], { ...shownList(0, 'memory', { app: 'knowledge' }), count: 3 })).toBe('Showed 3 items')
  })

  it('with nothing shown, leads with the line of its last step done, else its last step', () => {
    expect(summaryOf([searched, unread], undefined)).toBe('Searched the web: tide times · 2 steps')
    expect(summaryOf([searched, opened, unread], undefined)).toBe('Opened email 4 · 3 steps')
    expect(summaryOf([unread], undefined)).toBe('tides.example.com: could not be read')
  })
})

describe("a turn's line", () => {
  it('shows nothing for a turn with no step and nothing shown', () => {
    expect(renderToStaticMarkup(<Trail steps={[]} live={false} />)).toBe('')
    expect(renderToStaticMarkup(<Trail steps={[]} live />)).toBe('')
  })

  it('once ended, with more than one step, is one line closed by default that opens to them', () => {
    const html = renderToStaticMarkup(<Trail steps={[searched, unread, opened]} live={false} />)
    expect(buttons(html)).toHaveLength(1)
    expect(html).toContain('<button type="button" aria-expanded="false"')
    expect(html).toContain('Opened email 4 · 3 steps')
    // the list is there for the button to name, and hidden until it is opened
    const controls = /aria-controls="([^"]+)"/.exec(html)?.[1]
    expect(html).toContain(`<ul id="${controls}" hidden=""`)
  })

  it('with one step, is the summary alone: nothing more to open', () => {
    const html = renderToStaticMarkup(<Trail steps={[opened]} live={false} />)
    expect(html).toContain('Opened email 4')
    expect(html).not.toContain('<button')
    expect(html).not.toContain('<ul')
  })

  it('opens to the list of its steps, each with how it ended', () => {
    const html = renderToStaticMarkup(
      <TrailLine steps={[searched, unread]} shown={undefined} open listId="steps" onToggle={() => {}} />,
    )
    expect(html).toContain('aria-expanded="true"')
    expect(html).toContain('<ul id="steps" class=')
    expect(html).not.toContain('hidden=""')
    const items = html.match(/<li\b[\s\S]*?<\/li>/g) ?? []
    expect(items).toHaveLength(2)
    expect(items[0]).toContain('Searched the web: tide times')
    expect(items[0]).toContain('M2.75 6.25') // the tick
    expect(items[1]).toContain('tides.example.com: could not be read')
    expect(items[1]).toContain('M3.5 3.5l5 5') // the cross
  })

  it('toggles from its button', () => {
    const onToggle = vi.fn()
    const line = TrailLine({ steps: [searched, unread], shown: undefined, open: false, listId: 'steps', onToggle })
    const button = find(line, 'button')
    if (!button) throw new Error('no button')
    expect(button.props['aria-expanded']).toBe(false)
    expect(button.props['aria-controls']).toBe('steps')
    const press = button.props.onClick as () => void
    press()
    expect(onToggle).toHaveBeenCalledOnce()
  })

  it('ends in Open when the turn showed something: a control of its own, 2.75rem, that opens what it showed', () => {
    const shown = shownList(6)
    const html = renderToStaticMarkup(<Trail steps={[found, opened]} shown={shown} live={false} onShow={() => {}} />)
    const [toggle, open] = buttons(html)
    expect(toggle).toContain('aria-expanded="false"')
    expect(toggle).toContain('Showed 6 emails · 2 steps')
    expect(open).toMatch(/^<button type="button" aria-label="Open latest emails" class="flex min-h-11 /)
    expect(open).toContain('>Open</button>')
    expect(toggle).not.toContain('Open<')

    // Pressed, it hands what was shown and itself, which the focus goes back to.
    const onShow = vi.fn()
    const line = TrailLine({ steps: [found], shown, open: false, listId: 'steps', onToggle: () => {}, onShow })
    const button = find(line, 'button')
    if (!button) throw new Error('no button')
    const opener = {}
    ;(button.props.onClick as (event: { currentTarget: object }) => void)({ currentTarget: opener })
    expect(onShow).toHaveBeenCalledWith(shown.show, opener)
  })

  it('whose only step showed something is the summary and Open, with no chevron', () => {
    const html = renderToStaticMarkup(<Trail steps={[found]} shown={shownList(5)} live={false} />)
    expect(buttons(html)).toHaveLength(1)
    expect(html).not.toContain('aria-expanded')
    expect(html).toContain('Showed 5 emails')
    expect(html).toContain('aria-label="Open latest emails"')
    // An item shown with no list is opened by its app's name.
    const alone = renderToStaticMarkup(
      <Trail steps={[opened]} shown={shownList(0, 'mail', { what: null, open: { kind: 'mail', id: 'r1' } })} live={false} />,
    )
    expect(alone).toContain('aria-label="Open Mail"')
  })

  it('while the turn runs, lists each step that ended, with no button', () => {
    const html = renderToStaticMarkup(<Trail steps={[searched, unread]} shown={shownList(5)} live />)
    expect(html).not.toContain('<button')
    expect(html).not.toContain('hidden=""')
    expect(html).toContain('Searched the web: tide times')
    expect(html).toContain('tides.example.com: could not be read')
  })

  it('shows what the model wrote as text, never as markup', () => {
    const step: Step = { name: 'web_search', ok: true, line: 'Searched the web: <img src=x onerror=alert(1)> **b**' }
    const html = renderToStaticMarkup(<Trail steps={[step]} live />)
    expect(html).toContain('Searched the web: &lt;img src=x onerror=alert(1)&gt; **b**')
    expect(html).not.toContain('<img')
    expect(renderToStaticMarkup(<Trail steps={[step]} live={false} />)).not.toContain('<img')
  })
})

describe("reading a turn's steps", () => {
  afterEach(() => vi.unstubAllGlobals())

  it('reads a turn with no list of steps as having none', async () => {
    const turn = { user: 'Hi', user_attachments: [], parts: [], reply_attachments: [], jobs: [], stopped: null, ending: null }
    const turns = [
      { ...turn, turn_id: 'a' },
      { ...turn, turn_id: 'b', steps: null },
      { ...turn, turn_id: 'c', steps: [searched, unread] },
    ]
    vi.stubGlobal('fetch', async () => Response.json({ thread_id: 't', turns }))
    const read = await createApi('').thread('t')
    expect(read.turns.map((each) => each.steps)).toEqual([[], [], [searched, unread]])
  })
})
