import { isValidElement, type ReactElement, type ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Trail, TrailToggle } from '../src/components/Trail'
import { createApi } from '../src/core/api'
import type { Step } from '../src/core/types'

const searched: Step = { name: 'web_search', ok: true, line: 'Searched the web: tide times' }
const unread: Step = { name: 'web_fetch', ok: false, line: 'tides.example.com: could not be read' }
const opened: Step = { name: 'read_email', ok: true, line: 'Opened email 4' }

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

describe('the trail of a turn', () => {
  it('shows nothing for a turn with no step', () => {
    expect(renderToStaticMarkup(<Trail steps={[]} live={false} />)).toBe('')
    expect(renderToStaticMarkup(<Trail steps={[]} live />)).toBe('')
  })

  it('once ended, is one line closed by default: how many steps and what they were', () => {
    const html = renderToStaticMarkup(<Trail steps={[searched, unread, opened]} live={false} />)
    expect(html).toContain('<button type="button" aria-expanded="false"')
    expect(html).toContain(
      '3 steps · Searched the web: tide times, tides.example.com: could not be read, Opened email 4',
    )
    // the list is there for the button to name, and hidden until it is opened
    const controls = /aria-controls="([^"]+)"/.exec(html)?.[1]
    expect(html).toContain(`<ul id="${controls}" hidden=""`)
    expect(renderToStaticMarkup(<Trail steps={[opened]} live={false} />)).toContain('1 step · Opened email 4')
  })

  it('opens to the list of its steps, each with how it ended', () => {
    const html = renderToStaticMarkup(
      <TrailToggle steps={[searched, unread]} open listId="steps" onToggle={() => {}} />,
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
    const button = find(TrailToggle({ steps: [searched], open: false, listId: 'steps', onToggle }), 'button')
    if (!button) throw new Error('no button')
    expect(button.props['aria-expanded']).toBe(false)
    expect(button.props['aria-controls']).toBe('steps')
    const press = button.props.onClick as () => void
    press()
    expect(onToggle).toHaveBeenCalledOnce()
  })

  it('while the turn runs, lists each step that ended, with no button', () => {
    const html = renderToStaticMarkup(<Trail steps={[searched, unread]} live />)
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
