import { useMemo } from 'react'
import ReactMarkdown, { type Components, type Options } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { citedOf, displayNumbers, splitMarkers, withoutBegunMarker } from '../core/sources'
import type { Source } from '../core/types'
import { SourceMark } from './Sources'
import { type OpenSource, SourcesContext } from './sourcesContext'

/** A node of the Markdown tree, as far as the markers need it. */
interface TreeNode {
  type: string
  value?: string
  children?: TreeNode[]
  data?: { hName: string; hProperties: Record<string, number> }
}

/**
 * Each marker in the words of the text (`[Sn]`, `[Sn, Sm]`, with the spaces before it) becomes
 * one `<sup data-source={n}>` per number, which `SourceMark` draws or leaves out. Code (a
 * word or a block) is no words of the text, and a link's text is left as it is.
 */
function marked(node: TreeNode): void {
  if (!node.children || node.type === 'link' || node.type === 'linkReference') return
  node.children = node.children.flatMap((child): TreeNode[] => {
    if (child.type !== 'text') {
      marked(child)
      return [child]
    }
    return splitMarkers(child.value ?? '').flatMap((piece): TreeNode[] =>
      typeof piece === 'string'
        ? [{ type: 'text', value: piece }]
        : piece.map((n) => ({ type: 'sourceMark', data: { hName: 'sup', hProperties: { dataSource: n } } })),
    )
  })
}

const sourceMarks = () => marked

/*
 * The answer can quote mail and web pages, so it is rendered as Markdown only: raw HTML in
 * the text stays text (no rehype-raw), no image is ever loaded (its alt text shows as
 * plain text), and a link opens in a new tab and shows its real target as its title.
 * react-markdown's default URL filter also drops `javascript:` and similar targets.
 * remark-gfm adds what chat models write beyond plain Markdown: tables, struck-out text,
 * bare links. An answer (drawn with what its turn read) has its markers found too.
 */
const plugins: Options['remarkPlugins'] = [remarkGfm]
const pluginsWithMarks: Options['remarkPlugins'] = [remarkGfm, sourceMarks]

const components: Components = {
  img: ({ alt }) => (alt ? <span>{alt}</span> : null),
  // An email address stays plain text: answers about mail are full of them, and a link
  // there would only open another mail program.
  a: ({ href, children }) =>
    href?.startsWith('mailto:') ? (
      <>{children}</>
    ) : (
      <a href={href} title={href} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    ),
  table: ({ children }) => (
    <div className="table-box">
      <table>{children}</table>
    </div>
  ),
  // A marker's <sup> is drawn by SourceMark; a footnote's reference stays as Markdown makes it.
  sup: ({ node, children }) => {
    const n = node?.properties.dataSource
    return typeof n === 'number' ? <SourceMark n={n} /> : <sup>{children}</sup>
  },
}

interface Props {
  text: string
  /** Still being written: shows the caret after the last words. */
  live?: boolean
  /**
   * What the turn read for the answer, for the markers in its text: a marker of a source it
   * cites is that source's number, small and raised, any other is left out (all of them
   * while there are none yet). Without it, the text is drawn as it is written.
   */
  sources?: readonly Source[]
  /** The model's number of the source whose panel is open: its marker is drawn pressed. */
  pressed?: number | null
  /** Opens a source's panel. */
  onSource?: OpenSource
}

export function Markdown({ text, live = false, sources, pressed = null, onSource }: Props) {
  const marks = useMemo(
    () =>
      sources === undefined ? null : { display: displayNumbers(sources), cited: citedOf(sources), pressed, onSource },
    [sources, pressed, onSource],
  )
  // A marker still being written at the end is not shown as text for a moment.
  const shown = marks !== null && live ? withoutBegunMarker(text) : text
  return (
    <div className={live ? 'answer answer-live' : 'answer'}>
      <SourcesContext value={marks}>
        <ReactMarkdown remarkPlugins={marks === null ? plugins : pluginsWithMarks} components={components}>
          {shown}
        </ReactMarkdown>
      </SourcesContext>
    </div>
  )
}
