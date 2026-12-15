import { useEffect, useMemo, useRef, useState } from 'react'
import {
  ADD_FILE,
  debounce,
  FILE_KINDS,
  KIND_LABEL,
  knowledgeRowId,
  progressShare,
  SEARCH_PAUSE_MS,
  SEARCH_WORDS,
  shortDate,
} from '../core/knowledge'
import { QUIET, type ChangeOutcome } from '../core/hand'
import { NEW_SPACE, NEW_SPACE_ID, SEARCH_SPACES, type SpaceFields } from '../core/spaces'
import type { KnowledgeRow } from '../core/types'
import { useRowsArrive } from '../theme/motion'
import { WaitingLine } from './AppList'
import type { RowWait } from './AppShell'
import { ItemIcon, PlusIcon, SearchIcon } from './Icons'
import { SpaceForm } from './SpacesApp'

/*
 * Knowledge's list in the island (AppShell.tsx draws the rest): the search box and the
 * rows of the list. An item opened is a page of its own (KnowledgePage.tsx). Every part
 * keeps the shell's side inset, so the search box and the rows share one left edge.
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
