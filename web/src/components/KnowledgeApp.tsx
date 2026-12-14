import { useEffect, useMemo, useReducer, useRef, useState } from 'react'
import {
  ADD_FILE,
  chatDay,
  debounce,
  DELETED_CHAT,
  ERASE_LINE,
  ERASE_QUESTION,
  FILE_KINDS,
  ITEM_HEADING_ID,
  KIND_LABEL,
  KNOWLEDGE_BACK_ID,
  knowledgeLinkId,
  knowledgeRowId,
  progressShare,
  SEARCH_PAUSE_MS,
  SEARCH_WORDS,
  shortDate,
} from '../core/knowledge'
import {
  DANGER,
  escapeKey,
  FILLED,
  FOOT_AT_START,
  footAfter,
  ownPress,
  QUIET,
  type ChangeOutcome,
  type Foot,
} from '../core/hand'
import { ADD_TO_SPACE, ADD_TO_SPACE_ID, NEW_SPACE, NEW_SPACE_ID, SEARCH_SPACES, type SpaceFields } from '../core/spaces'
import { chatTitle } from '../core/time'
import type { ChatBlock, KnowledgeBlock, KnowledgeRow, LinesBlock, LinksBlock, OpenKnowledge, Ref } from '../core/types'
import { useRowsArrive } from '../theme/motion'
import { Failure, WaitingLine } from './AppList'
import type { RowWait } from './AppShell'
import { BackBar } from './BackBar'
import { ChevronRightIcon, EraseIcon, ItemIcon, PencilIcon, PlusIcon, SearchIcon } from './Icons'
import { IslandScroll } from './Island'
import { SwapLabel } from './RowControls'
import { SpaceForm, SpacePicker, type SpaceChanges } from './SpacesApp'

/*
 * Knowledge's own parts of the island (AppShell.tsx draws the rest): the search box, the
 * rows of the list, and an item opened, drawn from its sections and blocks whatever its
 * kind. Every part keeps the shell's side inset, so the search box, the rows and the item
 * share one left edge. The words of a memory, a person's notes and a file's name are shown
 * as plain text, never markup.
 */

/**
 * The search box over the list. It holds the person's words as typed, and searches with
 * them after a pause in typing (`SEARCH_PAUSE_MS`), or at once on Enter; emptied, the tab
 * it was searched from comes back (`onClear`). The focus stays in it as the list changes. It
 * takes the list's own search words (`q`) only when they differ from its own, trimmed (an
 * island drawn again shows the words it was left with).
 */
function KnowledgeSearch({
  q,
  words: named = SEARCH_WORDS,
  onSearch,
  onClear,
}: {
  q: string | null
  /** The box's name and placeholder. */
  words?: string
  onSearch: (query: string) => void
  onClear: () => void
}) {
  const [words, setWords] = useState(q ?? '')
  const [searched, setSearched] = useState(q)
  if (q !== searched) {
    setSearched(q)
    if ((q ?? '') !== words.trim()) setWords(q ?? '')
  }

  // The words wait with the handlers of their own drawing: a search is always the newest.
  const pause = useMemo(
    () =>
      debounce((typed: { words: string; onSearch: (query: string) => void; onClear: () => void }) => {
        const trimmed = typed.words.trim()
        if (trimmed === '') typed.onClear()
        else typed.onSearch(trimmed)
      }, SEARCH_PAUSE_MS),
    [],
  )
  useEffect(() => () => pause.cancel(), [pause])

  return (
    <form
      role="search"
      onSubmit={(event) => {
        event.preventDefault()
        pause.call({ words, onSearch, onClear })
        pause.now()
      }}
      className="flex min-h-11 min-w-0 flex-1 items-center gap-2.5 rounded-full bg-tint px-4 text-ink-muted"
    >
      <SearchIcon />
      <input
        type="search"
        aria-label={named}
        placeholder={named}
        enterKeyHint="search"
        value={words}
        onChange={(event) => {
          setWords(event.target.value)
          pause.call({ words: event.target.value, onSearch, onClear })
        }}
        // The browser's own clear button is off: it brings a colour of its own.
        className="min-w-0 flex-1 bg-transparent py-2.5 text-message text-ink outline-none placeholder:text-ink-muted [&::-webkit-search-cancel-button]:appearance-none"
      />
    </form>
  )
}

/**
 * The row over Knowledge's list: the search box, and "Add a file" beside it, a quiet pill
 * that opens the system's file picker for one file of a kind Splash reads (`FILE_KINDS`).
 * Where the island is narrow the pill is its icon alone, still named. While the file is
 * sent the pill is busy and takes no press. The file picked is handed to `onAdd`, and the
 * picker forgets it, so the same file can be picked again. On the Spaces tab (`spaces`)
 * the box searches the spaces, and "New space" takes the pill's place: it opens the form
 * that makes one, in place under the row; made or cancelled, the form closes.
 */
export function KnowledgeLead({
  q,
  adding,
  onSearch,
  onClear,
  onAdd,
  spaces,
}: {
  q: string | null
  adding: boolean
  onSearch: (query: string) => void
  onClear: () => void
  onAdd: (file: File) => void
  /** On the Spaces tab: how a space is made. */
  spaces?: { make: (fields: SpaceFields) => Promise<ChangeOutcome> }
}) {
  const picker = useRef<HTMLInputElement>(null)
  const [making, setMaking] = useState(false)
  const newSpace = useRef<HTMLButtonElement>(null)
  // Cancelled, the focus is back on "New space"; made, the island hands it to the new row.
  const [cancelled, setCancelled] = useState(0)
  useEffect(() => {
    if (cancelled > 0) newSpace.current?.focus()
  }, [cancelled])
  if (spaces) {
    return (
      <>
        <div className="mx-5 mt-2 flex shrink-0 items-center gap-2 @max-[32rem]:mx-3.5 @max-[32rem]:mt-1.5">
          <KnowledgeSearch q={q} words={SEARCH_SPACES} onSearch={onSearch} onClear={onClear} />
          <button
            ref={newSpace}
            id={NEW_SPACE_ID}
            type="button"
            aria-expanded={making}
            onClick={() => setMaking(!making)}
            className={`${QUIET} shrink-0 whitespace-nowrap @max-[32rem]:w-11 @max-[32rem]:justify-center @max-[32rem]:px-0`}
          >
            <PlusIcon />
            <span className="@max-[32rem]:sr-only">{NEW_SPACE}</span>
          </button>
        </div>
        {making && (
          <div className="mx-5 mt-2 shrink-0 @max-[32rem]:mx-3.5">
            <SpaceForm
              form="new-space"
              label={NEW_SPACE}
              onSave={async (fields) => {
                const outcome = await spaces.make(fields)
                if (outcome.done) setMaking(false)
                return outcome
              }}
              onCancel={() => {
                setMaking(false)
                setCancelled((n) => n + 1)
              }}
            />
          </div>
        )}
      </>
    )
  }
  return (
    <div className="mx-5 mt-2 flex shrink-0 items-center gap-2 @max-[32rem]:mx-3.5 @max-[32rem]:mt-1.5">
      <KnowledgeSearch q={q} onSearch={onSearch} onClear={onClear} />
      <button
        type="button"
        aria-disabled={adding || undefined}
        aria-busy={adding || undefined}
        // Excluded from the press motion of index.css while it is busy.
        data-disabled={adding ? '' : undefined}
        onClick={() => {
          if (!adding) picker.current?.click()
        }}
        className={`${QUIET} shrink-0 whitespace-nowrap @max-[32rem]:w-11 @max-[32rem]:justify-center @max-[32rem]:px-0`}
      >
        <span className={adding ? 'flex items-center gap-2 animate-ebb motion-reduce:animate-none' : 'flex items-center gap-2'}>
          <PlusIcon />
          <span className="@max-[32rem]:sr-only">{ADD_FILE}</span>
        </span>
      </button>
      <input
        ref={picker}
        type="file"
        accept={FILE_KINDS.join(',')}
        tabIndex={-1}
        aria-hidden="true"
        className="hidden"
        onChange={(event) => {
          const [file] = event.target.files ?? []
          event.target.value = ''
          if (file) onAdd(file)
        }}
      />
    </div>
  )
}

/**
 * The items of the list, each a button that opens it, each row marked with its position
 * (AppList). One row shape for every kind: its kind's icon, its title (a memory's words may
 * take two lines, then are cut; a name one line), one muted line, and its date at the
 * right. A file being read has a thin line under its words that fills by its passages read
 * (none while their number is not known). A row a waiting question is about takes no
 * press, and says so under it. A new list's rows, and a batch's, come in (useRowsArrive);
 * `name` is the list's.
 */
export function KnowledgeRows({
  rows,
  name,
  wait,
  onOpen,
}: {
  rows: KnowledgeRow[]
  name: string
  wait: RowWait
  onOpen: (row: KnowledgeRow) => void
}) {
  const list = useRef<HTMLUListElement>(null)
  useRowsArrive(list, name)
  // Dated by the moment the rows were first drawn, as the new-chat screen's greeting is.
  const [now] = useState(() => new Date())
  return (
    <ul ref={list}>
      {rows.map((row) => {
        const waiting = wait(row.ref)
        const share = row.progress && progressShare(row.progress)
        return (
          <li key={`${row.ref.kind}:${row.ref.id}`} className={`border-t border-rule ${waiting ? 'bg-tint' : ''}`} data-row={row.pos}>
            <button
              type="button"
              id={knowledgeRowId(row.pos)}
              aria-disabled={waiting ? true : undefined}
              // Excluded from the press motion of index.css while the row waits.
              data-disabled={waiting ? '' : undefined}
              onClick={waiting ? undefined : () => onOpen(row)}
              // The focus ring is drawn inside: the list's scrolling box would cut one outside.
              className={`grid min-h-14 w-full grid-cols-[1.125rem_minmax(0,1fr)_auto] items-start gap-x-3.5 px-5 py-3 text-left text-row leading-[1.4] focus-visible:-outline-offset-2 @max-[32rem]:gap-x-2.5 @max-[32rem]:px-3.5 ${
                waiting ? 'cursor-default' : 'cursor-pointer pointer-fine:hover:bg-tint'
              }`}
            >
              <span className="mt-px text-ink-muted">
                <ItemIcon kind={row.kind} />
              </span>
              <span className="flex min-w-0 flex-col gap-0.5">
                <span className="sr-only">{KIND_LABEL[row.kind] ?? ''}: </span>
                <span
                  className={`font-medium text-ink ${row.kind === 'memory' ? 'line-clamp-2 wrap-break-word' : 'truncate'}`}
                >
                  {row.title}
                </span>
                {row.line !== '' && <span className="truncate text-meta text-ink-muted">{row.line}</span>}
                {share !== null && (
                  // Fills by passages read: scaled from its left edge, so only the transform moves.
                  <span aria-hidden="true" className="mt-1.5 block h-1 max-w-96 overflow-hidden rounded-full bg-rule">
                    <span
                      className="block h-full origin-left rounded-full bg-ink-muted transition-[scale] duration-(--motion-base) ease-out"
                      style={{ scale: `${share} 1` }}
                    />
                  </span>
                )}
              </span>
              <span className="pt-px text-end text-meta whitespace-nowrap text-ink-muted tabular-nums">
                {row.date !== null && shortDate(row.date, now)}
              </span>
            </button>
            {waiting && (
              <WaitingLine
                onGoTo={waiting.onGoTo}
                className="-mt-1.5 ps-[3.375rem] pe-5 pb-1 @max-[32rem]:ps-[2.375rem] @max-[32rem]:pe-3.5"
              />
            )}
          </li>
        )
      })}
    </ul>
  )
}

interface OpenProps {
  /** The words of the way back: the item it was opened from, or the app's name at the list's. */
  back: string
  /** The item, once it is read. */
  open: OpenKnowledge | undefined
  failure: string | null
  /** The person has just opened it: its heading takes the focus once it is drawn. */
  arriving: boolean
  onBack: () => void
  /** A link of the item followed: that item opens, this one (`from`, its title) on the way back. */
  onFollow: (ref: Ref, from: string) => void
  onOpenChat: (threadId: string) => void
  /** A change of a memory by hand (`.../act`), answered with how it was taken. */
  onChange: (action: 'correct' | 'erase', text?: string) => Promise<ChangeOutcome>
  /** How the item is filed into a space by hand; none: it is not offered. */
  spaces?: SpaceChanges
}

/**
 * A Knowledge item opened, the same for every kind: the quiet way back, named after the
 * item it was opened from (or the app, at the list's), with its kind at the right; its
 * title and subtitle, pinned; then its sections, which scroll. Under them, for an item
 * with actions (a memory), the foot: "Correct" and "Erase". "Correct" turns the title into
 * a text field holding the words, with "Save" and "Cancel" in the foot and the line of a
 * refusal under the field; "Erase" asks to confirm in place (filled in the danger colour,
 * "Correct" turned "Cancel"), and a second, separate press of it erases. An item that is
 * filed into spaces (a memory, a person, a file) has "Add to a space" in its foot, which
 * opens its list of spaces in place (SpacePicker); the spaces it is in are its "Spaces"
 * section. While the item is being read only the way back shows.
 */
export function KnowledgeOpen({ back, open, failure, arriving, onBack, onFollow, onOpenChat, onChange, spaces }: OpenProps) {
  const [foot, dispatch] = useReducer(footAfter<string>, FOOT_AT_START)
  const [picking, setPicking] = useState(false)
  const addButton = useRef<HTMLButtonElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const field = useRef<HTMLTextAreaElement>(null)
  const correctButton = useRef<HTMLButtonElement>(null)
  const eraseButton = useRef<HTMLButtonElement>(null)

  // Opened by the person, the item's heading takes the focus as soon as it is drawn.
  const drawn = open !== undefined
  useEffect(() => {
    if (arriving && drawn) heading.current?.focus()
  }, [arriving, drawn])

  // The focus follows the foot: into the field, onto Erase (filled to confirm), and back to
  // the button that opened either when it closes.
  const lastMode = useRef<Foot['mode']>(foot.mode)
  useEffect(() => {
    const was = lastMode.current
    lastMode.current = foot.mode
    if (was === foot.mode) return
    if (foot.mode === 'correcting') {
      const box = field.current
      box?.focus()
      box?.setSelectionRange(box.value.length, box.value.length)
    } else if (foot.mode === 'erasing') {
      eraseButton.current?.focus()
    } else if (was === 'correcting') {
      correctButton.current?.focus()
    } else {
      eraseButton.current?.focus()
    }
  }, [foot.mode])

  async function send(action: 'correct' | 'erase', text?: string) {
    if (foot.mode === 'actions' || foot.saving) return
    dispatch({ type: 'send' })
    dispatch({ type: 'answer', outcome: await onChange(action, text) })
  }

  const can = (action: string) => open?.actions.includes(action) ?? false
  const correcting = foot.mode === 'correcting' ? foot : null
  const erasing = foot.mode === 'erasing' ? foot : null
  const files = spaces !== undefined && can('file')
  // The list of spaces closes as the foot changes (a correction, the confirm of an erase).
  if (picking && foot.mode !== 'actions') setPicking(false)
  const closePicker = () => {
    setPicking(false)
    addButton.current?.focus()
  }

  return (
    <>
      <BackBar id={KNOWLEDGE_BACK_ID} back={back} onBack={onBack}>
        {open && (
          <span className="flex shrink-0 items-center gap-2 text-meta text-ink-muted">
            <ItemIcon kind={open.kind} />
            {KIND_LABEL[open.kind] ?? ''}
          </span>
        )}
      </BackBar>
      {open && (
        <div className="flex shrink-0 flex-col gap-1 px-5 pt-1 pb-4 @max-[32rem]:px-3.5 @max-[32rem]:pb-3">
          {correcting ? (
            <>
              <textarea
                ref={field}
                aria-label="The memory's words"
                aria-describedby={correcting.line ? 'correct-line' : undefined}
                value={correcting.draft}
                rows={2}
                onChange={(event) => dispatch({ type: 'edit', draft: event.target.value })}
                className="field-sizing-content max-h-[calc(6lh+1.25rem)] min-h-[calc(2lh+1.25rem)] w-full resize-none rounded-row border border-rule bg-transparent px-3.5 py-2.5 text-message text-ink"
              />
              {correcting.line !== null && (
                <p id="correct-line" role="status" className="text-meta text-ink-muted">
                  {correcting.line}
                </p>
              )}
            </>
          ) : (
            <h3
              ref={heading}
              id={ITEM_HEADING_ID}
              tabIndex={-1}
              className="font-display text-panel-title leading-[1.3] wrap-break-word"
            >
              {open.title}
            </h3>
          )}
          {open.subtitle !== null && <p className="text-meta text-ink-muted">{open.subtitle}</p>}
        </div>
      )}
      <Failure line={failure} />
      {open && (
        <IslandScroll className="px-5 @max-[32rem]:px-3.5">
          <Sections sections={open.sections} onFollow={(ref) => onFollow(ref, open.title)} onOpenChat={onOpenChat} />
        </IslandScroll>
      )}
      {/* The confirm is said as it comes: always there, empty until then, so it is heard. */}
      <p aria-live="polite" className="sr-only">
        {foot.mode === 'erasing' ? ERASE_QUESTION : ''}
      </p>
      {open && (can('correct') || can('erase') || files) && (
        <div className="shrink-0 border-t border-rule px-5 pt-4 pb-1 @max-[32rem]:px-3.5 @max-[32rem]:pt-3">
          {picking && spaces && <SpacePicker item={open} spaces={spaces} onClose={closePicker} />}
          {correcting ? (
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                aria-disabled={correcting.saving || undefined}
                onClick={() => void send('correct', correcting.draft)}
                className={FILLED}
              >
                Save
              </button>
              <button
                type="button"
                aria-disabled={correcting.saving || undefined}
                onClick={() => {
                  if (!correcting.saving) dispatch({ type: 'cancel' })
                }}
                className={QUIET}
              >
                Cancel
              </button>
            </div>
          ) : (
            // The actions, and the confirm before an erase in their place: Erase filled in
            // the danger colour, the focus on it, "Cancel" where "Correct" was (after Erase
            // when there is no Correct); nothing moves and no words are added. The group
            // holds the question, the memory's words (in sight above, as its heading) and
            // what erasing does, for a screen reader. Escape, or Cancel, keeps the memory
            // and leaves the island open.
            <div
              role={erasing ? 'group' : undefined}
              aria-labelledby={erasing ? 'erase-question' : undefined}
              aria-describedby={erasing ? 'erase-line' : undefined}
              onKeyDown={escapeKey(() => dispatch({ type: 'cancel' }), erasing !== null)}
            >
              {erasing && (
                <>
                  <span id="erase-question" className="sr-only">
                    {ERASE_QUESTION}
                  </span>
                  <span id="erase-line" className="sr-only">
                    {`${open.title} ${ERASE_LINE}`}
                  </span>
                </>
              )}
              <div className="flex flex-wrap gap-2">
                {can('correct') && (
                  <button
                    ref={correctButton}
                    type="button"
                    aria-disabled={erasing?.saving || undefined}
                    onClick={() => dispatch(erasing ? { type: 'cancel' } : { type: 'correct', text: open.title })}
                    className={QUIET}
                  >
                    <SwapLabel swapped={erasing !== null} to="Cancel">
                      <PencilIcon />
                      Correct
                    </SwapLabel>
                  </button>
                )}
                {can('erase') && (
                  <button
                    ref={eraseButton}
                    type="button"
                    aria-disabled={erasing?.saving || undefined}
                    {...ownPress(() => {
                      if (erasing) void send('erase')
                      else dispatch({ type: 'erase' })
                    })}
                    className={erasing ? DANGER : QUIET}
                  >
                    <EraseIcon />
                    Erase
                  </button>
                )}
                {erasing && !can('correct') && (
                  <button
                    type="button"
                    aria-disabled={erasing.saving || undefined}
                    onClick={() => dispatch({ type: 'cancel' })}
                    className={QUIET}
                  >
                    Cancel
                  </button>
                )}
                {files && (
                  <button
                    ref={addButton}
                    id={ADD_TO_SPACE_ID}
                    type="button"
                    aria-expanded={picking}
                    aria-disabled={erasing !== null || undefined}
                    onClick={() => {
                      if (erasing === null) setPicking(!picking)
                    }}
                    className={QUIET}
                  >
                    <PlusIcon />
                    {ADD_TO_SPACE}
                  </button>
                )}
              </div>
              {erasing ? (
                // Said as it comes: always there, empty until then, so it is heard.
                <p role="status" className="pt-2 text-meta text-ink-muted empty:hidden">
                  {erasing.line ?? ''}
                </p>
              ) : (
                foot.line !== null && (
                  <p role="status" className="pt-2 text-meta text-ink-muted">
                    {foot.line}
                  </p>
                )
              )}
            </div>
          )}
        </div>
      )}
    </>
  )
}

/**
 * An item's sections, each its heading and its blocks. A block of a type the page does not
 * know is left out, and a section left with none is left out whole.
 */
export function Sections({
  sections,
  onFollow,
  onOpenChat,
}: {
  sections: OpenKnowledge['sections']
  onFollow: (ref: Ref) => void
  onOpenChat: (threadId: string) => void
}) {
  return (
    <div className="flex flex-col">
      {sections.map((section, index) => {
        const blocks = section.blocks.filter(known)
        if (blocks.length === 0) return null
        return (
          <section key={index} className="flex flex-col pb-2">
            <h4 className="pt-3 pb-2 text-label text-ink-muted">{section.heading}</h4>
            {blocks.map((block, at) => (
              <Block key={at} block={block} onFollow={onFollow} onOpenChat={onOpenChat} />
            ))}
          </section>
        )
      })}
    </div>
  )
}

const BLOCK_TYPES: readonly string[] = ['text', 'lines', 'links', 'chat'] satisfies KnowledgeBlock['type'][]

/** Whether the page knows how to draw `block`. */
const known = (block: KnowledgeBlock): boolean => BLOCK_TYPES.includes(block.type)

function Block({
  block,
  onFollow,
  onOpenChat,
}: {
  block: KnowledgeBlock
  onFollow: (ref: Ref) => void
  onOpenChat: (threadId: string) => void
}) {
  switch (block.type) {
    case 'text':
      return <p className="border-t border-rule py-3 text-row leading-[1.45] whitespace-pre-wrap wrap-break-word">{block.text}</p>
    case 'lines':
      return <Lines rows={block.rows} />
    case 'links':
      return <Links items={block.items} onFollow={onFollow} />
    case 'chat':
      return <Chat block={block} onOpenChat={onOpenChat} />
    default:
      return null
  }
}

/**
 * Label and value rows: the label in a narrow muted column, the value, and its state muted
 * at the right (under the value where the island is narrow).
 */
function Lines({ rows }: { rows: LinesBlock['rows'] }) {
  return (
    <dl>
      {rows.map((row, index) => (
        <div
          key={index}
          className="grid grid-cols-[5rem_minmax(0,1fr)_auto] items-baseline gap-x-3 border-t border-rule py-3 text-row leading-[1.4] @max-[32rem]:grid-cols-[5rem_minmax(0,1fr)] @max-[32rem]:gap-y-0.5"
        >
          <dt className="text-meta text-ink-muted">{row.label}</dt>
          <dd className="wrap-break-word">{row.value}</dd>
          {row.state !== null && (
            <dd className="text-end text-meta text-ink-muted @max-[32rem]:col-start-2 @max-[32rem]:text-start">
              {row.state}
            </dd>
          )}
        </div>
      ))}
    </dl>
  )
}

/** Other items, each a button that opens it in the island: its kind's icon, its title, and its line, muted. */
function Links({ items, onFollow }: { items: LinksBlock['items']; onFollow: (ref: Ref) => void }) {
  return (
    <ul>
      {items.map((item) => (
        <li key={`${item.ref.kind}:${item.ref.id}`} className="border-t border-rule py-1">
          <button
            type="button"
            id={knowledgeLinkId(item.ref)}
            onClick={() => onFollow(item.ref)}
            className="-mx-2 grid min-h-11 w-[calc(100%+1rem)] cursor-pointer grid-cols-[1.125rem_minmax(0,1fr)] items-start gap-x-3 rounded-row px-2 py-2 text-left text-row leading-[1.4] pointer-fine:hover:bg-tint @max-[32rem]:gap-x-2.5"
          >
            <span className="mt-px text-ink-muted">
              <ItemIcon kind={item.ref.kind} />
            </span>
            <span className="flex min-w-0 flex-col gap-0.5">
              <span className="wrap-break-word text-ink">{item.title}</span>
              {item.line !== '' && <span className="text-meta wrap-break-word text-ink-muted">{item.line}</span>}
            </span>
          </button>
        </li>
      ))}
    </ul>
  )
}

/**
 * The chat a memory came from: its title and its day, and "Open chat", which goes to it;
 * a chat that was deleted is said in words, with no way to it.
 */
function Chat({ block, onOpenChat }: { block: ChatBlock; onOpenChat: (threadId: string) => void }) {
  return (
    <div className="grid grid-cols-[1.125rem_minmax(0,1fr)_auto] items-center gap-x-3 border-t border-rule py-1.5 text-row leading-[1.4] @max-[32rem]:gap-x-2.5">
      <span className="text-ink-muted">
        <ItemIcon kind="chat" />
      </span>
      {block.exists ? (
        <>
          <span className="flex min-w-0 flex-col gap-0.5 py-1.5">
            <span className="wrap-break-word text-ink">{chatTitle(block.title ?? '')}</span>
            {block.date !== null && <span className="text-meta text-ink-muted">A chat on {chatDay(block.date)}</span>}
          </span>
          <button
            type="button"
            onClick={() => onOpenChat(block.thread_id)}
            className="flex min-h-11 cursor-pointer items-center gap-1 rounded-full px-3 text-meta font-medium whitespace-nowrap text-ink-muted pointer-fine:hover:bg-tint pointer-fine:hover:text-ink"
          >
            Open chat
            <ChevronRightIcon />
          </button>
        </>
      ) : (
        <span className="col-span-2 py-3 text-ink-muted">{DELETED_CHAT}</span>
      )}
    </div>
  )
}
