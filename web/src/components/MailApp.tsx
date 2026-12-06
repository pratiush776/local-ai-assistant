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
 * close at the right), then the list (a search box, the tabs, the rows) or the email open
 * on it. Where the island is narrow (a phone) the tabs scroll sideways on one line and
 * each row takes two lines. Other people's text in it is plain text, never markup.
 */
export function MailApp({ view, locked, failure, onOpen, onBack, onTab, onSearch, onClose }: Props) {
  return (
    <>
      {/* The name sits in the middle column, between two of the close button's width. */}
      <div className="grid shrink-0 grid-cols-[2.75rem_minmax(0,1fr)_2.75rem] items-center pt-2.5 pe-2.5 pb-1.5 ps-2.5 @max-[32rem]:pt-2 @max-[32rem]:pe-1.5 @max-[32rem]:pb-1 @max-[32rem]:ps-1.5">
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
        className="mx-4 mb-3 flex min-h-11 shrink-0 items-center gap-2.5 rounded-full bg-tint px-4 text-ink-muted @max-[32rem]:mx-3 @max-[32rem]:mb-2.5"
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
        className="island-tabs flex shrink-0 flex-wrap gap-2 px-4 pt-1 pb-3 @max-[32rem]:flex-nowrap @max-[32rem]:gap-1.5 @max-[32rem]:overflow-x-auto @max-[32rem]:px-3 @max-[32rem]:pb-2.5"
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
      {/* `relative`: the words for screen readers inside are placed out of the flow. */}
      <div className="relative min-h-0 flex-1 overflow-y-auto">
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
      </div>
    </>
  )
}

/**
 * One email: number, star, sender (its name, or its address when it has no name, in a
 * fixed column), subject (the rest of the line), date on one line; where the island is
 * narrow, the sender with the date at its right, then the subject under it. Unread rows
 * are at weight 600.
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
      className={`grid w-full grid-cols-[1rem_0.875rem_7rem_minmax(0,1fr)_auto] items-baseline gap-x-3.5 px-5 py-3 text-left text-message focus-visible:-outline-offset-2 @max-[32rem]:grid-cols-[0.875rem_minmax(0,1fr)_auto] @max-[32rem]:gap-x-2.5 @max-[32rem]:gap-y-0.5 @max-[32rem]:px-3.5 @max-[32rem]:py-2.5 @max-[32rem]:text-[0.875rem] @max-[32rem]:leading-[1.4] ${
        asking ? 'bg-tint' : ''
      } ${locked ? 'cursor-default' : 'cursor-pointer pointer-fine:hover:bg-tint'}`}
    >
      <span className="col-start-1 row-start-1 text-[0.875rem] text-ink-muted tabular-nums @max-[32rem]:text-meta">
        {row.n}
      </span>
      <span className="col-start-2 row-start-1 self-center @max-[32rem]:col-start-1 @max-[32rem]:row-start-2">
        <StarIcon starred={row.starred} />
      </span>
      <span className={`col-start-3 row-start-1 truncate @max-[32rem]:col-start-2 ${weight}`}>
        {senderName(row.sender)}
      </span>
      <span
        className={`col-start-4 row-start-1 truncate @max-[32rem]:col-span-2 @max-[32rem]:col-start-2 @max-[32rem]:row-start-2 ${weight} ${
          row.unread ? '' : '@max-[32rem]:text-ink-muted'
        }`}
      >
        {row.subject}
      </span>
      <span className="col-start-5 row-start-1 text-[0.875rem] whitespace-nowrap text-ink-muted @max-[32rem]:col-start-3 @max-[32rem]:text-meta">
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
      <div className="flex shrink-0 items-center gap-3 px-3 @max-[32rem]:px-1.5">
        <button
          type="button"
          id={MAIL_BACK_ID}
          onClick={onBack}
          className="flex min-h-11 min-w-0 cursor-pointer items-center gap-1.5 rounded-full px-3 text-[0.875rem] font-semibold pointer-fine:hover:bg-tint"
        >
          <BackIcon />
          <span className="sr-only">Back to </span>
          <span className="truncate">{view.title}</span>
        </button>
        <span className="shrink-0 text-[0.875rem] text-ink-muted">
          {open.n} of {view.rows.length}
        </span>
      </div>
      <Failure line={failure} />
      <div className="relative min-h-0 flex-1 overflow-y-auto px-6 pb-4 @max-[32rem]:px-4">
        <h3 className="pt-2 font-display text-[1.5rem] leading-[1.333] font-bold tracking-[-0.01em] wrap-break-word @max-[32rem]:text-panel-title">
          {open.subject}
        </h3>
        <div className="flex flex-col divide-y divide-rule">
          {open.messages.map((message, index) => (
            <div key={index} className="flex flex-col gap-2 py-4">
              <p className="text-[0.875rem] text-ink-muted">
                {message.who} · {message.when}
              </p>
              {/* Someone else's words: plain text, so no markup, link or image comes alive. */}
              <p className="max-w-measure text-body whitespace-pre-wrap wrap-break-word">
                {message.text}
              </p>
            </div>
          ))}
        </div>
      </div>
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
