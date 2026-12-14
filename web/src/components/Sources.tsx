import { useContext, useState } from 'react'
import { displayNumbers, sourceLabel, tagsFolded, tagsLabel, tagsShown } from '../core/sources'
import type { Source } from '../core/types'
import { SourceIcon } from './Icons'
import { type OpenSource, SourcesContext } from './sourcesContext'

/**
 * A marker of the answer's text, by the model's number `n`: the page's number of its
 * source, small and raised, a button that opens the source's panel, pressed while that
 * panel is open. A number that names none of the sources the answer cites, and any marker
 * while there are none yet, is not drawn.
 */
export function SourceMark({ n }: { n: number }) {
  const marked = useContext(SourcesContext)
  const number = marked?.display.get(n)
  if (marked === null || number === undefined) return null
  const source = marked.cited[number - 1]
  const { onSource } = marked
  return (
    <sup className="source-mark">
      <button
        type="button"
        aria-label={sourceLabel(source, number)}
        aria-pressed={marked.pressed === source.n}
        onClick={onSource && ((event) => onSource(source, event.currentTarget))}
        className="source-mark-number cursor-pointer"
      >
        {number}
      </button>
    </sup>
  )
}

/**
 * The row of tags under a finished answer, one per source the turn read, after a muted
 * label: "Sources" when the answer cites any of them, else "Read". Each tag is a button
 * that opens its source's panel (`onSource`), pressed while that panel is open (`pressed`,
 * the model's number of its source). A cited source's tag carries its number, 1, 2, … in
 * the order the answer first cites them; a source read and not cited has none and is drawn
 * quieter, in the same shape. Past `TAGS_SHOWN` tags the rest fold behind a last tag,
 * "+N more", which opens them in place (`open`, `onMore`) and then folds them again
 * ("Fewer"). With no source there is nothing.
 */
export function SourceTagRow({
  sources,
  open,
  onMore,
  pressed = null,
  onSource,
}: {
  sources: readonly Source[]
  open: boolean
  onMore?: () => void
  pressed?: number | null
  onSource?: OpenSource
}) {
  if (sources.length === 0) return null
  const label = tagsLabel(sources)
  const folded = tagsFolded(sources)
  const numbers = displayNumbers(sources)
  return (
    <div className="flex min-w-0 items-start gap-2 pt-2">
      <span aria-hidden="true" className="flex min-h-11 shrink-0 items-center text-meta text-ink-muted">
        {label}
      </span>
      <ul aria-label={label} className="flex min-w-0 flex-wrap gap-2">
        {tagsShown(sources, open).map((source, index) => {
          const number = numbers.get(source.n)
          return (
            <li key={`${index}-${source.n}`} className="flex min-w-0 max-w-full">
              <button
                type="button"
                aria-label={sourceLabel(source, number)}
                aria-pressed={pressed === source.n}
                onClick={onSource && ((event) => onSource(source, event.currentTarget))}
                className={`${number === undefined ? 'source-tag source-tag-read' : 'source-tag'} cursor-pointer`}
              >
                {number !== undefined && <span className="text-mark text-ink-muted tabular-nums">{number}</span>}
                <span className="flex shrink-0 text-ink-muted [&>svg]:size-4">
                  <SourceIcon kind={source.kind} />
                </span>
                <span className="min-w-0 truncate">{source.name}</span>
              </button>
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
export function SourceTags({
  sources,
  pressed,
  onSource,
}: {
  sources: readonly Source[]
  pressed?: number | null
  onSource?: OpenSource
}) {
  const [open, setOpen] = useState(false)
  return (
    <SourceTagRow
      sources={sources}
      open={open}
      onMore={() => setOpen((was) => !was)}
      pressed={pressed}
      onSource={onSource}
    />
  )
}
