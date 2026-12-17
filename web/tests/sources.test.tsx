import { isValidElement, type ReactElement, type ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Markdown } from '../src/components/Markdown'
import { SourcePanelBody } from '../src/components/SourcePanel'
import { SourceTagRow, SourceTags } from '../src/components/Sources'
import { createApi } from '../src/core/api'
import {
  displayNumbers,
  moreLabel,
  sourceLabel,
  sourceOpen,
  splitMarkers,
  TAGS_NARROW,
  TAGS_WIDE,
  tagsFolded,
  tagsShown,
  withoutMarkers,
} from '../src/core/sources'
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
    expect(splitMarkers('Ends Jan 31 [S7] and more [S12, S3][S4]')).toEqual(['Ends Jan 31', [7], ' and more', [12, 3], [4]])
    expect(splitMarkers('Read loosely [S12, 3]')).toEqual(['Read loosely', [12, 3]])
    expect(splitMarkers('No marker here')).toEqual(['No marker here'])
  })

  it("moves the sentence's punctuation right after a marker, or a run of them, in front of it", () => {
    expect(splitMarkers('Ends Jan 31 [S7]. Notice [S12, S3][S4].')).toEqual(['Ends Jan 31.', [7], ' Notice.', [12, 3], [4]])
    expect(splitMarkers('First [S1], then [S2]; at last [S3]?! Done [S4]…')).toEqual([
      'First,',
      [1],
      ' then;',
      [2],
      ' at last?!',
      [3],
      ' Done…',
      [4],
    ])
    // Words that only begin with the punctuation: it still goes in front, with no words before it.
    expect(splitMarkers('[S1]. Next')).toEqual(['.', [1], ' Next'])
    // Anything else after a marker stays where it is.
    expect(splitMarkers('Open (see [S1]) now [S2] "quoted"')).toEqual(['Open (see', [1], ') now', [2], ' "quoted"'])
  })

  it('leaves a bare number in brackets as the text it is', () => {
    expect(splitMarkers('Step [2] of [1, 3], and [s4] or [ S5 ].')).toEqual(['Step [2] of [1, 3], and [s4] or [ S5 ].'])
    const html = draw('Item [2] and the roses [S12].', [email, file])
    expect(html).toContain('<p>Item [2] and the roses.<sup class="source-mark">')
    expect(withoutMarkers('Item [2] and the roses [S12].')).toBe('Item [2] and the roses.')
  })

  it("draws a source's marker as its number on the page, 1 and 2 for the model's 7 and 12, after the sentence's period", () => {
    const html = draw('You meet at 8:00 [S7]. The roses go by the fence [S12].', [email, file])
    expect(marks(html)).toEqual(['1', '2'])
    expect(html).toContain('<p>You meet at 8:00.<sup class="source-mark">')
    expect(html).toMatch(/>1<\/button><\/sup> The roses go by the fence\.<sup class="source-mark">/)
    expect(html).not.toContain('[S7]')
    expect(html).not.toContain('[S12]')
  })

  it('leaves out a number that names no source, and keeps the ones that do in the same marker', () => {
    const html = draw('Meet at 8:00 [S9]. Then the roses [S12, S9][S7].', [email, file])
    expect(marks(html)).toEqual(['2', '1'])
    expect(html).toContain('<p>Meet at 8:00. Then the roses.<sup')
    expect(html).not.toContain('9')
  })

  it('leaves out the marker of a source read and not cited: only cited ones are numbered', () => {
    const html = draw('Meet at 8:00 [S7]. The trail is open [S5]. The roses [S12].', [email, file, read])
    expect(marks(html)).toEqual(['1', '2'])
    expect(html).toContain('<p>Meet at 8:00.<sup class="source-mark">')
    expect(html).toContain('The trail is open. The roses.<sup')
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

  it("makes every marker a button that opens its source's panel, pressed while that panel is open", () => {
    const html = draw('A [S7]. B [S3]. C [S4].', [email, page, chat])
    expect(html).toContain(
      '<button type="button" aria-label="Source 1: Mark&#x27;s email" aria-pressed="false" class="source-mark-number cursor-pointer">1</button>',
    )
    expect(html).toContain('aria-label="Source 2: tides.example.com" aria-pressed="false"')
    expect(html).toContain('aria-label="Source 3: A chat from November 28" aria-pressed="false"')
    expect(html).not.toContain('<a ')
    expect(html).not.toContain('title=')

    const pressed = renderToStaticMarkup(<Markdown text="A [S7]. B [S3]." sources={[email, page]} pressed={3} />)
    expect(pressed).toContain('aria-label="Source 1: Mark&#x27;s email" aria-pressed="false"')
    expect(pressed).toContain('aria-label="Source 2: tides.example.com" aria-pressed="true"')
    // What a press on a marker opens is checked in the browser (e2e/sources.spec.ts).
  })

  it('never draws the passage read in the answer', () => {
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

describe("where a source's panel opens it", () => {
  it('opens an email in Mail and a memory, a person or a file in Knowledge, at that item', () => {
    expect(sourceOpen(email)).toEqual({
      label: 'Open in Mail',
      look: { app: 'mail', list: { tab: null }, open: { ref: email.ref, pos: null } },
    })
    for (const kind of ['memory', 'person', 'file'] as const) {
      const ref = { kind, id: `${kind}-1` }
      expect(sourceOpen({ ...file, kind, ref })).toEqual({
        label: 'Open in Knowledge',
        look: { app: 'knowledge', list: { tab: null }, open: { ref, pos: null } },
      })
    }
  })

  it('opens a web page at its address, only an http or https one, its host beside it', () => {
    expect(sourceOpen(page)).toEqual({ label: 'Open page', url: 'https://tides.example.com/bay', host: 'tides.example.com' })
    expect(sourceOpen({ ...page, url: 'HTTP://Docs.Example.org:8080/a?b' })).toEqual({
      label: 'Open page',
      url: 'HTTP://Docs.Example.org:8080/a?b',
      host: 'docs.example.org',
    })
    expect(sourceOpen({ ...page, url: 'javascript:alert(1)' })).toBeNull()
    expect(sourceOpen({ ...page, url: 'data:text/html,hi' })).toBeNull()
    expect(sourceOpen({ ...page, url: 'https://' })).toBeNull()
  })

  it('has no Open for a past chat or an item gone', () => {
    expect(sourceOpen(chat)).toBeNull()
    expect(sourceOpen({ ...email, ref: null })).toBeNull()
  })

  it('reads a cited source out by its number and name, one read and not cited by its name', () => {
    expect(sourceLabel(email, 1)).toBe("Source 1: Mark's email")
    expect(sourceLabel(read, undefined)).toBe('Read: trails.example.org')
  })
})

const noop = () => {}

/** `source`'s panel, drawn. */
const panel = (source: Source, inset = false) =>
  renderToStaticMarkup(<SourcePanelBody source={source} inset={inset} onClose={noop} onOpenLook={noop} />)

describe("a source's panel", () => {
  it('distinguishes a file passage cited in the answer from one only read', () => {
    const cited = panel({ ...file, text: 'Blue kit costs $37.' })
    const other = panel({ ...file, text: 'Old kit cost $42.', cited: false })
    expect(cited).toContain('Cited in this answer')
    expect(other).toContain('Splash read this passage but did not cite it in the answer.')
    expect(other).not.toContain('Cited in this answer')
    expect(other).toContain('Old kit cost $42.')
  })

  it("draws an email's: its icon and name as the title, its detail in strong ink, what Splash read, Open in Mail", () => {
    const html = panel({ ...email, text: 'Yes! 8:00?\n\nMap: https://maps.example.com/trailhead\n\nMark' })
    const title = html.indexOf('<h2')
    const detail = html.indexOf('Re: Hiking trip Saturday')
    const label = html.indexOf('What Splash read')
    const passage = html.indexOf('<blockquote')
    const open = html.indexOf('Open in Mail')
    expect([title, detail, label, passage, open].every((at, i, all) => at > 0 && (i === 0 || at > all[i - 1]))).toBe(true)
    expect(html).toContain('<h2 class="min-w-0 flex-1 font-display text-title wrap-anywhere">Mark&#x27;s email</h2>')
    expect(html).toContain('<button type="button" aria-label="Close"')
    expect(html).toContain('<p class="wrap-anywhere text-message font-semibold">Re: Hiking trip Saturday</p>')
    // The passage is text, its line breaks kept, its address no link.
    expect(html).toContain('whitespace-pre-line wrap-anywhere">Yes! 8:00?\n\nMap: https://maps.example.com/trailhead\n\nMark</blockquote>')
    expect(html).not.toContain('<a ')
    expect(html).toMatch(/<button type="button" class="[^"]*bg-tint[^"]*self-start">Open in Mail<svg/)
  })

  it("draws a file's, a memory's and a person's detail muted, and Open in Knowledge", () => {
    for (const source of [
      { ...file, detail: 'Added November 18' },
      { ...file, kind: 'memory' as const, name: 'Saved memory', detail: null, ref: { kind: 'memory' as const, id: 'memory-4' } },
      { ...file, kind: 'person' as const, name: 'Mark Chen', detail: 'Your friend', ref: { kind: 'person' as const, id: 'person-2' } },
    ]) {
      const html = panel(source)
      expect(html).toContain(`>${source.name}</h2>`)
      if (source.detail) expect(html).toContain(`<p class="wrap-anywhere text-meta text-ink-muted">${source.detail}</p>`)
      else expect(html).not.toContain('<p ')
      expect(html).toContain('What Splash read')
      expect(html).toContain('>Open in Knowledge<svg')
    }
  })

  it("draws a web page's: its title in strong ink, Open page to its address in a new tab, its host beside it", () => {
    const html = panel(page)
    expect(html).toContain('<p class="wrap-anywhere text-message font-semibold">Tide times for the bay</p>')
    expect(html).toMatch(
      /<a href="https:\/\/tides\.example\.com\/bay" target="_blank" rel="noopener noreferrer" class="[^"]*">Open page<svg[\s\S]*?<\/a><span class="min-w-0 text-meta text-ink-muted wrap-anywhere">tides\.example\.com<\/span>/,
    )
    expect(panel({ ...page, url: 'javascript:alert(1)' })).not.toContain('Open page')
  })

  it("draws a past chat's with no Open", () => {
    const html = panel(chat)
    expect(html).toContain('>A chat from November 28</h2>')
    expect(html).toContain('You: the hike is on Saturday')
    expect(html).not.toContain('Open')
  })

  it('draws no "What Splash read" when the turn kept no passage', () => {
    for (const text of ['', '  \n', undefined as unknown as string]) {
      const html = panel({ ...email, text })
      expect(html).not.toContain('What Splash read')
      expect(html).not.toContain('<blockquote')
      expect(html).toContain('Re: Hiking trip Saturday')
      expect(html).toContain('Open in Mail')
    }
  })

  it('draws the passage as text, never as HTML', () => {
    const html = panel({ ...email, text: '<b>bold</b> <a href="https://evil.example.com">link</a> <script>x()</script>' })
    expect(html).toContain('&lt;b&gt;bold&lt;/b&gt; &lt;a href=&quot;https://evil.example.com&quot;&gt;link&lt;/a&gt; &lt;script&gt;')
    expect(html).not.toContain('<b>')
    expect(html).not.toContain('<script>')
  })

  it('keeps the blocks under the title clear of the close button in the sheet', () => {
    expect(panel(page, true)).toContain('<p class="wrap-anywhere text-message font-semibold pr-3">')
    expect(panel(page, false)).not.toContain('pr-3')
  })

  it('opens the item in the island from Open, and closes from Close', () => {
    const onOpenLook = vi.fn()
    const onClose = vi.fn()
    const tree = expand(<SourcePanelBody source={file} onClose={onClose} onOpenLook={onOpenLook} />)
    const [close, open] = all(tree, 'button')
    ;(open.props.onClick as () => void)()
    expect(onOpenLook).toHaveBeenCalledWith({ app: 'knowledge', list: { tab: null }, open: { ref: file.ref, pos: null } })
    ;(close.props.onClick as () => void)()
    expect(onClose).toHaveBeenCalledOnce()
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

  it('numbers the tags 1, 2, … and names each: every one a button, in the order number, icon, name', () => {
    const html = renderToStaticMarkup(<SourceTagRow sources={[email, file, page, chat]} open />)
    expect(html).toContain('<span aria-hidden="true" class="flex h-7 shrink-0 items-center text-meta text-ink-muted">Sources</span><ul aria-label="Sources"')
    expect(html).toContain(
      '<button type="button" aria-label="Source 1: Mark&#x27;s email" aria-pressed="false" class="source-tag cursor-pointer"><span class="text-mark text-ink-muted tabular-nums">1</span><span class="flex shrink-0 text-ink-muted [&amp;&gt;svg]:size-3.5"><svg',
    )
    expect(html).toContain('</svg></span><span class="min-w-0 truncate">Mark&#x27;s email</span></button>')
    // A web page and a past chat open their panel too: no link, no plain text, no title.
    expect(html).toContain('aria-label="Source 3: tides.example.com" aria-pressed="false" class="source-tag cursor-pointer"')
    expect(html).toContain('aria-label="Source 4: A chat from November 28" aria-pressed="false" class="source-tag cursor-pointer"')
    expect(html.match(/aria-pressed/g)).toHaveLength(4)
    expect(html).not.toContain('<a ')
    expect(html).not.toContain('title=')
  })

  it('draws a source read and not cited after the cited ones, quieter and with no number', () => {
    const html = renderToStaticMarkup(<SourceTags sources={[email, read]} />)
    expect(html).toContain('>Sources</span><ul aria-label="Sources"')
    expect(html).toContain(
      '<button type="button" aria-label="Read: trails.example.org" aria-pressed="false" class="source-tag source-tag-read cursor-pointer"><span class="flex shrink-0',
    )
    expect(html.match(/tabular-nums">(\d+)</g)).toEqual(['tabular-nums">1<'])
  })

  it('labels the row "Read" when the answer cites none of what it read', () => {
    const html = renderToStaticMarkup(<SourceTags sources={[read, { ...file, cited: false }]} />)
    expect(html).toContain('>Read</span><ul aria-label="Read"')
    expect(html).not.toContain('tabular-nums')
    expect(html).toContain('aria-label="Read: Garden plan.md" aria-pressed="false" class="source-tag source-tag-read cursor-pointer"')
  })

  it('draws the tag of the source whose panel is open pressed, and only it', () => {
    const html = renderToStaticMarkup(<SourceTags sources={[email, file, read]} pressed={12} />)
    expect(html.match(/aria-pressed="true"/g)).toHaveLength(1)
    expect(html).toContain('aria-label="Source 2: Garden plan.md" aria-pressed="true"')
    const uncited = renderToStaticMarkup(<SourceTags sources={[email, read]} pressed={5} />)
    expect(uncited).toContain('aria-label="Read: trails.example.org" aria-pressed="true"')
  })

  it('shows at most three tags from the wide switch up and two under it, the rest behind "+N", which opens them in place and folds them again', () => {
    const many = [email, file, { ...read, n: 20 }, { ...read, n: 21 }, { ...read, n: 22 }, { ...read, n: 23 }]
    expect([TAGS_WIDE, TAGS_NARROW]).toEqual([3, 2])
    expect(tagsFolded(many, TAGS_WIDE)).toBe(3)
    expect(tagsFolded(many, TAGS_NARROW)).toBe(4)
    expect(tagsShown(many, false).map((s) => s.n)).toEqual([7, 12, 20])
    expect(tagsShown(many, true)).toEqual(many)
    expect(tagsFolded([email, file], TAGS_NARROW)).toBe(0)
    expect(moreLabel(3)).toBe('3 more sources')
    expect(moreLabel(1)).toBe('1 more source')

    // Folded, on one line: three tags, the third hidden under the switch, then a "+N" for each width.
    const closed = renderToStaticMarkup(<SourceTagRow sources={many} open={false} />)
    expect(closed).toContain('<ul aria-label="Sources" class="flex min-w-0 gap-x-1.5 flex-nowrap">')
    expect(closed.match(/<li /g)).toHaveLength(5)
    expect(closed.match(/<li class="flex min-w-0">/g)).toHaveLength(2)
    expect(closed).toContain('<li class="flex min-w-0 max-wide:hidden"><button type="button" aria-label="Read: trails.example.org"')
    expect(closed).toContain(
      '<li class="flex shrink-0 wide:hidden"><button type="button" aria-expanded="false" aria-label="4 more sources" class="source-tag source-tag-read cursor-pointer">+4</button></li>',
    )
    expect(closed).toContain(
      '<li class="flex shrink-0 max-wide:hidden"><button type="button" aria-expanded="false" aria-label="3 more sources" class="source-tag source-tag-read cursor-pointer">+3</button></li>',
    )
    // Opened: every tag at every width, and the row may wrap; each "+N" reads "Fewer".
    const opened = renderToStaticMarkup(<SourceTagRow sources={many} open />)
    expect(opened).toContain('<ul aria-label="Sources" class="flex min-w-0 gap-x-1.5 flex-wrap gap-y-chip-gap">')
    expect(opened.match(/<li class="flex min-w-0">/g)).toHaveLength(6)
    expect(opened).not.toContain('flex min-w-0 max-wide:hidden')
    expect(
      opened.match(/<button type="button" aria-expanded="true" class="source-tag source-tag-read cursor-pointer">Fewer<\/button>/g),
    ).toHaveLength(2)
    // two or fewer: no fold
    expect(renderToStaticMarkup(<SourceTags sources={[email, read]} />)).not.toContain('aria-expanded')
    // three: all three from the switch up, two and "+1" under it
    const three = renderToStaticMarkup(<SourceTags sources={[email, file, read]} />)
    expect(three.match(/<li /g)).toHaveLength(4)
    expect(three).toContain('<li class="flex shrink-0 wide:hidden"><button type="button" aria-expanded="false" aria-label="1 more source"')
    expect(three).not.toContain('flex shrink-0 max-wide:hidden')
    // the tags start folded
    expect(renderToStaticMarkup(<SourceTags sources={many} />)).toContain('>+3</button>')

    const onMore = vi.fn()
    for (const more of all(expand(<SourceTagRow sources={many} open={false} onMore={onMore} />), 'button').slice(-2)) {
      ;(more.props.onClick as () => void)()
    }
    expect(onMore).toHaveBeenCalledTimes(2)
  })

  it('never folds a cited tag away before one read and not cited', () => {
    const cited = [7, 8, 9].map((n) => ({ ...email, n }))
    const shown = tagsShown([...cited, { ...read, n: 30 }, { ...read, n: 31 }], false)
    expect(shown.map((s) => [s.n, s.cited])).toEqual([
      [7, true],
      [8, true],
      [9, true],
    ])
  })

  it("opens a tag's source in its panel, cited or not, handing over the tag pressed", () => {
    const onSource = vi.fn()
    const tree = expand(<SourceTagRow sources={[email, page, read]} open={false} onSource={onSource} />)
    const tag = {} as HTMLElement
    const sourceTags = all(tree, 'button').filter((each) => 'aria-pressed' in each.props)
    expect(sourceTags).toHaveLength(3)
    for (const [button, source] of sourceTags.map((each, i) => [each, [email, page, read][i]] as const)) {
      ;(button.props.onClick as (event: { currentTarget: HTMLElement }) => void)({ currentTarget: tag })
      expect(onSource).toHaveBeenLastCalledWith(source, tag)
    }
    expect(onSource).toHaveBeenCalledTimes(3)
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


describe('Verified search results', () => {
  it('renders provider excerpts as plain text with the original source number and panel state', () => {
    const result = {
      ...page,
      search_result: true,
      detail: '<b>Low tide</b>',
      text: '<b>Low tide</b> — [S42] ![image](https://example.org) <img src=x>',
    }
    const html = renderToStaticMarkup(<SourceTags sources={[result]} pressed={3} />)
    expect(html).toContain('Web search results')
    expect(html).toContain('aria-pressed="true"')
    expect(html).toContain('tides.example.com')
    expect(html.match(/&lt;b&gt;Low tide/g)).toHaveLength(1)
    expect(html).toContain('[S42] ![image]')
    expect(html).toContain('&lt;img src=x&gt;')
    expect(html).not.toMatch(/<img|<a |<sup/)
  })

  it('keeps ordinary answers, uncited reads and non-web sources on the existing source tags', () => {
    for (const source of [page, { ...read, search_result: true }, { ...file, search_result: true }]) {
      const html = renderToStaticMarkup(<SourceTags sources={[source]} />)
      expect(html).not.toContain('Web search results')
      expect(html).not.toContain(source.text)
    }
  })
})
