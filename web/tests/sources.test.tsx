import { isValidElement, type ReactElement, type ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Markdown } from '../src/components/Markdown'
import { SourceTagRow, SourceTags } from '../src/components/Sources'
import { createApi } from '../src/core/api'
import { displayNumbers, sourceTarget, splitMarkers, tagsFolded, tagsShown, withoutMarkers } from '../src/core/sources'
import { applyEvent, startTurn } from '../src/core/turn'
import type { Source, TurnEvent } from '../src/core/types'

/** Mark's email, which the model numbered 7. */
const email: Source = {
  n: 7,
  kind: 'mail',
  name: "Mark's email",
  detail: 'Re: Hiking trip Saturday',
  text: 'Yes! How about 8:00 at the island trailhead?',
  ref: { kind: 'mail', id: '18c204a9b7e01d55' },
  url: null,
  cited: true,
}

/** The garden plan, which the model numbered 12. */
const file: Source = {
  n: 12,
  kind: 'file',
  name: 'Garden plan.md',
  detail: null,
  text: 'The roses go in the sunny bed by the fence.',
  ref: { kind: 'file', id: 'file-garden' },
  url: null,
  cited: true,
}

const page: Source = {
  n: 3,
  kind: 'web',
  name: 'tides.example.com',
  detail: 'Tide times for the bay',
  text: 'High tide at 6:12.',
  ref: null,
  url: 'https://tides.example.com/bay',
  cited: true,
}

const chat: Source = {
  n: 4,
  kind: 'chat',
  name: 'A chat from November 28',
  detail: null,
  text: 'You: the hike is on Saturday',
  ref: null,
  url: null,
  cited: true,
}

/** A page the turn read and the answer does not cite, which the model numbered 5. */
const read: Source = {
  n: 5,
  kind: 'web',
  name: 'trails.example.org',
  detail: 'Island trail conditions',
  text: 'The island trail is open.',
  ref: null,
  url: 'https://trails.example.org/island',
  cited: false,
}

const draw =(text: string, sources?: Source[], live = false) =>
  renderToStaticMarkup(<Markdown text={text} sources={sources} live={live} />)

/** The marks drawn in `html`: each one's number as shown. */
const marks = (html: string) => [...html.matchAll(/<sup class="source-mark">[\s\S]*?>(\d+)<\/[\s\S]*?<\/sup>/g)].map((m) => m[1])

describe('the markers in an answer', () => {
  it('cuts the text at each marker, its spaces going with it', () => {
    expect(splitMarkers('Ends Jan 31 [S7]. Notice [S12, S3][S4].')).toEqual(['Ends Jan 31', [7], '. Notice', [12, 3], [4], '.'])
    expect(splitMarkers('Read loosely [S12, 3].')).toEqual(['Read loosely', [12, 3], '.'])
    expect(splitMarkers('No marker here')).toEqual(['No marker here'])
  })

  it('leaves a bare number in brackets as the text it is', () => {
    expect(splitMarkers('Step [2] of [1, 3], and [s4] or [ S5 ].')).toEqual(['Step [2] of [1, 3], and [s4] or [ S5 ].'])
    const html = draw('Item [2] and the roses [S12].', [email, file])
    expect(html).toContain('<p>Item [2] and the roses<sup class="source-mark">')
    expect(withoutMarkers('Item [2] and the roses [S12].')).toBe('Item [2] and the roses.')
  })

  it("draws a source's marker as its number on the page, 1 and 2 for the model's 7 and 12", () => {
    const html = draw('You meet at 8:00 [S7]. The roses go by the fence [S12].', [email, file])
    expect(marks(html)).toEqual(['1', '2'])
    expect(html).toContain('You meet at 8:00<sup class="source-mark">')
    expect(html).not.toContain('[S7]')
    expect(html).not.toContain('[S12]')
  })

  it('leaves out a number that names no source, and keeps the ones that do in the same marker', () => {
    const html = draw('Meet at 8:00 [S9]. Then the roses [S12, S9][S7].', [email, file])
    expect(marks(html)).toEqual(['2', '1'])
    expect(html).toContain('<p>Meet at 8:00. Then the roses<sup')
    expect(html).not.toContain('9')
  })

  it('leaves out the marker of a source read and not cited: only cited ones are numbered', () => {
    const html = draw('Meet at 8:00 [S7]. The trail is open [S5]. The roses [S12].', [email, file, read])
    expect(marks(html)).toEqual(['1', '2'])
    expect(html).toContain('<p>Meet at 8:00<sup class="source-mark">')
    expect(html).toContain('The trail is open. The roses<sup')
    expect(html).not.toContain('S5')
    expect(draw('The trail is open [S5].', [read])).toBe('<div class="answer"><p>The trail is open.</p></div>')
    expect(displayNumbers([email, read, file])).toEqual(
      new Map([
        [7, 1],
        [12, 2],
      ]),
    )
  })

  it('hides every marker while there are no sources yet, and one still being written at the end', () => {
    expect(draw('Meet at 8:00 [S7]. The roses [S12, S3].', [])).toBe('<div class="answer"><p>Meet at 8:00. The roses.</p></div>')
    for (const begun of ['[S', '[S7', '[S7,', '[S7, S', '[S7, 1']) {
      expect(draw(`Meet at 8:00 ${begun}`, [], true)).toBe('<div class="answer answer-live"><p>Meet at 8:00</p></div>')
    }
    expect(draw('Meet at 8:00 [', [], true)).toBe('<div class="answer answer-live"><p>Meet at 8:00 [</p></div>')
    expect(draw('Meet at 8:00 [7', [], true)).toBe('<div class="answer answer-live"><p>Meet at 8:00 [7</p></div>')
  })

  it('leaves code, links, task lists and footnote-looking text as Markdown has them', () => {
    const html = draw(
      'Run `ls [S7]` and see [the map [S7]](https://maps.example.com) or [S7](https://x.example.com).\n\n- [ ] pack [S7]\n\n```\narr[S7] = 1\n```\n\nNote [^1] here.',
      [email],
    )
    expect(html).toContain('<code>ls [S7]</code>')
    expect(html).toContain('>the map [S7]</a>')
    expect(html).toContain('<a href="https://x.example.com" title="https://x.example.com" target="_blank" rel="noopener noreferrer">S7</a>')
    expect(html).toContain('<input type="checkbox" disabled=""/> pack<sup class="source-mark">')
    expect(html).toContain('<pre><code>arr[S7] = 1\n</code></pre>')
    expect(html).toContain('Note [^1] here.')
  })

  it("keeps a footnote's reference as Markdown makes it, with or without sources", () => {
    for (const sources of [undefined, [email]]) {
      expect(draw('Note[^1] [S7].\n\n[^1]: The trailhead map.', sources)).toContain('<p>Note<sup><a href="#user-content-fn-1"')
    }
  })

  it('draws the text as written when it is given no sources at all (a job says its words)', () => {
    expect(draw('Your picture [S1] is ready.')).toBe('<div class="answer"><p>Your picture [S1] is ready.</p></div>')
  })

  it('keeps a <sup> written in the text as text', () => {
    expect(draw('x<sup>2</sup> [S7]', [email])).toContain('x&lt;sup&gt;2&lt;/sup&gt;')
  })

  it('makes a marker act as its tag: a button, a link to the page, or plain text', () => {
    const html = draw('A [S7]. B [S3]. C [S4].', [email, page, chat])
    expect(html).toContain('<button type="button" title="Re: Hiking trip Saturday" aria-label="Source 1: Mark&#x27;s email"')
    expect(html).toContain(
      '<a href="https://tides.example.com/bay" title="https://tides.example.com/bay" target="_blank" rel="noopener noreferrer" aria-label="Source 2: tides.example.com"',
    )
    expect(html).toContain('<span title="A chat from November 28" class="source-mark-number">3</span>')
  })

  it('never draws the passage read', () => {
    const html = draw('A [S7].', [{ ...email, text: '<b>bold</b> secret passage' }])
    expect(html).not.toContain('secret passage')
  })
})

describe('copying an answer with markers', () => {
  it('takes every marker out, its spaces with it', () => {
    expect(withoutMarkers('Meet at 8:00 [S7]. The roses [S12, S3][S4].')).toBe('Meet at 8:00. The roses.')
  })

  it('keeps code spans, code blocks and link text as they are', () => {
    const text = 'Run `ls [S7]` now [S7].\n\n```\narr[S7] = 1\n```\n\nSee [S7](https://x.example.com) and - [ ] task [S2]'
    expect(withoutMarkers(text)).toBe(
      'Run `ls [S7]` now.\n\n```\narr[S7] = 1\n```\n\nSee [S7](https://x.example.com) and - [ ] task',
    )
  })
})

describe('where a source opens', () => {
  it('opens an email in Mail and a memory, a person or a file in Knowledge, at that item', () => {
    expect(sourceTarget(email)).toEqual({ look: { app: 'mail', list: { tab: null }, open: { ref: email.ref, pos: null } } })
    for (const kind of ['memory', 'person', 'file'] as const) {
      const ref = { kind, id: `${kind}-1` }
      expect(sourceTarget({ ...file, kind, ref })).toEqual({ look: { app: 'knowledge', list: { tab: null }, open: { ref, pos: null } } })
    }
  })

  it('opens a web page at its address, only an http or https one', () => {
    expect(sourceTarget(page)).toEqual({ url: 'https://tides.example.com/bay' })
    expect(sourceTarget({ ...page, url: 'javascript:alert(1)' })).toBeNull()
    expect(sourceTarget({ ...page, url: 'data:text/html,hi' })).toBeNull()
  })

  it('opens nothing for a past chat or an item gone', () => {
    expect(sourceTarget(chat)).toBeNull()
    expect(sourceTarget({ ...email, ref: null })).toBeNull()
  })
})

/** `element` with each component in it drawn, down to the page's own elements. */
function expand(node: ReactNode): ReactNode {
  if (Array.isArray(node)) return node.map(expand)
  if (!isValidElement<{ children?: ReactNode }>(node)) return node
  if (typeof node.type === 'function') return expand((node.type as (props: object) => ReactNode)(node.props))
  return { ...node, props: { ...node.props, children: expand(node.props.children) } } as ReactElement
}

/** Every element of `tree` of the type `type`. */
function all(tree: ReactNode, type: string): ReactElement<Record<string, unknown>>[] {
  if (Array.isArray(tree)) return tree.flatMap((each) => all(each, type))
  if (!isValidElement<{ children?: ReactNode }>(tree)) return []
  const own = tree.type === type ? [tree as ReactElement<Record<string, unknown>>] : []
  return [...own, ...all(tree.props.children, type)]
}

describe('the source tags under an answer', () => {
  it('draws nothing with no source', () => {
    expect(renderToStaticMarkup(<SourceTags sources={[]} />)).toBe('')
  })

  it('numbers the tags 1, 2, … and names each, its detail as its title', () => {
    const html = renderToStaticMarkup(<SourceTags sources={[email, file, page, chat]} />)
    expect(html).toContain('<span aria-hidden="true" class="flex min-h-11 shrink-0 items-center text-meta text-ink-muted">Sources</span><ul aria-label="Sources"')
    expect(html.match(/<li /g)).toHaveLength(4)
    expect(html).toContain('<button type="button" title="Re: Hiking trip Saturday" aria-label="Source 1: Mark&#x27;s email" class="source-tag cursor-pointer">')
    // No detail: no title.
    expect(html).toContain('<button type="button" aria-label="Source 2: Garden plan.md" class="source-tag cursor-pointer">')
    expect(html).toContain(
      '<a href="https://tides.example.com/bay" title="https://tides.example.com/bay" target="_blank" rel="noopener noreferrer" aria-label="Source 3: tides.example.com" class="source-tag">',
    )
    // A past chat is named, not pressed.
    expect(html).toContain('<span class="source-tag"><span class="text-meta text-ink-muted tabular-nums">4</span>')
    expect(html.match(/<button/g)).toHaveLength(2)
  })

  it('draws a source read and not cited after the cited ones, quieter and with no number', () => {
    const html = renderToStaticMarkup(<SourceTags sources={[email, read]} />)
    expect(html).toContain('>Sources</span><ul aria-label="Sources"')
    expect(html).toContain(
      '<a href="https://trails.example.org/island" title="https://trails.example.org/island" target="_blank" rel="noopener noreferrer" aria-label="Read: trails.example.org" class="source-tag source-tag-read"><span class="flex shrink-0 text-ink-muted">',
    )
    expect(html.match(/tabular-nums">(\d+)</g)).toEqual(['tabular-nums">1<'])
  })

  it('labels the row "Read" when the answer cites none of what it read', () => {
    const html = renderToStaticMarkup(<SourceTags sources={[read, { ...file, cited: false }]} />)
    expect(html).toContain('>Read</span><ul aria-label="Read"')
    expect(html).not.toContain('tabular-nums')
    expect(html).toContain('aria-label="Read: Garden plan.md" class="source-tag source-tag-read cursor-pointer"')
  })

  it('shows at most four tags, the rest behind "+N more", which opens them in place and folds them again', () => {
    const many = [email, file, { ...read, n: 20 }, { ...read, n: 21 }, { ...read, n: 22 }, { ...read, n: 23 }]
    expect(tagsFolded(many)).toBe(2)
    expect(tagsShown(many, false).map((s) => s.n)).toEqual([7, 12, 20, 21])
    expect(tagsShown(many, true)).toEqual(many)
    expect(tagsFolded([email, file, read, chat])).toBe(0)

    const closed = renderToStaticMarkup(<SourceTagRow sources={many} open={false} />)
    expect(closed.match(/<li /g)).toHaveLength(5)
    expect(closed).toContain('<button type="button" aria-expanded="false" class="source-tag source-tag-read cursor-pointer">+2 more</button>')
    const opened = renderToStaticMarkup(<SourceTagRow sources={many} open />)
    expect(opened.match(/<li /g)).toHaveLength(7)
    expect(opened).toContain('<button type="button" aria-expanded="true" class="source-tag source-tag-read cursor-pointer">Fewer</button>')
    // four or fewer: no fold
    expect(renderToStaticMarkup(<SourceTags sources={[email, file, read, chat]} />)).not.toContain('aria-expanded')
    // the tags start folded
    expect(renderToStaticMarkup(<SourceTags sources={many} />)).toContain('+2 more')

    const onMore = vi.fn()
    const [more] = all(expand(<SourceTagRow sources={many} open={false} onMore={onMore} />), 'button').slice(-1)
    ;(more.props.onClick as () => void)()
    expect(onMore).toHaveBeenCalledOnce()
  })

  it('never folds a cited tag away before one read and not cited', () => {
    const cited = [7, 8, 9].map((n) => ({ ...email, n }))
    const shown = tagsShown([...cited, { ...read, n: 30 }, { ...read, n: 31 }], false)
    expect(shown.map((s) => [s.n, s.cited])).toEqual([
      [7, true],
      [8, true],
      [9, true],
      [30, false],
    ])
  })

  it("opens a tag's item in the island, handing over the tag pressed", () => {
    const onOpen = vi.fn()
    const tree = expand(<SourceTagRow sources={[email, file]} open={false} onOpen={onOpen} />)
    const [first, second] = all(tree, 'button')
    const tag = {} as HTMLElement
    ;(first.props.onClick as (event: { currentTarget: HTMLElement }) => void)({ currentTarget: tag })
    expect(onOpen).toHaveBeenLastCalledWith({ app: 'mail', list: { tab: null }, open: { ref: email.ref, pos: null } }, tag)
    ;(second.props.onClick as (event: { currentTarget: HTMLElement }) => void)({ currentTarget: tag })
    expect(onOpen).toHaveBeenLastCalledWith({ app: 'knowledge', list: { tab: null }, open: { ref: file.ref, pos: null } }, tag)
  })
})

describe("a turn's sources", () => {
  afterEach(() => vi.unstubAllGlobals())

  it('has none while it is written, then the ones its `sources` event sent', () => {
    let turn = startTurn('Plans?')
    turn = applyEvent(turn, { id: 1, event: 'delta', data: { text: 'Meet at 8:00 [S7].' } })
    expect(turn.sources).toEqual([])
    const event: TurnEvent = { id: 2, event: 'sources', data: { sources: [email, read] } }
    turn = applyEvent(turn, event)
    expect(turn.sources).toEqual([email, read])
    turn = applyEvent(turn, { id: 3, event: 'done', data: { stopped: null } })
    expect(turn.sources).toEqual([email, read])
    expect(turn.parts).toEqual([{ type: 'text', text: 'Meet at 8:00 [S7].' }])
  })

  it('reads a turn with no list of sources as having none', async () => {
    const turn = { user: 'Hi', user_attachments: [], parts: [], reply_attachments: [], jobs: [], steps: [], stopped: null, ending: null }
    const turns = [
      { ...turn, turn_id: 'a' },
      { ...turn, turn_id: 'b', sources: null },
      { ...turn, turn_id: 'c', sources: [email, page] },
    ]
    vi.stubGlobal('fetch', async () => Response.json({ thread_id: 't', turns }))
    const read = await createApi('').thread('t')
    expect(read.turns.map((each) => each.sources)).toEqual([[], [], [email, page]])
  })
})
