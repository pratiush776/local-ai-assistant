import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'

/*
 * The answer can quote mail and web pages, so it is rendered as Markdown only: raw HTML in
 * the text stays text (no rehype-raw), no image is ever loaded (its alt text shows as
 * plain text), and a link opens in a new tab and shows its real target as its title.
 * react-markdown's default URL filter also drops `javascript:` and similar targets.
 * remark-gfm adds what chat models write beyond plain Markdown: tables, struck-out text,
 * bare links.
 */
const plugins = [remarkGfm]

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
}

interface Props {
  text: string
  /** Still being written: shows the caret after the last words. */
  live?: boolean
}

export function Markdown({ text, live = false }: Props) {
  return (
    <div className={live ? 'answer answer-live' : 'answer'}>
      <ReactMarkdown remarkPlugins={plugins} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  )
}
