import { useEffect, useRef, useState, type RefObject } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  clickView,
  failureLine,
  MAIL_BACK_ID,
  MAIL_CLOSE_ID,
  mailRowId,
  rowsLocked,
  senderName,
  type ViewClick,
} from '../core/mail'
import type { MailRow, OpenEmail, Thread, View } from '../core/types'
import { threadQuery, useServices } from '../services'
import { handFocusTo } from '../theme/panel'
import { MESSAGE_FIELD_ID } from './Composer'
import { BackIcon, CollapseIcon, MailIcon, SearchIcon, StarIcon } from './Icons'
import { IslandScroll } from './Island'

interface Props {
  view: View
  /** The rows and the tabs wait: a question is about one of the rows, or a turn runs. */
  locked: boolean
  /** The line that says the last click failed, or `null`. */
  failure: string | null
  onOpen: (n: number) => void
  onBack: () => void
  onTab: (tab: string) => void
  onSearch: (query: string) => void
  onClose: () => void
}

/**
 * Mail inside the island, laid out as a mail app: the head (the app's name in the centre,
 * close at the right), then the list (a search box and the tabs, pinned with the head,
 * over the rows) or the email open on it (the way back and its subject, pinned, over its
 * messages). Only the rows, or the messages, scroll inside the island. Every part keeps one
 * side inset, so the search box, the tabs, the rows and the email share one left edge.
 * Where the island is narrow (a phone) the tabs scroll sideways on one line and each row
 * takes two lines. Other people's text in it is plain text, never markup.
 */
export function MailApp({ view, locked, failure, onOpen, onBack, onTab, onSearch, onClose }: Props) {
  return (
    <>
      {/* The name sits in the middle column, between two of the close button's width. */}
      <div className="grid shrink-0 grid-cols-[2.75rem_minmax(0,1fr)_2.75rem] items-center px-2 pt-2.5 @max-[32rem]:px-0.5 @max-[32rem]:pt-2">
        <h2 className="col-start-2 flex min-h-8 items-center gap-2 justify-self-center rounded-full bg-ink px-3 text-[0.875rem] font-semibold text-paper @max-[32rem]:min-h-7 @max-[32rem]:text-meta">
          <MailIcon />
          Mail
        </h2>
        <button
          type="button"
          id={MAIL_CLOSE_ID}
          aria-label="Close Mail"
          onClick={onClose}
          className="col-start-3 flex size-11 cursor-pointer items-center justify-center rounded-full text-ink-muted pointer-fine:hover:bg-tint pointer-fine:hover:text-ink"
        >
          <CollapseIcon />
        </button>
      </div>
      {view.open ? (
        <OpenView view={view} open={view.open} failure={failure} onBack={onBack} />
      ) : (
        <ListView
          view={view}
          locked={locked}
          failure={failure}
          onOpen={onOpen}
          onTab={onTab}
          onSearch={onSearch}
        />
      )}
    </>
  )
}

function Failure({ line }: { line: string | null }) {
  return (
    line !== null && (
      <p role="status" className="shrink-0 px-5 pb-3 text-meta text-ink-muted @max-[32rem]:px-3.5">
        {line}
      </p>
    )
  )
}

function ListView({
  view,
  locked,
  failure,
  onOpen,
  onTab,
  onSearch,
}: {
  view: View
  locked: boolean
  failure: string | null
  onOpen: (n: number) => void
  onTab: (tab: string) => void
  onSearch: (query: string) => void
}) {
  // The box shows the list's own search words, and follows them when a new list comes.
  const [query, setQuery] = useState(view.filter.search ?? '')
  const [searched, setSearched] = useState(view.filter.search)
  if (view.filter.search !== searched) {
    setSearched(view.filter.search)
    setQuery(view.filter.search ?? '')
  }

  return (
    <>
      <form
        role="search"
        onSubmit={(event) => {
          event.preventDefault()
          const words = query.trim()
          if (words !== '') onSearch(words)
        }}
        className="mx-5 mt-2 flex min-h-11 shrink-0 items-center gap-2.5 rounded-full bg-tint px-4 text-ink-muted @max-[32rem]:mx-3.5 @max-[32rem]:mt-1.5"
      >
        <SearchIcon />
        <input
          type="search"
          aria-label="Search mail"
          placeholder="Search mail"
          enterKeyHint="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          // The browser's own clear button is off: it brings a colour of its own.
          className="min-w-0 flex-1 bg-transparent py-2.5 text-message text-ink outline-none placeholder:text-ink-muted [&::-webkit-search-cancel-button]:appearance-none"
        />
      </form>
      {/* The tabs: one line that scrolls sideways where the island is narrow. Each tab's
          target reaches 2.75rem through the room above and below it. */}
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
      <Failure line={failure} />
      {/* A new list starts at its top; a row changing (a star, a question) keeps the place. */}
      <IslandScroll key={`${view.title}|${view.filter.tab}|${view.filter.search}`}>
        {view.rows.length === 0 ? (
          <p className="border-t border-rule px-5 py-4 text-message text-ink-muted @max-[32rem]:px-3.5">
            No emails here.
          </p>
        ) : (
          <ul>
            {view.rows.map((row) => (
              <li key={row.n} className="border-t border-rule">
                <Row row={row} asking={view.asking === row.n} locked={locked} onOpen={onOpen} />
              </li>
            ))}
          </ul>
        )}
        {/* The list ends with the rows the view holds. A later "Show more" row, for the
            next page of the same list, goes here, as its last row. */}
      </IslandScroll>
    </>
  )
}

/**
 * One email, in one order of emphasis: the sender (its name, or its address when it has
 * no name; ink), then the subject (muted ink), then the number and the date (quiet,
 * smaller). The number and the star are two narrow aligned columns at the left, the
 * sender a fixed column, the subject the rest of the line, the date at the right; where
 * the island is narrow, the sender with the date at its right, then the star and the
 * subject under them. An unread row differs by weight alone: 600 for its sender and
 * subject, 400 when read.
 */
function Row({
  row,
  asking,
  locked,
  onOpen,
}: {
  row: MailRow
  asking: boolean
  locked: boolean
  onOpen: (n: number) => void
}) {
  const weight = row.unread ? 'font-semibold' : 'font-normal'
  return (
    <button
      type="button"
      id={mailRowId(row.n)}
      aria-disabled={locked || undefined}
      // Excluded from the press motion of index.css while the rows wait.
      data-disabled={locked ? '' : undefined}
      onClick={locked ? undefined : () => onOpen(row.n)}
      // The focus ring is drawn inside: the list's scrolling box would cut one outside.
      className={`grid min-h-12 w-full grid-cols-[1.25rem_0.875rem_9rem_minmax(0,1fr)_auto] content-center items-baseline gap-x-3 px-5 py-2.5 text-left text-row leading-[1.4] focus-visible:-outline-offset-2 @max-[32rem]:grid-cols-[1.25rem_minmax(0,1fr)_auto] @max-[32rem]:gap-x-2.5 @max-[32rem]:gap-y-1 @max-[32rem]:px-3.5 @max-[32rem]:py-3 ${
        asking ? 'bg-tint' : ''
      } ${locked ? 'cursor-default' : 'cursor-pointer pointer-fine:hover:bg-tint'}`}
    >
      <span className="col-start-1 row-start-1 text-end text-meta text-ink-muted tabular-nums">
        {row.n}
      </span>
      <span className="col-start-2 row-start-1 self-center @max-[32rem]:col-start-1 @max-[32rem]:row-start-2 @max-[32rem]:justify-self-end">
        <StarIcon starred={row.starred} />
      </span>
      <span className={`col-start-3 row-start-1 truncate text-ink @max-[32rem]:col-start-2 ${weight}`}>
        {senderName(row.sender)}
      </span>
      <span
        className={`col-start-4 row-start-1 truncate text-ink-muted @max-[32rem]:col-span-2 @max-[32rem]:col-start-2 @max-[32rem]:row-start-2 ${weight}`}
      >
        {row.subject}
      </span>
      <span className="col-start-5 row-start-1 text-end text-meta whitespace-nowrap text-ink-muted tabular-nums @max-[32rem]:col-start-3">
        {row.when}
      </span>
      {row.unread && <span className="sr-only">Unread.</span>}
      {asking && (
        <span className="col-span-3 col-start-3 row-start-2 text-meta text-ink-muted @max-[32rem]:col-span-2 @max-[32rem]:col-start-2 @max-[32rem]:row-start-3">
          Splash is asking about this one
        </span>
      )}
    </button>
  )
}

/**
 * An email open on the list, as a ladder: the quiet way back (and where the email is in
 * the list), then the subject as the title, both pinned; then each message, its sender
 * and time over its text at a reading measure, with room between the two. A long subject
 * wraps in full: it is never cut.
 */
function OpenView({
  view,
  open,
  failure,
  onBack,
}: {
  view: View
  open: OpenEmail
  failure: string | null
  onBack: () => void
}) {
  return (
    <>
      <div className="flex shrink-0 items-center justify-between gap-3 ps-2 pe-5 pt-1 @max-[32rem]:ps-0.5 @max-[32rem]:pe-3.5">
        <button
          type="button"
          id={MAIL_BACK_ID}
          onClick={onBack}
          className="flex min-h-11 min-w-0 cursor-pointer items-center gap-1.5 rounded-full px-3 text-meta font-medium text-ink-muted pointer-fine:hover:bg-tint pointer-fine:hover:text-ink"
        >
          <BackIcon />
          <span className="sr-only">Back to </span>
          <span className="truncate">{view.title}</span>
        </button>
        <span className="shrink-0 text-meta text-ink-muted tabular-nums">
          {open.n} of {view.rows.length}
        </span>
      </div>
      <h3 className="shrink-0 px-5 pt-1 pb-4 font-display text-panel-title leading-[1.3] wrap-break-word @max-[32rem]:px-3.5 @max-[32rem]:pb-3">
        {open.subject}
      </h3>
      <Failure line={failure} />
      {/* Another email opened in its place starts at its top too. */}
      <IslandScroll key={`${view.title}|${open.n}`} className="px-5 @max-[32rem]:px-3.5">
        <div className="flex flex-col divide-y divide-rule">
          {open.messages.map((message, index) => (
            <div
              key={index}
              className="flex flex-col gap-3.5 py-5 first:pt-1 @max-[32rem]:gap-3 @max-[32rem]:py-4 @max-[32rem]:first:pt-1"
            >
              <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <span className="text-row font-semibold">{message.who}</span>
                <span className="text-meta text-ink-muted">{message.when}</span>
              </p>
              {/* Someone else's words: plain text, so no markup, link or image comes alive. */}
              <p className="max-w-measure text-body whitespace-pre-wrap wrap-break-word">
                {message.text}
              </p>
            </div>
          ))}
        </div>
      </IslandScroll>
    </>
  )
}

/**
 * The open chat's Mail with its clicks: a click's answer takes the view's place in the
 * chat as read; a click on an older view reads the chat again; a refusal because the chat
 * is busy changes nothing; any other failure says so in one line. Mail closes from its
 * close button, from Escape while the focus is inside the island, and from a press
 * anywhere outside the island (`island`) while `dismissable`; the backend closes it, and
 * the island goes when the answer says there is no view. The button and Escape hand the
 * focus to the message field; a press outside leaves it where the press put it.
 */
export function ChatMail({
  threadId,
  view,
  running,
  island,
  dismissable,
}: {
  threadId: string
  view: View
  running: boolean
  island: RefObject<HTMLElement | null>
  /** The island is open (or growing): a press outside it, or Escape inside it, closes it. */
  dismissable: boolean
}) {
  const { api } = useServices()
  const queryClient = useQueryClient()
  // The failed click's line and the version it failed on: the line goes once the island
  // shows anything newer.
  const [failed, setFailed] = useState<{ version: number; line: string } | null>(null)
  // A close on its way: a second press is not sent again.
  const closing = useRef(false)
  const key = threadQuery(api, threadId).queryKey

  async function click(action: ViewClick, focus: string | null) {
    setFailed(null)
    const outcome = await clickView(api, threadId, view, action, running)
    if (outcome.kind === 'view') {
      queryClient.setQueryData<Thread>(key, (thread) =>
        thread ? { ...thread, view: outcome.view } : thread,
      )
      if (focus !== null) handFocusTo(focus)
    } else if (outcome.kind === 'reread') {
      void queryClient.invalidateQueries({ queryKey: key })
    } else if (outcome.kind === 'error') {
      setFailed({ version: view.version, line: failureLine(action.action) })
    }
  }

  async function close(focus: string | null) {
    if (closing.current) return
    closing.current = true
    try {
      await click({ action: 'close' }, focus)
    } finally {
      closing.current = false
    }
  }

  // The listeners below close the view drawn last.
  const latestClose = useRef(close)
  useEffect(() => {
    latestClose.current = close
  })

  // A mouse closes on its press; a finger on its tap (a click), so that scrolling the
  // conversation under the island does not close it.
  useEffect(() => {
    if (!dismissable) return
    const outside = (target: EventTarget | null) =>
      target instanceof Node && !island.current?.contains(target)
    let tapping = false
    const onPress = (event: PointerEvent) => {
      tapping = false
      if (!outside(event.target)) return
      if (event.pointerType === 'mouse') void latestClose.current(null)
      else tapping = true
    }
    const onClick = (event: MouseEvent) => {
      if (tapping && outside(event.target)) void latestClose.current(null)
      tapping = false
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !outside(event.target)) {
        void latestClose.current(MESSAGE_FIELD_ID)
      }
    }
    document.addEventListener('pointerdown', onPress, true)
    document.addEventListener('click', onClick, true)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onPress, true)
      document.removeEventListener('click', onClick, true)
      document.removeEventListener('keydown', onKey)
    }
  }, [dismissable, island])

  return (
    <MailApp
      view={view}
      locked={rowsLocked(view, running)}
      failure={failed?.version === view.version ? failed.line : null}
      onOpen={(n) => void click({ action: 'open', row: n }, MAIL_BACK_ID)}
      onBack={() =>
        void click({ action: 'back' }, view.open ? mailRowId(view.open.n) : MAIL_CLOSE_ID)
      }
      // The focus stays on the tab, or in the search box.
      onTab={(tab) => void click({ action: 'tab', tab }, null)}
      onSearch={(query) => void click({ action: 'search', query }, null)}
      onClose={() => void close(MESSAGE_FIELD_ID)}
    />
  )
}
