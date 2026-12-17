import { useContext, useState } from 'react'
import {
  displayNumbers,
  moreLabel,
  sourceLabel,
  TAGS_NARROW,
  TAGS_WIDE,
  tagsFolded,
  tagsLabel,
  tagsShown,
} from '../core/sources'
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
 * label: "Sources" when the answer cites any of them, else "Read". Each tag is a small chip,
 * a button that opens its source's panel (`onSource`), pressed while that panel is open
 * (`pressed`, the model's number of its source). A cited source's tag carries its number,
 * 1, 2, … in the order the answer first cites them; a source read and not cited has none and
 * is drawn quieter, in the same shape. Folded, the row keeps to one line: `TAGS_WIDE` tags
 * from the `wide` switch up and `TAGS_NARROW` under it, then a last tag, "+N", which opens
 * the rest in place (`open`, `onMore`), where they may wrap, and then folds them again
 * ("Fewer"). The count differs by width, so there are two "+N" tags and the page shows the
 * one of its width. With no source there is nothing.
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
  const numbers = displayNumbers(sources)
  const more = [
    { key: 'more-narrow', folded: tagsFolded(sources, TAGS_NARROW), shownAt: 'wide:hidden' },
    { key: 'more-wide', folded: tagsFolded(sources, TAGS_WIDE), shownAt: 'max-wide:hidden' },
  ].filter((each) => each.folded > 0)
  return (
    <div className="flex min-w-0 items-start gap-2 py-chip-pad">
      <span aria-hidden="true" className="flex h-7 shrink-0 items-center text-meta text-ink-muted">
        {label}
      </span>
      <ul aria-label={label} className={`flex min-w-0 gap-x-1.5 ${open ? 'flex-wrap gap-y-chip-gap' : 'flex-nowrap'}`}>
        {tagsShown(sources, open).map((source, index) => {
          const number = numbers.get(source.n)
          return (
            <li key={`${index}-${source.n}`} className={!open && index >= TAGS_NARROW ? 'flex min-w-0 max-wide:hidden' : 'flex min-w-0'}>
              <button
                type="button"
                aria-label={sourceLabel(source, number)}
                aria-pressed={pressed === source.n}
                onClick={onSource && ((event) => onSource(source, event.currentTarget))}
                className={`${number === undefined ? 'source-tag source-tag-read' : 'source-tag'} cursor-pointer`}
              >
                {number !== undefined && <span className="text-mark text-ink-muted tabular-nums">{number}</span>}
                <span className="flex shrink-0 text-ink-muted [&>svg]:size-3.5">
                  <SourceIcon kind={source.kind} />
                </span>
                <span className="min-w-0 truncate">{source.name}</span>
              </button>
            </li>
          )
        })}
        {more.map(({ key, folded, shownAt }) => (
          <li key={key} className={`flex shrink-0 ${shownAt}`}>
            <button
              type="button"
              aria-expanded={open}
              aria-label={open ? undefined : moreLabel(folded)}
              onClick={onMore}
              className="source-tag source-tag-read cursor-pointer"
            >
              {open ? 'Fewer' : `+${folded}`}
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}

/** The tags under a finished answer (`SourceTagRow`), the folded ones closed until "+N" is pressed. */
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
  if (sources.length > 0 && sources.every((s) => s.kind === 'web' && s.cited && s.search_result)) {
    // Show the provider's words as plain text. Keep them out of the assistant's
    // Markdown, spoken reply and trusted conversation history.
    return (
      <ol aria-label="Web search results" className="flex min-w-0 flex-col gap-2">
        {sources.map((source, index) => {
          const title = source.detail?.trim()
          const prefix = title ? title + ' — ' : ''
          const snippet = prefix && source.text.startsWith(prefix) ? source.text.slice(prefix.length) : source.text
          return (
            <li key={source.n} className="min-w-0">
              <button
                type="button"
                aria-pressed={pressed === source.n}
                onClick={onSource && ((event) => onSource(source, event.currentTarget))}
                className="flex w-full min-w-0 cursor-pointer flex-col gap-1 rounded-row border border-rule px-4 py-3 text-left text-ink hover:border-ink-muted aria-pressed:border-ink"
              >
                <span className="flex max-w-full items-center gap-2 text-meta text-ink-muted">
                  <span className="tabular-nums">{index + 1}</span>
                  <bdi className="min-w-0 truncate">{source.name}</bdi>
                </span>
                {title && <bdi className="line-clamp-2 max-w-full font-semibold wrap-anywhere">{title}</bdi>}
                {snippet && <bdi className="line-clamp-3 max-w-full text-passage wrap-anywhere">{snippet}</bdi>}
              </button>
            </li>
          )
        })}
      </ol>
    )
  }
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
