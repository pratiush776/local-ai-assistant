import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, type ListQuery } from '../core/api'
import { escapeKey, FILLED, QUIET, type ChangeOutcome } from '../core/hand'
import {
  CUT_LINE,
  debounce,
  FILE_START_CHARS,
  fileTextQuery,
  noTextLine,
  OPENER_ID,
  paragraphs,
  SCREEN_HEADING_ID,
  SCREEN_NAME,
  SEARCH_PAUSE_MS,
  spaceLine,
} from '../core/knowledge'
import { refKey, sameRef } from '../core/looks'
import {
  ABOUT_LABEL,
  fieldsOf,
  IN_SPACE,
  MOST_ADDED,
  NAME_LABEL,
  NEW_SPACE,
  NEW_SPACE_MORE,
  SPACES_TAB,
  spaceFieldId,
  type SpaceFields,
} from '../core/spaces'
import type { FileText, KnowledgeRow, OpenKnowledge, Ref } from '../core/types'
import { itemsQuery, rowsOf, useServices } from '../services'
import { PlusIcon, RowChevronIcon, SearchIcon } from './Icons'
import { IslandScroll } from './Island'
import { DownloadOriginal, FootLine, INSET, PageFoot, PageHeader, TickRow } from './KnowledgeParts'
import type { SpaceChanges } from './SpacesApp'

/*
 * The screens of a choice that take a Knowledge page's place (web/DESIGN.md, "Knowledge's
 * pages"): the things added to a space, the spaces a thing is in, a space made or edited,
 * and a file's whole text. Each has its name, its body and its own foot; Escape or Cancel
 * goes back one step and changes nothing; nothing is saved until its main button.
 */

/** A screen's frame: Escape goes back (`onClose`), but not while its change is being sent. */
function Screen({ saving = false, onClose, children }: { saving?: boolean; onClose: () => void; children: ReactNode }) {
  return (
    <div className="contents" onKeyDown={escapeKey(onClose, !saving)}>
      {children}
    </div>
  )
}

/** The focus on the screen's name as it opens. */
function useNameFocus() {
  useEffect(() => {
    document.getElementById(SCREEN_HEADING_ID)?.focus()
  }, [])
}

/** The chips of the Add knowledge screen, each a tab of Knowledge: the kind its rows keep (`null`: every one). */
const CHIPS = [
  { tab: 'all', label: 'All', kind: null },
  { tab: 'memories', label: 'Memories', kind: 'memory' },
  { tab: 'people', label: 'People', kind: 'person' },
  { tab: 'files', label: 'Files', kind: 'file' },
] as const

/**
 * "Add knowledge" to the space `space`: a search field and the chips All, Memories, People
 * and Files over rows of what Knowledge keeps, each with a round tick at its end; what is in
 * the space already is ticked, dimmed, says "In this space" and can not be unticked here.
 * Search is Knowledge's own (`?q=`), the chips its tabs; a search with a chip keeps that
 * kind. "Add n" adds the things ticked at once; "Cancel" goes back. At `MOST_ADDED`
 * ticked, the rows not ticked can not be ticked.
 */
export function AddKnowledge({
  space,
  spaces,
  onClose,
}: {
  space: OpenKnowledge
  spaces: SpaceChanges
  onClose: () => void
}) {
  const { api } = useServices()
  useNameFocus()
  const [words, setWords] = useState('')
  const [q, setQ] = useState('')
  const [chip, setChip] = useState<(typeof CHIPS)[number]>(CHIPS[0])
  const [ticked, setTicked] = useState<Ref[]>([])
  const [saving, setSaving] = useState(false)
  const [line, setLine] = useState<string | null>(null)

  const pause = useMemo(() => debounce((typed: string) => setQ(typed.trim()), SEARCH_PAUSE_MS), [])
  useEffect(() => () => pause.cancel(), [pause])

  const ask: ListQuery = q === '' ? { tab: chip.tab } : { q }
  const listed = useInfiniteQuery(itemsQuery(api, 'knowledge', ask))
  const rows = (rowsOf(listed.data) as KnowledgeRow[]).filter(
    (row) => row.kind !== 'space' && (chip.kind === null || row.kind === chip.kind),
  )
  const held = spacesHoldingThings(space)
  const end = useLoadMore(listed)

  async function add() {
    if (ticked.length === 0 || saving) return
    setSaving(true)
    setLine(null)
    const outcome = await spaces.add(space.ref, ticked)
    setSaving(false)
    if (outcome.done || outcome.close) onClose()
    else setLine(outcome.line)
  }

  return (
    <Screen saving={saving} onClose={onClose}>
      <IslandScroll busy={listed.isPlaceholderData}>
        <PageHeader id={SCREEN_HEADING_ID} title={SCREEN_NAME.add} />
        <div className={`flex flex-wrap items-center gap-2 pb-3 ${INSET}`}>
          <form
            role="search"
            onSubmit={(event) => {
              event.preventDefault()
              pause.now()
            }}
            className="flex min-h-11 min-w-0 flex-[1_1_13.75rem] items-center gap-2.5 rounded-full bg-tint px-4 text-ink-muted"
          >
            <SearchIcon />
            <input
              type="text"
              aria-label="Search"
              placeholder="Search"
              enterKeyHint="search"
              value={words}
              onChange={(event) => {
                setWords(event.target.value)
                pause.call(event.target.value)
              }}
              className="h-11 min-w-0 flex-1 bg-transparent text-row text-ink outline-none placeholder:text-ink-muted"
            />
          </form>
          <div role="group" aria-label="Show" className="flex flex-wrap gap-1.5">
            {CHIPS.map((each) => (
              <button
                key={each.tab}
                type="button"
                aria-pressed={each === chip}
                onClick={() => setChip(each)}
                className={`min-h-11 cursor-pointer rounded-full border px-4 text-chip ${
                  each === chip ? 'border-ink bg-ink font-semibold text-paper' : 'border-rule font-medium text-ink'
                }`}
              >
                {each.label}
              </button>
            ))}
          </div>
        </div>
        <ul className={`pb-2 ${INSET}`}>
          {rows.map((row) => {
            const inSpace = held.some((each) => sameRef(each, row.ref))
            const isTicked = ticked.some((each) => sameRef(each, row.ref))
            return (
              <TickRow
                key={refKey(row.ref)}
                kind={row.kind}
                title={row.title}
                line={inSpace ? IN_SPACE : row.line}
                ticked={inSpace || isTicked}
                held={inSpace}
                off={!inSpace && !isTicked && ticked.length >= MOST_ADDED}
                onToggle={() =>
                  setTicked((now) =>
                    now.some((each) => sameRef(each, row.ref))
                      ? now.filter((each) => !sameRef(each, row.ref))
                      : [...now, row.ref],
                  )
                }
              />
            )
          })}
          <li ref={end} aria-hidden="true" />
        </ul>
      </IslandScroll>
      <PageFoot>
        <button type="button" aria-disabled={ticked.length === 0 || saving || undefined} onClick={() => void add()} className={FILLED}>
          Add {ticked.length}
        </button>
        <button
          type="button"
          aria-disabled={saving || undefined}
          onClick={() => {
            if (!saving) onClose()
          }}
          className={QUIET}
        >
          Cancel
        </button>
        <FootLine line={line} />
      </PageFoot>
    </Screen>
  )
}

/** What is filed in the space `space` opened, by their refs ("In this space"). */
function spacesHoldingThings(space: OpenKnowledge): Ref[] {
  return space.sections
    .filter((section) => section.heading === IN_SPACE)
    .flatMap((section) => section.blocks.flatMap((block) => (block.type === 'links' ? block.items.map((each) => each.ref) : [])))
}

/** The next batch of a list asked for as its end comes into sight; the end is the element to watch. */
function useLoadMore(listed: { hasNextPage: boolean; isFetchingNextPage: boolean; fetchNextPage: () => Promise<unknown> }) {
  const end = useRef<HTMLLIElement>(null)
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = listed
  useEffect(() => {
    const at = end.current
    if (!at || !hasNextPage || isFetchingNextPage) return
    const observer = new IntersectionObserver((seen) => {
      if (seen.some((each) => each.isIntersecting)) void fetchNextPage()
    })
    observer.observe(at)
    return () => observer.disconnect()
  }, [hasNextPage, isFetchingNextPage, fetchNextPage])
  return end
}

/**
 * The spaces of the thing `thing` (a memory, a person, a file): every active space a row
 * with a round tick, ticked while the thing is to be in it (`ticked`, kept by the page so
 * it outlives the New space screen), then "New space…", which opens that screen. "Save" sets
 * the thing's spaces at once, once something differs; "Cancel" goes back.
 */
export function SpacesFor({
  thing,
  start,
  ticked,
  onTick,
  spaces,
  onMake,
  onClose,
}: {
  thing: OpenKnowledge
  start: Ref[]
  ticked: Ref[]
  onTick: (ticked: Ref[]) => void
  spaces: SpaceChanges
  onMake: () => void
  onClose: (line?: string | null) => void
}) {
  const { api } = useServices()
  useNameFocus()
  const listed = useInfiniteQuery(itemsQuery(api, 'knowledge', { tab: SPACES_TAB }))
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = listed
  useEffect(() => {
    if (hasNextPage && !isFetchingNextPage) void fetchNextPage()
  }, [hasNextPage, isFetchingNextPage, fetchNextPage])
  const active = (rowsOf(listed.data) as KnowledgeRow[]).filter((row) => row.archived !== true)
  const [saving, setSaving] = useState(false)
  const [line, setLine] = useState<string | null>(null)

  const differs =
    start.length !== ticked.length || start.some((each) => !ticked.some((other) => sameRef(each, other)))

  async function save() {
    if (!differs || saving) return
    setSaving(true)
    setLine(null)
    const outcome = await spaces.place(thing.ref, ticked, start)
    setSaving(false)
    if (outcome.done) onClose()
    else if (outcome.close) onClose(outcome.line)
    else setLine(outcome.line)
  }

  return (
    <Screen saving={saving} onClose={onClose}>
      <IslandScroll>
        <PageHeader
          id={SCREEN_HEADING_ID}
          title={thing.kind === 'memory' ? 'Spaces for this memory' : `Spaces for ${thing.title}`}
        />
        <ul aria-busy={listed.data === undefined || undefined} className={`pb-2 ${INSET}`}>
          {listed.isError && active.length === 0 && (
            <li className="border-t border-rule py-3 text-meta text-ink-muted">Couldn&rsquo;t read your spaces.</li>
          )}
          {active.map((row) => (
            <TickRow
              key={refKey(row.ref)}
              kind="space"
              title={row.title}
              line={spaceLine(row.line)}
              ticked={ticked.some((each) => sameRef(each, row.ref))}
              onToggle={() =>
                onTick(
                  ticked.some((each) => sameRef(each, row.ref))
                    ? ticked.filter((each) => !sameRef(each, row.ref))
                    : [...ticked, row.ref],
                )
              }
            />
          ))}
          <li className="border-t border-rule">
            <button
              type="button"
              id={OPENER_ID.make}
              aria-disabled={saving || undefined}
              onClick={() => {
                if (!saving) onMake()
              }}
              className="-mx-2 grid min-h-13 w-[calc(100%+1rem)] cursor-pointer grid-cols-[1.125rem_minmax(0,1fr)_0.875rem] items-center gap-x-3 rounded-row px-2 py-3 text-left text-row font-semibold text-ink pointer-fine:hover:bg-tint @max-[32rem]:gap-x-2.5"
            >
              <span className="flex justify-center text-ink-muted">
                <PlusIcon />
              </span>
              {NEW_SPACE_MORE}
              <span className="text-ink-muted">
                <RowChevronIcon />
              </span>
            </button>
          </li>
        </ul>
      </IslandScroll>
      <PageFoot>
        <button type="button" aria-disabled={!differs || saving || undefined} onClick={() => void save()} className={FILLED}>
          Save
        </button>
        <button
          type="button"
          aria-disabled={saving || undefined}
          onClick={() => {
            if (!saving) onClose()
          }}
          className={QUIET}
        >
          Cancel
        </button>
        <FootLine line={line} />
      </PageFoot>
    </Screen>
  )
}

/** A field's line breaks, as one line: what a space is for is kept as one line. */
const oneLine = (text: string) => text.replace(/\r?\n/g, ' ')

/**
 * A space's form, a screen of its own: "New space" (`space` none: "Create") or "Edit
 * <name>" ("Save", off until a field differs from the space's): its name, one line, and
 * what it is for, in a box three lines tall that wraps. The focus starts in the name. A
 * refusal about a field is said under that field,
 * the field flagged and the focus put in it; any other under the buttons. `form` names the
 * fields' ids.
 */
export function SpaceFormScreen({
  form,
  space,
  onSave,
  onClose,
}: {
  form: string
  space?: OpenKnowledge
  onSave: (fields: SpaceFields) => Promise<ChangeOutcome>
  onClose: () => void
}) {
  const id = spaceFieldId(form)
  const [start] = useState<SpaceFields>(() => (space ? fieldsOf(space) : { name: '', description: '' }))
  const [fields, setFields] = useState<SpaceFields>(start)
  // A space edited is saved only once something differs; a space made, always.
  const differs = !space || fields.name !== start.name || fields.description !== start.description
  const [saving, setSaving] = useState(false)
  const [line, setLine] = useState<string | null>(null)
  const [flagged, setFlagged] = useState<keyof SpaceFields | null>(null)
  const nameId = id('name')
  useEffect(() => {
    document.getElementById(nameId)?.focus()
  }, [nameId])

  async function save() {
    if (saving || !differs) return
    setSaving(true)
    setLine(null)
    setFlagged(null)
    const outcome = await onSave(fields)
    setSaving(false)
    if (outcome.done || outcome.close) return
    setLine(outcome.line)
    const field = outcome.field === 'name' || outcome.field === 'description' ? outcome.field : null
    setFlagged(field)
    if (field !== null) document.getElementById(id(field))?.focus()
  }

  const said = (field: keyof SpaceFields) =>
    flagged === field && line !== null ? (
      <p id={id(`${field}-line`)} role="status" className="text-meta text-ink-muted">
        {line}
      </p>
    ) : null
  const box =
    'w-full rounded-row border border-rule bg-transparent px-3.5 text-row text-ink aria-invalid:border-ink'
  return (
    <Screen saving={saving} onClose={onClose}>
      <IslandScroll>
        <PageHeader id={SCREEN_HEADING_ID} title={space ? `Edit ${space.title}` : NEW_SPACE} />
        <form
          id={id('form')}
          onSubmit={(event) => {
            event.preventDefault()
            void save()
          }}
          className={`flex flex-col gap-4 pb-5 ${INSET}`}
        >
          <div className="flex flex-col gap-1.5">
            <label htmlFor={id('name')} className="text-meta font-medium text-ink-muted">
              {NAME_LABEL}
            </label>
            <input
              id={id('name')}
              type="text"
              value={fields.name}
              aria-invalid={flagged === 'name' || undefined}
              aria-describedby={flagged === 'name' && line !== null ? id('name-line') : undefined}
              onChange={(event) => setFields({ ...fields, name: oneLine(event.target.value) })}
              className={`h-12 ${box}`}
            />
            {said('name')}
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor={id('description')} className="text-meta font-medium text-ink-muted">
              {ABOUT_LABEL}
            </label>
            <textarea
              id={id('description')}
              rows={3}
              value={fields.description}
              placeholder={space ? undefined : 'Check-ups, my knee, and training for a 10K in April.'}
              aria-invalid={flagged === 'description' || undefined}
              aria-describedby={flagged === 'description' && line !== null ? id('description-line') : undefined}
              onChange={(event) => setFields({ ...fields, description: oneLine(event.target.value) })}
              // Enter saves, as in the name: what it is for is one line that wraps.
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault()
                  void save()
                }
              }}
              className={`resize-y py-3 leading-normal placeholder:text-ink-muted ${box}`}
            />
            {said('description')}
          </div>
        </form>
      </IslandScroll>
      <PageFoot>
        <button type="submit" form={id('form')} aria-disabled={saving || !differs || undefined} className={FILLED}>
          {space ? 'Save' : 'Create'}
        </button>
        <button
          type="button"
          aria-disabled={saving || undefined}
          onClick={() => {
            if (!saving) onClose()
          }}
          className={QUIET}
        >
          Cancel
        </button>
        <FootLine line={flagged === null ? line : null} />
      </PageFoot>
    </Screen>
  )
}

/**
 * A file's whole text, as reading text under its name (`GET …/text`, no limit; the text
 * of the page's card when that was the whole of it, not asked for again), and its foot:
 * "Download original", the bytes as they were added. A text cut at its most ends with a
 * quiet line that says so.
 */
export function FileTextScreen({ file, onClose }: { file: OpenKnowledge; onClose: () => void }) {
  const { api } = useServices()
  const queryClient = useQueryClient()
  useNameFocus()
  const start = fileTextQuery(api.fileText, file, FILE_START_CHARS)
  const text = useQuery({
    ...fileTextQuery(api.fileText, file, null),
    initialData: () => {
      const held = queryClient.getQueryData<FileText>(start.queryKey)
      return held && !held.cut ? held : undefined
    },
  })
  return (
    <Screen onClose={onClose}>
      <PageHeader id={SCREEN_HEADING_ID} title={file.title} />
      <IslandScroll busy={text.isPending} className="border-t border-rule">
        {text.data ? (
          <div className="flex max-w-[38.75rem] flex-col gap-2.5 px-5 pt-4.5 pb-4 text-passage leading-[1.6] @max-[32rem]:px-3.5">
            {paragraphs(text.data.text).map((part, at) => (
              <p key={at} className="whitespace-pre-wrap wrap-break-word">
                {part}
              </p>
            ))}
            {text.data.cut && <p className="text-meta text-ink-muted">{CUT_LINE}</p>}
          </div>
        ) : text.isError ? (
          <p className={`pt-4.5 pb-4 text-row text-ink-muted ${INSET}`}>
            {noTextLine(text.error instanceof ApiError ? text.error.error : null)}
          </p>
        ) : (
          <div className="h-40" />
        )}
      </IslandScroll>
      <PageFoot>
        <DownloadOriginal file={file.ref} />
      </PageFoot>
    </Screen>
  )
}
