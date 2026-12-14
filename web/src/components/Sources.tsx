import { useContext, type ReactNode } from 'react'
import { sourceTarget } from '../core/sources'
import type { Source } from '../core/types'
import { SourceIcon } from './Icons'
import { type OpenLook, SourcesContext } from './sourcesContext'

/**
 * One source as a control: a button that opens it in the chat's island, a link to its web
 * page in a new tab (its address as its title), or, with neither, plain text.
 */
function SourceControl({
  source,
  label,
  title,
  className,
  onOpen,
  children,
}: {
  source: Source
  label: string
  title: string | undefined
  className: string
  onOpen?: OpenLook
  children: ReactNode
}) {
  const target = sourceTarget(source)
  if (target !== null && 'url' in target) {
    return (
      <a href={target.url} title={target.url} target="_blank" rel="noopener noreferrer" aria-label={label} className={className}>
        {children}
      </a>
    )
  }
  if (target !== null) {
    return (
      <button
        type="button"
        title={title}
        aria-label={label}
        onClick={onOpen && ((event) => onOpen(target.look, event.currentTarget))}
        className={`${className} cursor-pointer`}
      >
        {children}
      </button>
    )
  }
  return (
    <span title={title} className={className}>
      {children}
    </span>
  )
}

/** How a source is read out: its number and its name. */
const labelOf = (number: number, source: Source) => `Source ${number}: ${source.name}`

/**
 * A marker of the answer's text, by the model's number `n`: the page's number of its
 * source, small and raised, which acts as its tag does. A number that names none of the
 * answer's sources, and any marker while there are none yet, is not drawn.
 */
export function SourceMark({ n }: { n: number }) {
  const marked = useContext(SourcesContext)
  const number = marked?.display.get(n)
  if (marked === null || number === undefined) return null
  const source = marked.sources[number - 1]
  return (
    <sup className="source-mark">
      <SourceControl
        source={source}
        label={labelOf(number, source)}
        title={source.detail ?? source.name}
        className="source-mark-number"
        onOpen={marked.onOpen}
      >
        {number}
      </SourceControl>
    </sup>
  )
}

/**
 * The tags under a finished answer, one per source it used, numbered 1, 2, … in order: the
 * number, the kind's icon and the name, all of one shape. They wrap, and at a narrow width
 * stack. With no source there is nothing.
 */
export function SourceTags({ sources, onOpen }: { sources: readonly Source[]; onOpen?: OpenLook }) {
  if (sources.length === 0) return null
  return (
    <ul aria-label="Sources" className="flex flex-wrap gap-2 pt-1.5">
      {sources.map((source, index) => (
        <li key={`${index}-${source.n}`} className="flex min-w-0 max-w-full">
          <SourceControl
            source={source}
            label={labelOf(index + 1, source)}
            title={source.detail ?? undefined}
            className="source-tag"
            onOpen={onOpen}
          >
            <span className="text-meta text-ink-muted tabular-nums">{index + 1}</span>
            <span className="flex shrink-0 text-ink-muted">
              <SourceIcon kind={source.kind} />
            </span>
            <span className="min-w-0 truncate">{source.name}</span>
          </SourceControl>
        </li>
      ))}
    </ul>
  )
}
