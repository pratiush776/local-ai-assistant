import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import {
  ASKING_SHOWN_MS,
  askingLine,
  askingSaid,
  atCeiling,
  ceilingLine,
  listKey,
  rowWindow,
  type ListAsk,
} from '../core/lists'
import type { RowWindow, View } from '../core/types'
import { IslandScroll } from './Island'
import { TabIndicator } from './TabIndicator'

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

/**
 * What a list needs (from ChatApp) to load more of itself as it scrolls, to say which of
 * its rows are on the screen, to wait for a new list, and to take a newer one.
 */
export interface ListFeed {
  /** The next batch: asked for and not in yet (`loading`), or it did not load (`failed`). */
  batch: 'loading' | 'failed' | null
  /** The list may ask for its next batch now: it is open on the screen, and the newest. */
  ready: boolean
  /** What the polite live region says once a batch has loaded; `id` tells two alike apart. */
  loaded: { id: number; line: string } | null
  /** Asks for the next batch. */
  onMore: () => void
  /** The first and last rows on the screen of the list at `version` (`null`: none, or the list is gone). */
  onWindow: (version: number, rows: RowWindow | null) => void
  /** A new list asked for (a tab pressed, a search made) and not in yet; `null`: none is. */
  asking: ListAsk | null
  /**
   * Shows the newer list the backend made of this one behind it, which waits while the
   * person reads further down; `null`: none waits.
   */
  onNewer: (() => void) | null
  /** The version at which this list was listed again and taken in place of the one shown; its rows ease in. */
  refreshed: number | null
}

interface Props {
  view: View
  /** The tabs wait: a question is about one of the rows, or a turn runs. */
  locked: boolean
  failure: string | null
  feed: ListFeed
  onTab: (tab: string) => void
  /** What the app pins above its tabs (Mail's search box, the Clock's time). */
  lead?: ReactNode
  /** A name for the list, pinned over its rows (the Clock's "Still to come today"). */
  heading?: string
  /** The line that says the list is empty, in place of the rows; `null` while it has rows. */
  empty: string | null
  /** The rows, each marked with its number (`data-row`) when it can be on the screen's report. */
  children: ReactNode
}

/**
 * An app's list in the island, under its head: what the app pins above its tabs, the tabs
 * (from the view, its own selected; a tab pressed is selected at once, until the list it
 * asked for comes or the press fails; none for an app without tabs), the failed click's line,
 * then the rows, the only part that scrolls once the island reaches its cap, and the end of
 * the list (`ListEnd`). Every part keeps one side inset. Where the island is narrow (a
 * phone) the tabs scroll sideways on one line.
 *
 * While a new list is on its way (`feed.asking`) the tab pressed shows chosen, the rows
 * stay in place but quiet and take no press, and the tabs and the search box still work;
 * past `ASKING_SHOWN_MS` a quiet row under the tabs says it is coming, and the polite
 * region says so once. A newer list of the same tab that waits (`feed.onNewer`) is offered
 * by one quiet control under the tabs.
 */
export function AppList({ view, locked, failure, feed, onTab, lead, heading, empty, children }: Props) {
  const scroller = useRef<HTMLDivElement>(null)
  const { asking } = feed
  // A fast answer shows nothing of the wait.
  const slow = useAfter(asking?.run ?? null, ASKING_SHOWN_MS)
  const chosenTab = asking !== null && asking.tab !== null ? asking.tab : view.filter.tab
  return (
    <>
      {lead}
      {/* The tabs: filters, quieter than the title and the rows: small muted words with no
          outline, the chosen one on a soft tint pill (TabIndicator). One line that scrolls
          sideways where the island is narrow. Each tab's target reaches 2.75rem through the
          room above and below it. */}
      {view.tabs.length > 0 && (
        <div
          aria-label="Lists"
          role="group"
          className="island-tabs relative flex shrink-0 flex-wrap gap-1 px-5 pt-3 pb-3 @max-[32rem]:flex-nowrap @max-[32rem]:overflow-x-auto @max-[32rem]:px-3.5 @max-[32rem]:pt-2.5 @max-[32rem]:pb-2.5"
        >
          {view.tabs.map((tab) => {
            const chosen = chosenTab === tab.id
            return (
              <button
                key={tab.id}
                type="button"
                aria-pressed={chosen}
                aria-disabled={locked || undefined}
                data-disabled={locked ? '' : undefined}
                onClick={
                  locked
                    ? undefined
                    : () => onTab(tab.id)
                }
                // The chosen tab's pill and ink are TabIndicator's, drawn over it.
                className={`relative min-h-7 shrink-0 rounded-full border border-transparent px-3 text-meta font-medium whitespace-nowrap text-ink-muted before:absolute before:inset-x-0 before:-inset-y-2 ${
                  locked ? 'cursor-default' : 'cursor-pointer'
                } ${chosen || locked ? '' : 'pointer-fine:hover:text-ink'}`}
              >
                {tab.label}
              </button>
            )
          })}
          <TabIndicator tabs={view.tabs} chosen={chosenTab} />
        </div>
      )}
      {asking !== null && slow && (
        <p className={`${QUIET_ROW} shrink-0`}>
          <span className="animate-ebb motion-reduce:animate-none">{askingLine(asking)}</span>
        </p>
      )}
      {feed.onNewer !== null && (
        <div className={`${QUIET_ROW} shrink-0`}>
          <button
            type="button"
            onClick={feed.onNewer}
            className="-ms-3 flex min-h-11 cursor-pointer items-center gap-1 rounded-full px-3 pointer-fine:hover:bg-tint"
          >
            New mail · <span className="font-medium text-ink">Show</span>
          </button>
        </div>
      )}
      {heading !== undefined && (
        <h3 className="shrink-0 px-5 pt-4 pb-2.5 text-label text-ink-muted @max-[32rem]:px-3.5 @max-[32rem]:pt-3">
          {heading}
        </h3>
      )}
      <Failure line={failure} />
      {/* Says that a new list is on its way, and each batch that loads. Always there and
          empty until then, so it is heard. */}
      <p aria-live="polite" className="sr-only">
        {asking !== null && slow ? (
          <span key={asking.run}>{askingSaid(asking, view.tabs.find((tab) => tab.id === asking.tab)?.label)}</span>
        ) : (
          feed.loaded && <span key={feed.loaded.id}>{feed.loaded.line}</span>
        )}
      </p>
      {/* A new list (another app, tab or search, or the same listed again and taken) starts
          at its top; a row changing (a star, a tick, a question) or a batch coming keeps
          the place. */}
      <IslandScroll ref={scroller} key={`${listKey(view)}|${feed.refreshed ?? ''}`} busy={asking !== null}>
        <div
          inert={asking !== null}
          className={`transition-opacity duration-(--motion-base) ease-out ${asking !== null ? 'opacity-45' : ''} ${
            feed.refreshed !== null ? 'starting:opacity-0' : ''
          }`}
        >
          {empty !== null ? (
            <p className="border-t border-rule px-5 py-4 text-message text-ink-muted @max-[32rem]:px-3.5">
              {empty}
            </p>
          ) : (
            <>
              {children}
              <ListEnd view={view} scroller={scroller} feed={feed} />
            </>
          )}
        </div>
      </IslandScroll>
    </>
  )
}

/** A quiet row of words pinned under the tabs ("Loading…", "New mail · Show"). */
const QUIET_ROW = 'flex min-h-12 items-center border-t border-rule px-5 text-meta text-ink-muted @max-[32rem]:px-3.5'
/** The quiet row at a list's end. No line above it: a list does not end on a line. */
const END_ROW = 'flex min-h-12 items-center px-5 text-meta text-ink-muted @max-[32rem]:px-3.5'

/**
 * The end of a list, after its last row: while the list goes on, a quiet row that asks for
 * the next batch once it comes within a screenful of sight ("Loading more…", or "Try again"
 * when the batch did not load); a list stopped at the ceiling closes with one line. New
 * rows come above it and nothing moves the place being read. It also watches which rows
 * are on the screen (`useRowWindow`).
 */
function ListEnd({ view, scroller, feed }: { view: View; scroller: RefObject<HTMLDivElement | null>; feed: ListFeed }) {
  const end = useRef<HTMLDivElement>(null)
  const near = useNearEnd(scroller, end, view.more)
  useRowWindow(scroller, view.version, feed.onWindow)
  const onMore = useLatest(feed.onMore)

  // Asked once: the next ask waits for this one's answer (`batch`). Still near once it is
  // in (a batch that did not fill a screenful), the next one is asked for at once; `near`
  // may still say so from before the batch came, so where the end is now is measured.
  useEffect(() => {
    const box = scroller.current
    const target = end.current
    if (!near || !view.more || feed.batch !== null || !feed.ready || !box || !target) return
    if (withinScreenful(box, target)) onMore.current()
  }, [near, view.more, feed.batch, feed.ready, view.version, onMore, scroller])

  if (view.more) {
    return (
      // Never the row the browser keeps in place as rows come above it; it takes the
      // focus from "Try again" as that goes, so the focus stays at the end of the list.
      <div ref={end} tabIndex={-1} className={`${END_ROW} focus-visible:-outline-offset-2 [overflow-anchor:none]`}>
        {feed.batch === 'failed' ? (
          <button
            type="button"
            onClick={(event) => {
              if (document.activeElement === event.currentTarget) end.current?.focus()
              feed.onMore()
            }}
            className="-ms-3 flex min-h-11 cursor-pointer items-center rounded-full px-3 font-medium text-ink pointer-fine:hover:bg-tint"
          >
            Try again
          </button>
        ) : (
          <span className="animate-ebb motion-reduce:animate-none">Loading more…</span>
        )}
      </div>
    )
  }
  return atCeiling(view.rows.length, view.more) ? <p className={END_ROW}>{ceilingLine(view.app)}</p> : null
}

/** Whether `end` begins within one screenful below the visible part of the scrolling `box`. */
function withinScreenful(box: HTMLElement, end: HTMLElement): boolean {
  const area = box.getBoundingClientRect()
  return end.getBoundingClientRect().top <= area.bottom + area.height
}

/**
 * Whether `end` is within one screenful below the scrolling box's visible part, while
 * `active`, as last seen (it changes on the next frame after a scroll or a batch).
 */
function useNearEnd(
  scroller: RefObject<HTMLDivElement | null>,
  end: RefObject<HTMLElement | null>,
  active: boolean,
): boolean {
  const [near, setNear] = useState(false)
  useEffect(() => {
    const box = scroller.current
    const target = end.current
    if (!active || !box || !target) return
    const observer = new IntersectionObserver(([entry]) => setNear(entry?.isIntersecting ?? false), {
      root: box,
      rootMargin: '0% 0% 100% 0%',
    })
    observer.observe(target)
    return () => observer.disconnect()
  }, [scroller, end, active])
  return near
}

/**
 * Tells `onWindow` the first and last rows on the screen (a row, an element with its
 * number in `data-row`, is on it when at least half of it shows in the scrolling box):
 * each time they change, on every scroll (so a report waits for the scrolling to stop),
 * when the view's version changes (a batch came: its rows are watched too), and `null`
 * once the list is gone.
 */
function useRowWindow(
  scroller: RefObject<HTMLDivElement | null>,
  version: number,
  onWindow: (version: number, rows: RowWindow | null) => void,
): void {
  const latest = useLatest({ version, onWindow })
  const watch = useRef<{ observer: IntersectionObserver; shown: Set<Element>; tell: () => void } | null>(null)

  useEffect(() => {
    const box = scroller.current
    if (!box) return
    const shown = new Set<Element>()
    const report = (rows: RowWindow | null) => latest.current.onWindow(latest.current.version, rows)
    const tell = () => {
      const numbers = [...shown].filter((row) => row.isConnected).map((row) => Number((row as HTMLElement).dataset.row))
      report(rowWindow(numbers))
    }
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.intersectionRatio >= 0.5) shown.add(entry.target)
          else shown.delete(entry.target)
        }
        tell()
      },
      { root: box, threshold: 0.5 },
    )
    box.addEventListener('scroll', tell, { passive: true })
    watch.current = { observer, shown, tell }
    return () => {
      observer.disconnect()
      box.removeEventListener('scroll', tell)
      watch.current = null
      report(null)
    }
  }, [scroller, latest])

  useEffect(() => {
    const rows = watch.current
    const box = scroller.current
    if (!rows || !box) return
    for (const row of box.querySelectorAll('[data-row]')) rows.observer.observe(row)
    for (const row of rows.shown) if (!row.isConnected) rows.shown.delete(row)
    rows.tell()
  }, [scroller, version])
}

/** Whether `id` has stayed the same for `ms` (never while it is `null`). */
function useAfter(id: number | null, ms: number): boolean {
  const [past, setPast] = useState<number | null>(null)
  useEffect(() => {
    if (id === null) return
    const timer = setTimeout(() => setPast(id), ms)
    return () => clearTimeout(timer)
  }, [id, ms])
  return id !== null && past === id
}

/** A ref that always holds the newest `value`, for listeners set up once. */
function useLatest<T>(value: T): RefObject<T> {
  const ref = useRef(value)
  useEffect(() => {
    ref.current = value
  })
  return ref
}
