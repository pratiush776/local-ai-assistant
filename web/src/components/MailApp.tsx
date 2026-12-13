import { useEffect, useRef, useState, type RefObject } from 'react'
import type { ChangeOutcome } from '../core/hand'
import {
  DRAFT_MARK,
  firstLine,
  foldingAtOpen,
  foldOf,
  MAIL_BACK_ID,
  MAIL_HEADING_ID,
  mailRowId,
  placeOf,
  senderName,
  toggleFold,
  type DraftFields,
  type Leaving,
} from '../core/mail'
import type { MailMessage, MailRow, OpenDraft, OpenEmail } from '../core/types'
import { useRowsArrive } from '../theme/motion'
import { Failure, WaitingLine } from './AppList'
import type { RowWait } from './AppShell'
import { BackIcon, SearchIcon, StarIcon } from './Icons'
import { IslandScroll } from './Island'
import { DraftCard } from './MailDrafts'

/*
 * Mail's own parts of the island (AppShell.tsx draws the rest): the search box above the
 * tabs, the rows of the list, and the email open on it. Every part keeps the shell's side
 * inset, so the search box, the tabs, the rows and the email share one left edge. Other
 * people's text in it is plain text, never markup.
 */

/** The search box, pinned above the tabs: it shows the list's own search words (`q`). */
export function MailSearch({ q, onSearch }: { q: string | null; onSearch: (query: string) => void }) {
  // The box follows the list's own search words when a new list comes.
  const [query, setQuery] = useState(q ?? '')
  const [searched, setSearched] = useState(q)
  if (q !== searched) {
    setSearched(q)
    setQuery(q ?? '')
  }

  return (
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
  )
}

/**
 * The emails of the list, each a button that opens it, each row marked with its position
 * (AppList). A row a waiting question is about takes no press, and says so under it. A new
 * list's rows, and a batch's, come in (useRowsArrive); `name` is the list's.
 */
export function MailRows({
  rows,
  name,
  wait,
  onOpen,
}: {
  rows: MailRow[]
  name: string
  wait: RowWait
  onOpen: (row: MailRow) => void
}) {
  const list = useRef<HTMLUListElement>(null)
  useRowsArrive(list, name)
  return (
    <ul ref={list}>
      {rows.map((row) => {
        const waiting = wait(row.ref)
        return (
          <li key={row.ref.id} className={`border-t border-rule ${waiting ? 'bg-tint' : ''}`} data-row={row.pos}>
            <Row row={row} locked={waiting !== null} onOpen={onOpen} />
            {waiting && (
              <WaitingLine
                onGoTo={waiting.onGoTo}
                className="-mt-1.5 ps-[4.875rem] pe-5 pb-1 @max-[32rem]:ps-[2.75rem] @max-[32rem]:pe-3.5"
              />
            )}
          </li>
        )
      })}
    </ul>
  )
}

/**
 * One conversation, in one order of emphasis: the sender (its name, or its address when it
 * has no name; ink), then the subject (muted ink), then the position and the date (quiet,
 * smaller). The position and the star are two narrow aligned columns at the left, the
 * sender a fixed column, the subject the rest of the line, the date at the right; where
 * the island is narrow, the sender with the date at its right, then the star and the
 * subject under them. A conversation of more than one message has its count, quiet, after
 * the sender's name, and one a draft answers says "Draft", quiet, after them (Gmail's mark).
 * An unread row differs by weight alone: 600 for its sender and
 * subject, 400 when read.
 */
function Row({ row, locked, onOpen }: { row: MailRow; locked: boolean; onOpen: (row: MailRow) => void }) {
  const weight = row.unread ? 'font-semibold' : 'font-normal'
  const sender = senderName(row.sender)
  return (
    <button
      type="button"
      id={mailRowId(row.pos)}
      aria-disabled={locked || undefined}
      // Excluded from the press motion of index.css while the row waits.
      data-disabled={locked ? '' : undefined}
      onClick={locked ? undefined : () => onOpen(row)}
      // The focus ring is drawn inside: the list's scrolling box would cut one outside.
      className={`grid min-h-12 w-full grid-cols-[1.25rem_0.875rem_9rem_minmax(0,1fr)_auto] content-center items-baseline gap-x-3 px-5 py-2.5 text-left text-row leading-[1.4] focus-visible:-outline-offset-2 @max-[32rem]:grid-cols-[1.25rem_minmax(0,1fr)_auto] @max-[32rem]:gap-x-2.5 @max-[32rem]:gap-y-1 @max-[32rem]:px-3.5 @max-[32rem]:py-3 ${
        locked ? 'cursor-default' : 'cursor-pointer pointer-fine:hover:bg-tint'
      }`}
    >
      <span className="col-start-1 row-start-1 text-end text-meta text-ink-muted tabular-nums">{row.pos}</span>
      <span className="col-start-2 row-start-1 self-center @max-[32rem]:col-start-1 @max-[32rem]:row-start-2 @max-[32rem]:justify-self-end">
        <StarIcon starred={row.starred} />
      </span>
      {row.count > 1 || row.draft ? (
        // The name alone is cut where the column is short; the count and "Draft" always show.
        <span
          className={`col-start-3 row-start-1 flex min-w-0 items-baseline gap-1.5 text-ink @max-[32rem]:col-start-2 ${weight}`}
        >
          <span className="truncate">{sender}</span>
          {row.count > 1 && (
            <span aria-hidden="true" className="shrink-0 text-meta font-normal text-ink-muted tabular-nums">
              {row.count}
            </span>
          )}
          {row.draft && <span className="shrink-0 text-meta font-normal text-ink-muted">{DRAFT_MARK}</span>}
        </span>
      ) : (
        <span className={`col-start-3 row-start-1 truncate text-ink @max-[32rem]:col-start-2 ${weight}`}>{sender}</span>
      )}
      <span
        className={`col-start-4 row-start-1 truncate text-ink-muted @max-[32rem]:col-span-2 @max-[32rem]:col-start-2 @max-[32rem]:row-start-2 ${weight}`}
      >
        {row.subject}
      </span>
      <span className="col-start-5 row-start-1 text-end text-meta whitespace-nowrap text-ink-muted tabular-nums @max-[32rem]:col-start-3">
        {row.when}
      </span>
      {row.count > 1 && <span className="sr-only">{row.count} messages.</span>}
      {row.unread && <span className="sr-only">Unread.</span>}
    </button>
  )
}

/**
 * An email open on the list, as a ladder: the quiet way back, named after the list
 * (`back`), and the position on it of what was opened (`pos`, when it was opened from one:
 * the email's, or the draft's on the Drafts tab), then the subject as the title, both
 * pinned; then its messages, newest first, each open one its sender and time over its text
 * at a reading measure, with room between the two (Messages); then, at its end, the drafts
 * that answer it, oldest first, each with its own foot (DraftCard), as in Gmail. A draft
 * opened from the Drafts tab (`arriving`) takes the focus there. A long subject wraps in
 * full: it is never cut. While the email is being read (`open` not there yet) only the way
 * back shows.
 */
export function MailOpen({
  back,
  pos,
  open,
  failure,
  arriving,
  wait,
  onBack,
  onDraft,
  leavingRef,
}: {
  back: string
  pos: { noun: 'Email' | 'Draft'; at: number } | null
  open: OpenEmail | undefined
  failure: string | null
  /** The id of the draft the person opened from the Drafts tab, drawn here; else `null`. */
  arriving: string | null
  wait: RowWait
  onBack: () => void
  /** An edit, a delete or a send of one of its drafts by hand. */
  onDraft: (draft: OpenDraft, action: 'edit' | 'delete' | 'send', fields?: DraftFields) => Promise<ChangeOutcome>
  leavingRef: RefObject<Leaving | null>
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
          <span className="truncate">{back}</span>
        </button>
        {/* Its place alone: the list may go on past the rows loaded, and Mail has no total. */}
        {pos !== null && (
          <span className="shrink-0 text-meta text-ink-muted tabular-nums">
            {pos.noun} {pos.at}
          </span>
        )}
      </div>
      {open && (
        <h3
          className="shrink-0 px-5 pt-1 pb-4 font-display text-panel-title leading-[1.3] wrap-break-word @max-[32rem]:px-3.5 @max-[32rem]:pb-3"
          id={MAIL_HEADING_ID}
          tabIndex={-1}
        >
          {open.subject}
        </h3>
      )}
      <Failure line={failure} />
      {open && (
        // Another email opened in its place starts at its top too.
        <IslandScroll key={open.ref.id} className="px-5 @max-[32rem]:px-3.5">
          <Messages messages={open.messages} />
          {open.drafts.map((draft) => (
            // Each draft keeps its own foot and form while the email is read again.
            <DraftCard
              key={draft.ref.id}
              open={draft}
              within={open.ref.id}
              failure={null}
              waiting={wait(draft.ref) !== null}
              arriving={draft.ref.id === arriving}
              onChange={(action, fields) => onDraft(draft, action, fields)}
              leavingRef={leavingRef}
            />
          ))}
        </IslandScroll>
      )}
    </>
  )
}

/**
 * The messages of an open email, in the order they come: newest first. Which fold is
 * decided once, as the email opens (MailOpen draws this anew for another email): the
 * newest and every unread one are open; an older read one is folded to one line (its
 * sender, when, and its first line), a button that opens it and folds it again. Read again
 * (on focus, after a change), the email keeps what was open and what was folded; a message
 * that arrived since is open, on top. Each message is known by its place from the oldest,
 * which a newer one does not move. A folded message opened fades its text in, and brings it
 * into sight in the island.
 */
function Messages({ messages }: { messages: MailMessage[] }) {
  const [folding] = useState(() => foldingAtOpen(messages))
  const [folded, setFolded] = useState(folding)

  return (
    <div className="flex flex-col divide-y divide-rule">
      {messages.map((message, index) => {
        const place = placeOf(messages.length, index)
        const fold = foldOf(folding, folded, place)
        return fold === 'open' ? (
          <div
            key={place}
            className="flex flex-col gap-3.5 py-5 first:pt-1 @max-[32rem]:gap-3 @max-[32rem]:py-4 @max-[32rem]:first:pt-1"
          >
            <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              <span className="text-row font-semibold">{message.who}</span>
              <span className="text-meta text-ink-muted">{message.when}</span>
            </p>
            <MessageText text={message.text} />
          </div>
        ) : (
          <Folded
            key={place}
            message={message}
            open={fold === 'opened'}
            onToggle={() => setFolded((was) => toggleFold(was, place))}
          />
        )
      })}
    </div>
  )
}

/**
 * An older read message: one line that is a button, its state read out, and under it its
 * text while it is open. The sender and when keep their place as it opens; the first line
 * gives way to the whole text. The button's background reaches a little past the text, so
 * the words keep the island's left edge. Opened by a press, the whole message is brought
 * into sight in the island's scrolling part, by the least scroll, at once (scrolling is
 * never animated, web/DESIGN.md); folded, nothing scrolls.
 */
function Folded({ message, open, onToggle }: { message: MailMessage; open: boolean; onToggle: () => void }) {
  const box = useRef<HTMLDivElement>(null)
  const pressedOpen = useRef(false)
  useEffect(() => {
    if (!open || !pressedOpen.current) return
    pressedOpen.current = false
    if (box.current) intoSight(box.current)
  }, [open])

  return (
    <div ref={box} className="flex flex-col py-1.5">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => {
          pressedOpen.current = !open
          onToggle()
        }}
        className="-mx-2 flex min-h-11 min-w-0 cursor-pointer items-baseline gap-x-2 rounded-row px-2 py-2.5 text-left pointer-fine:hover:bg-tint"
      >
        <span className="max-w-[60%] shrink-0 truncate text-row font-semibold">{message.who}</span>
        <span className="shrink-0 text-meta whitespace-nowrap text-ink-muted">{message.when}</span>
        {!open && <span className="min-w-0 flex-1 truncate text-meta text-ink-muted">{firstLine(message.text)}</span>}
      </button>
      {open && (
        <MessageText
          text={message.text}
          className="pt-1 pb-3.5 transition-[opacity,translate] duration-(--motion-base) ease-out starting:-translate-y-1 starting:opacity-0 @max-[32rem]:pb-2.5"
        />
      )}
    </div>
  )
}

/**
 * Scrolls the island's scrolling part that holds `element` by the least that shows all of
 * it ('nearest'): its end, or its top where it is taller than the part. Never upward: a
 * message just opened starts in sight.
 */
function intoSight(element: HTMLElement) {
  const scroller = element.closest<HTMLElement>('.island-scroll')
  if (!scroller) return
  const view = scroller.getBoundingClientRect()
  const it = element.getBoundingClientRect()
  const by = it.height > view.height ? it.top - view.top : it.bottom - view.bottom
  if (by > 0) scroller.scrollTop += by
}

/** Someone else's words: plain text, so no markup, link or image comes alive. */
function MessageText({ text, className }: { text: string; className?: string }) {
  const extra = className === undefined ? '' : ` ${className}`
  return <p className={`max-w-measure text-body whitespace-pre-wrap wrap-break-word${extra}`}>{text}</p>
}
