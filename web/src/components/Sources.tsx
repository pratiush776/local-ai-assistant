import { useContext, useState, type ReactNode } from 'react'
import { displayNumbers, sourceTarget, tagsFolded, tagsLabel, tagsShown } from '../core/sources'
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

/** How a cited source is read out: its number and its name. */
const labelOf = (number: number, source: Source) => `Source ${number}: ${source.name}`

/** How a source read and not cited is read out: its name, as read. */
const readLabelOf = (source: Source) => `Read: ${source.name}`

/**
 * A marker of the answer's text, by the model's number `n`: the page's number of its
 * source, small and raised, which acts as its tag does. A number that names none of the
 * sources the answer cites, and any marker while there are none yet, is not drawn.
 */
export function SourceMark({ n }: { n: number }) {
  const marked = useContext(SourcesContext)
  const number = marked?.display.get(n)
  if (marked === null || number === undefined) return null
  const source = marked.cited[number - 1]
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
 * The row of tags under a finished answer, one per source the turn read, after a muted
 * label: "Sources" when the answer cites any of them, else "Read". A cited source's tag
 * carries its number, 1, 2, … in the order the answer first cites them; a source read and
 * not cited has none and is drawn quieter, in the same shape. Past `TAGS_SHOWN` tags the
 * rest fold behind a last tag, "+N more", which opens them in place (`open`, `onMore`) and
 * then folds them again ("Fewer"). With no source there is nothing.
 */
export function SourceTagRow({
  sources,
  open,
  onMore,
  onOpen,
}: {
  sources: readonly Source[]
  open: boolean
  onMore?: () => void
  onOpen?: OpenLook
}) {
  if (sources.length === 0) return null
  const label = tagsLabel(sources)
  const folded = tagsFolded(sources)
  const numbers = displayNumbers(sources)
  return (
    <div className="flex min-w-0 items-start gap-2 pt-1.5">
      <span aria-hidden="true" className="flex min-h-11 shrink-0 items-center text-meta text-ink-muted">
        {label}
      </span>
      <ul aria-label={label} className="flex min-w-0 flex-wrap gap-2">
        {tagsShown(sources, open).map((source, index) => {
          const number = numbers.get(source.n)
          return (
            <li key={`${index}-${source.n}`} className="flex min-w-0 max-w-full">
              <SourceControl
                source={source}
                label={number === undefined ? readLabelOf(source) : labelOf(number, source)}
                title={source.detail ?? undefined}
                className={number === undefined ? 'source-tag source-tag-read' : 'source-tag'}
                onOpen={onOpen}
              >
                {number !== undefined && <span className="text-meta text-ink-muted tabular-nums">{number}</span>}
                <span className="flex shrink-0 text-ink-muted">
                  <SourceIcon kind={source.kind} />
                </span>
                <span className="min-w-0 truncate">{source.name}</span>
              </SourceControl>
            </li>
          )
        })}
        {folded > 0 && (
          <li key="more" className="flex">
            <button type="button" aria-expanded={open} onClick={onMore} className="source-tag source-tag-read cursor-pointer">
              {open ? 'Fewer' : `+${folded} more`}
            </button>
          </li>
        )}
      </ul>
    </div>
  )
}

/** The tags under a finished answer (`SourceTagRow`), the folded ones closed until "+N more" is pressed. */
export function SourceTags({ sources, onOpen }: { sources: readonly Source[]; onOpen?: OpenLook }) {
  const [open, setOpen] = useState(false)
  return <SourceTagRow sources={sources} open={open} onMore={() => setOpen((was) => !was)} onOpen={onOpen} />
}
