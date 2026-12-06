import type { ReactNode } from 'react'
import type { View } from '../core/types'
import { IslandScroll } from './Island'

/** The words under the row a waiting question is about, in every app. */
export const ASKING = 'Splash is asking about this one'

/** The one line that says the last click failed. */
export function Failure({ line }: { line: string | null }) {
  return (
    line !== null && (
      <p role="status" className="shrink-0 px-5 pb-3 text-meta text-ink-muted @max-[32rem]:px-3.5">
        {line}
      </p>
    )
  )
}

interface Props {
  view: View
  /** The tabs wait: a question is about one of the rows, or a turn runs. */
  locked: boolean
  failure: string | null
  onTab: (tab: string) => void
  /** What the app pins above its tabs (Mail's search box, the Clock's time). */
  lead?: ReactNode
  /** A name for the list, pinned over its rows (the Clock's "Still to come today"). */
  heading?: string
  /** The line that says the list is empty, in place of the rows; `null` while it has rows. */
  empty: string | null
  /** The rows. */
  children: ReactNode
}

/**
 * An app's list in the island, under its head: what the app pins above its tabs, the tabs
 * (from the view, its own selected; none for an app without tabs), the failed click's line,
 * then the rows, the only part that scrolls once the island reaches its cap. Every part
 * keeps one side inset. Where the island is narrow (a phone) the tabs scroll sideways on
 * one line.
 */
export function AppList({ view, locked, failure, onTab, lead, heading, empty, children }: Props) {
  return (
    <>
      {lead}
      {/* The tabs: one line that scrolls sideways where the island is narrow. Each tab's
          target reaches 2.75rem through the room above and below it. */}
      {view.tabs.length > 0 && (
        <div
          aria-label="Lists"
          role="group"
          className="island-tabs flex shrink-0 flex-wrap gap-2 px-5 pt-3 pb-3.5 @max-[32rem]:flex-nowrap @max-[32rem]:gap-1.5 @max-[32rem]:overflow-x-auto @max-[32rem]:px-3.5 @max-[32rem]:pt-2.5 @max-[32rem]:pb-3"
        >
          {view.tabs.map((tab) => {
            const chosen = view.filter.tab === tab.id
            return (
              <button
                key={tab.id}
                type="button"
                aria-pressed={chosen}
                aria-disabled={locked || undefined}
                data-disabled={locked ? '' : undefined}
                onClick={locked ? undefined : () => onTab(tab.id)}
                className={`relative min-h-9 shrink-0 rounded-full border px-3.5 text-[0.875rem] font-semibold whitespace-nowrap before:absolute before:inset-x-0 before:-inset-y-1 @max-[32rem]:min-h-8 @max-[32rem]:px-3 @max-[32rem]:text-meta ${
                  chosen ? 'border-ink bg-ink text-paper' : 'border-rule text-ink'
                } ${locked ? 'cursor-default' : 'cursor-pointer'} ${
                  chosen || locked ? '' : 'pointer-fine:hover:bg-tint'
                }`}
              >
                {tab.label}
              </button>
            )
          })}
        </div>
      )}
      {heading !== undefined && (
        <h3 className="shrink-0 px-5 pt-4 pb-2.5 text-label text-ink-muted @max-[32rem]:px-3.5 @max-[32rem]:pt-3">
          {heading}
        </h3>
      )}
      <Failure line={failure} />
      {/* A new list (another app, tab or search) starts at its top; a row changing (a
          star, a tick, a question) keeps the place. */}
      <IslandScroll key={`${view.app}|${view.title}|${view.filter.tab}|${view.filter.search}`}>
        {empty !== null ? (
          <p className="border-t border-rule px-5 py-4 text-message text-ink-muted @max-[32rem]:px-3.5">
            {empty}
          </p>
        ) : (
          children
        )}
        {/* The list ends with the rows the view holds. A later "Show more" row, for the
            next page of the same list, goes here, as its last row. */}
      </IslandScroll>
    </>
  )
}
