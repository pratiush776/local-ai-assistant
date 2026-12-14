import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import { ASKING_SHOWN_MS, askingLine, askingSaid, atCeiling, ceilingLine, type ListAsk } from '../core/lists'
import type { AppTab, Row } from '../core/types'
import { IslandScroll } from './Island'
import { TabIndicator } from './TabIndicator'

/** The words under the row a waiting question is about, in every app. */
export const ASKING = 'Splash is asking about this one'

/** The control under such a row that goes to the chat the question waits in. */
export const GO_TO_CHAT = 'Go to the chat'

/**
 * Under a row a waiting question is about: it says so, and, when the question waits in
 * another chat than the one on the screen, offers to go there (`onGoTo`). The row itself
 * takes no press while it waits.
 */
export function WaitingLine({ onGoTo, className = '' }: { onGoTo: (() => void) | null; className?: string }) {
  return (
    <span className={`flex flex-wrap items-center gap-x-2 text-meta text-ink-muted ${className}`}>
      <span>{ASKING}</span>
      {onGoTo && (
        <button
          type="button"
          onClick={onGoTo}
          className="min-h-11 cursor-pointer font-semibold text-ink underline underline-offset-[0.1875rem]"
        >
          {GO_TO_CHAT}
        </button>
      )}
    </span>
  )
}

/** The one line that says the last thing tried failed. */
export function Failure({ line }: { line: string | null }) {
  return (
    line !== null && (
      <p role="status" className="shrink-0 px-5 pb-3 text-meta text-ink-muted @max-[32rem]:px-3.5">
        {line}
      </p>
    )
  )
}

/** What a list needs (from ChatApp) to load more of itself as it scrolls, to say which of its rows are in sight, and to wait for a new list. */
export interface ListFeed {
  /** The next batch: asked for and not in yet (`loading`), or it did not load (`failed`). */
  batch: 'loading' | 'failed' | null
  /** The list may ask for its next batch now: it is open on the screen. */
  ready: boolean
  /** What the polite live region says once a batch has loaded; `id` tells two alike apart. */
  loaded: { id: number; line: string } | null
  /** Asks for the next batch. */
  onMore: () => void
  /** The positions of the rows in sight now; none once the list is gone. */
  onSeen: (positions: number[]) => void
  /** A new list asked for (a tab pressed, a search made) and not in yet; `null`: none is. */
  asking: ListAsk | null
}

interface Props {
  /** The app, for the line that closes a list at the ceiling. */
  app: string
  /** The list's name (`listName`): another name is another list, which starts at its top. */
  name: string
  /** The app's tabs, in order; none for an app without tabs. */
  tabs: AppTab[]
  /** The list's own tab. */
  chosen: string | null
  /** The rows the list holds, the same array until they change. */
  rows: readonly Row[]
  /** The list goes on past the rows it holds. */
  more: boolean
  failure: string | null
  feed: ListFeed
  onTab: (tab: string) => void
  /** What the app pins above its tabs (Mail's search box, Knowledge's). */
  lead?: ReactNode
  /** The line that says the list is empty, in place of the rows; `null` while it has rows. */
  empty: string | null
  /** What stands in place of a list that can't be read as things are (Mail with Gmail not connected). */
  notice?: ReactNode
  /** The rows, each marked with its position (`data-row`) when it can be in sight. */
  children: ReactNode
}

/**
 * An app's list in the island, under its head: what the app pins above its tabs, the tabs
 * (its own selected; a tab pressed is selected at once, until the list it asked for comes;
 * none for an app without tabs), the failed line, then the rows, the only part that
 * scrolls once the island reaches its cap, and the end of the list (`ListEnd`). Every part
 * keeps one side inset. Where the island is narrow (a phone) the tabs scroll sideways on
 * one line.
 *
 * While a new list is on its way (`feed.asking`) the tab pressed shows chosen, the rows
 * stay in place but quiet and take no press, and the tabs and the search box still work;
 * past `ASKING_SHOWN_MS` a quiet row under the tabs says it is coming, and the polite
 * region says so once.
 */
export function AppList({
  app,
  name,
  tabs,
  chosen,
  rows,
  more,
  failure,
  feed,
  onTab,
  lead,
  empty,
  notice,
  children,
}: Props) {
  const scroller = useRef<HTMLDivElement>(null)
  const { asking } = feed
  // A fast answer shows nothing of the wait.
  const slow = useAfter(asking?.run ?? null, ASKING_SHOWN_MS)
  const chosenTab = asking !== null && asking.tab !== null ? asking.tab : chosen
  return (
    <>
      {lead}
      {/* The tabs: filters, quieter than the title and the rows: small muted words with no
          outline, the chosen one on a soft tint pill (TabIndicator). One line that scrolls
          sideways where the island is narrow. Each tab's target reaches 2.75rem through the
          room above and below it. Where the island is narrowest (the narrowest phone) the tabs
          sit closer, so Knowledge's five still fit on the line. */}
      {tabs.length > 0 && (
        <div
          aria-label="Lists"
          role="group"
          className="island-tabs relative flex shrink-0 flex-wrap gap-1 px-5 pt-3 pb-3 @max-[32rem]:flex-nowrap @max-[32rem]:overflow-x-auto @max-[32rem]:px-3.5 @max-[32rem]:pt-2.5 @max-[32rem]:pb-2.5 @max-[24rem]:gap-0"
        >
          {tabs.map((tab) => {
            const isChosen = chosenTab === tab.id
            return (
              <button
                key={tab.id}
                type="button"
                aria-pressed={isChosen}
                onClick={() => onTab(tab.id)}
                // The chosen tab's pill and ink are TabIndicator's, drawn over it.
                className={`relative min-h-7 shrink-0 cursor-pointer rounded-full border border-transparent px-3 text-meta font-medium whitespace-nowrap text-ink-muted before:absolute before:inset-x-0 before:-inset-y-2 @max-[24rem]:px-2.5 ${
                  isChosen ? '' : 'pointer-fine:hover:text-ink'
                }`}
              >
                {tab.label}
              </button>
            )
          })}
          <TabIndicator tabs={tabs} chosen={chosenTab} />
        </div>
      )}
      {asking !== null && slow && (
        <p className={`${QUIET_ROW} shrink-0`}>
          <span className="animate-ebb motion-reduce:animate-none">{askingLine(asking)}</span>
        </p>
      )}
      <Failure line={failure} />
      {/* Says that a new list is on its way, and each batch that loads. Always there and
          empty until then, so it is heard. */}
      <p aria-live="polite" className="sr-only">
        {asking !== null && slow ? (
          <span key={asking.run}>{askingSaid(asking, tabs.find((tab) => tab.id === asking.tab)?.label)}</span>
        ) : (
          feed.loaded && <span key={feed.loaded.id}>{feed.loaded.line}</span>
        )}
      </p>
      {/* A new list (another app, tab or search) starts at its top; a row changing (a star,
          a tick, a question), a batch coming or the list read again keeps the place. */}
      <IslandScroll ref={scroller} key={name} busy={asking !== null}>
        <div
          inert={asking !== null}
          className={`transition-opacity duration-(--motion-base) ease-out ${asking !== null ? 'opacity-45' : ''}`}
        >
          {notice !== undefined ? (
            notice
          ) : empty !== null ? (
            <p className="border-t border-rule px-5 py-4 text-message text-ink-muted @max-[32rem]:px-3.5">
              {empty}
            </p>
          ) : (
            <>
              {children}
              <ListEnd app={app} rows={rows} more={more} scroller={scroller} feed={feed} />
            </>
          )}
        </div>
      </IslandScroll>
    </>
  )
}

/** A quiet row of words pinned under the tabs ("Loading…"). */
const QUIET_ROW = 'flex min-h-12 items-center border-t border-rule px-5 text-meta text-ink-muted @max-[32rem]:px-3.5'
/** The quiet row at a list's end. No line above it: a list does not end on a line. */
const END_ROW = 'flex min-h-12 items-center px-5 text-meta text-ink-muted @max-[32rem]:px-3.5'

/**
 * The end of a list, after its last row: while the list goes on, a quiet row that asks for
 * the next batch once it comes within a screenful of sight ("Loading more…", or "Try again"
 * when the batch did not load); a list stopped at the ceiling closes with one line. New
 * rows come above it and nothing moves the place being read. It also watches which rows
 * are in sight (`useRowsInSight`).
 */
function ListEnd({
  app,
  rows,
  more,
  scroller,
  feed,
}: {
  app: string
  rows: readonly Row[]
  more: boolean
  scroller: RefObject<HTMLDivElement | null>
  feed: ListFeed
}) {
  const end = useRef<HTMLDivElement>(null)
  const near = useNearEnd(scroller, end, more)
  useRowsInSight(scroller, rows, feed.onSeen)
  const onMore = useLatest(feed.onMore)

  // Asked once: the next ask waits for this one's answer (`batch`). Still near once it is
  // in (a batch that did not fill a screenful), the next one is asked for at once; `near`
  // may still say so from before the batch came, so where the end is now is measured.
  useEffect(() => {
    const box = scroller.current
    const target = end.current
    if (!near || !more || feed.batch !== null || !feed.ready || !box || !target) return
    if (withinScreenful(box, target)) onMore.current()
  }, [near, more, feed.batch, feed.ready, rows, onMore, scroller])

  if (more) {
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
  return atCeiling(rows.length, more) ? <p className={END_ROW}>{ceilingLine(app)}</p> : null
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
 * Tells `onSeen` the positions of the rows in sight (a row, an element with its position in
 * `data-row`, is in sight when at least half of it shows in the scrolling box): each time
 * they change, on every scroll, when the rows held change (`rows`: a batch came, a list
 * was read again; its rows are watched too), and none once the list is gone.
 */
function useRowsInSight(
  scroller: RefObject<HTMLDivElement | null>,
  rows: readonly Row[],
  onSeen: (positions: number[]) => void,
): void {
  const latest = useLatest(onSeen)
  const watch = useRef<{ observer: IntersectionObserver; shown: Set<Element>; tell: () => void } | null>(null)

  useEffect(() => {
    const box = scroller.current
    if (!box) return
    const shown = new Set<Element>()
    const tell = () => {
      latest.current(
        [...shown].filter((row) => row.isConnected).map((row) => Number((row as HTMLElement).dataset.row)),
      )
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
    // The list gone, no row is in sight.
    const seeNone = () => latest.current([])
    return () => {
      observer.disconnect()
      box.removeEventListener('scroll', tell)
      watch.current = null
      seeNone()
    }
  }, [scroller, latest])

  useEffect(() => {
    const watching = watch.current
    const box = scroller.current
    if (!watching || !box) return
    for (const row of box.querySelectorAll('[data-row]')) watching.observer.observe(row)
    for (const row of watching.shown) if (!row.isConnected) watching.shown.delete(row)
    watching.tell()
  }, [scroller, rows])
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
