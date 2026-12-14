import { useEffect, useRef, useState } from 'react'
import { useInfiniteQuery } from '@tanstack/react-query'
import { DANGER, escapeKey, ownPress, QUIET, type ChangeOutcome } from '../core/hand'
import { ITEM_HEADING_ID, KIND_LABEL, KNOWLEDGE_BACK_ID, knowledgeLinkId } from '../core/knowledge'
import { refKey, sameRef } from '../core/looks'
import {
  ABOUT_LABEL,
  DELETE_QUESTION,
  fieldsOf,
  GROUP_HEADING,
  NAME_LABEL,
  NEW_SPACE,
  NEW_SPACE_MORE,
  SPACE_EDIT_ID,
  SPACES_TAB,
  spaceFieldId,
  spacesHolding,
  type SpaceFields,
} from '../core/spaces'
import type { KnowledgeRow, LinksBlock, OpenKnowledge, Ref } from '../core/types'
import { itemsQuery, rowsOf, useServices } from '../services'
import { Failure } from './AppList'
import { BackBar } from './BackBar'
import { CheckIcon, EraseIcon, ItemIcon, PencilIcon, PlusIcon } from './Icons'
import { IslandScroll } from './Island'
import { SwapLabel } from './RowControls'
import { RowEdit, type RowField } from './RowEdit'

/*
 * Knowledge's spaces in the island (web/API.md, "Spaces"; web/DESIGN.md, "Knowledge's
 * spaces"): the form that makes one, a space opened with its foot, and a thing's list of
 * spaces it is filed into by hand. Every change goes through the island's hand changes
 * (useHandChanges), which say how it was taken.
 */

/** The changes of spaces made by hand, each answered with how it was taken. */
export interface SpaceChanges {
  /** The space open edited (`fields`), archived, brought back or deleted. */
  change: (action: 'edit' | 'archive' | 'restore' | 'delete', fields?: SpaceFields) => Promise<ChangeOutcome>
  /** The thing `thing` (a memory, a person, a file) filed into the space `space`, or taken out. */
  file: (thing: Ref, space: Ref, action: 'file' | 'unfile') => Promise<ChangeOutcome>
  /** A space made of the person's fields, the thing `thing` filed into it at once when given. */
  make: (fields: SpaceFields, thing?: Ref) => Promise<ChangeOutcome>
}

const FIELDS: readonly RowField<SpaceFields>[] = [
  { name: 'name', label: NAME_LABEL, type: 'text' },
  { name: 'description', label: ABOUT_LABEL, type: 'text' },
]
const EMPTY: SpaceFields = { name: '', description: '' }

/**
 * A space's form, in place (RowEdit): its name and what it is for, "Save" and "Cancel",
 * the line of a refusal under them. Enter saves; Escape cancels and leaves the island open.
 * `form` names the one form open (its fields' ids); `start` is the space as it is, or empty
 * for a new one.
 */
export function SpaceForm({
  form,
  label,
  start = EMPTY,
  onSave,
  onCancel,
}: {
  form: string
  label: string
  start?: SpaceFields
  onSave: (fields: SpaceFields) => Promise<ChangeOutcome>
  onCancel: () => void
}) {
  return (
    <RowEdit<SpaceFields>
      label={label}
      fields={FIELDS}
      start={start}
      fieldId={spaceFieldId(form)}
      onChange={(_, fields) => onSave(fields ?? start)}
      onCancel={onCancel}
    />
  )
}

/**
 * A space opened: the quiet way back ("Spaces"), with its kind at the right; its name, and
 * "Archived" under it while it is, pinned (in their place, while it is edited, its form);
 * then what it is for and what is filed in it, people, then memories, then files, which
 * scroll, each thing a link with a bin at its end that takes it out of the space. Under
 * them the foot: "Edit", "Archive" (or "Bring back"), and "Delete", which asks to confirm in
 * place (filled in the danger colour, "Edit" turned "Cancel"); a second, separate press of
 * it deletes the space, what is filed in it staying in Knowledge.
 */
export function SpaceOpen({
  back,
  open,
  failure,
  arriving,
  onBack,
  onFollow,
  spaces,
}: {
  back: string
  open: OpenKnowledge | undefined
  failure: string | null
  arriving: boolean
  onBack: () => void
  onFollow: (ref: Ref, from: string) => void
  spaces: SpaceChanges
}) {
  const [mode, setMode] = useState<'actions' | 'editing' | 'deleting'>('actions')
  const [saving, setSaving] = useState<string | null>(null)
  const [line, setLine] = useState<string | null>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const editButton = useRef<HTMLButtonElement>(null)
  const deleteButton = useRef<HTMLButtonElement>(null)

  const drawn = open !== undefined
  useEffect(() => {
    if (arriving && drawn) heading.current?.focus()
  }, [arriving, drawn])
  // The focus follows the foot: onto Delete to confirm, back to what opened the form or the confirm.
  const lastMode = useRef(mode)
  useEffect(() => {
    const was = lastMode.current
    lastMode.current = mode
    if (was === mode) return
    if (mode === 'deleting') deleteButton.current?.focus()
    else if (was === 'editing') editButton.current?.focus()
    else if (was === 'deleting') deleteButton.current?.focus()
  }, [mode])

  async function act(action: 'archive' | 'restore' | 'delete') {
    if (saving !== null) return
    setSaving(action)
    setLine(null)
    const outcome = await spaces.change(action)
    setSaving(null)
    if (outcome.done) return
    setLine(outcome.line)
    if (outcome.close) setMode('actions')
  }

  async function takeOut(thing: Ref) {
    if (!open || saving !== null) return
    setSaving(refKey(thing))
    setLine(null)
    const outcome = await spaces.file(thing, open.ref, 'unfile')
    setSaving(null)
    if (outcome.done) heading.current?.focus()
    else setLine(outcome.line)
  }

  const archived = open?.actions.includes('restore') ?? false
  const deleting = mode === 'deleting'
  return (
    <>
      <BackBar id={KNOWLEDGE_BACK_ID} back={back} onBack={onBack}>
        <span className="flex shrink-0 items-center gap-2 text-meta text-ink-muted">
          <ItemIcon kind="space" />
          {KIND_LABEL.space}
        </span>
      </BackBar>
      {open && (
        <div className="flex shrink-0 flex-col gap-1 px-5 pt-1 pb-4 @max-[32rem]:px-3.5 @max-[32rem]:pb-3">
          {mode === 'editing' ? (
            <SpaceForm
              form="space-edit"
              label={`Edit ${open.title}`}
              start={fieldsOf(open)}
              onSave={async (fields) => {
                const outcome = await spaces.change('edit', fields)
                if (outcome.done || outcome.close) {
                  setMode('actions')
                  if (!outcome.done) setLine(outcome.line)
                }
                return outcome
              }}
              onCancel={() => setMode('actions')}
            />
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
          {open.subtitle !== null && mode !== 'editing' && <p className="text-meta text-ink-muted">{open.subtitle}</p>}
        </div>
      )}
      <Failure line={failure} />
      {open && (
        <IslandScroll className="px-5 @max-[32rem]:px-3.5">
          <div className="flex flex-col">
            {open.sections.map((section, index) => (
              <section key={index} className="flex flex-col pb-2">
                <h4 className="pt-3 pb-2 text-label text-ink-muted">{section.heading}</h4>
                {section.blocks.map((block, at) =>
                  block.type === 'text' ? (
                    <p key={at} className="border-t border-rule py-3 text-row leading-[1.45] whitespace-pre-wrap wrap-break-word">
                      {block.text}
                    </p>
                  ) : block.type === 'links' ? (
                    <Filed
                      key={at}
                      items={block.items}
                      space={open.title}
                      busy={saving}
                      onFollow={(ref) => onFollow(ref, open.title)}
                      onTakeOut={(ref) => void takeOut(ref)}
                    />
                  ) : null,
                )}
              </section>
            ))}
          </div>
        </IslandScroll>
      )}
      {/* The confirm is said as it comes: always there, empty until then, so it is heard. */}
      <p aria-live="polite" className="sr-only">
        {deleting ? DELETE_QUESTION : ''}
      </p>
      {open && mode !== 'editing' && (
        <div className="shrink-0 border-t border-rule px-5 pt-4 pb-1 @max-[32rem]:px-3.5 @max-[32rem]:pt-3">
          <div
            role={deleting ? 'group' : undefined}
            aria-label={deleting ? DELETE_QUESTION : undefined}
            onKeyDown={escapeKey(() => {
              if (saving === null) setMode('actions')
            }, deleting)}
          >
            <div className="flex flex-wrap gap-2">
              <button
                ref={editButton}
                id={SPACE_EDIT_ID}
                type="button"
                aria-disabled={saving !== null || undefined}
                onClick={() => {
                  if (saving !== null) return
                  setLine(null)
                  setMode(deleting ? 'actions' : 'editing')
                }}
                className={QUIET}
              >
                <SwapLabel swapped={deleting} to="Cancel">
                  <PencilIcon />
                  Edit
                </SwapLabel>
              </button>
              <button
                type="button"
                aria-disabled={deleting || saving !== null || undefined}
                aria-busy={saving === 'archive' || saving === 'restore' || undefined}
                onClick={() => {
                  if (!deleting) void act(archived ? 'restore' : 'archive')
                }}
                className={QUIET}
              >
                {archived ? 'Bring back' : 'Archive'}
              </button>
              <button
                ref={deleteButton}
                type="button"
                aria-disabled={saving !== null || undefined}
                {...ownPress(() => {
                  if (saving !== null) return
                  if (deleting) void act('delete')
                  else {
                    setLine(null)
                    setMode('deleting')
                  }
                })}
                className={deleting ? DANGER : QUIET}
              >
                <EraseIcon />
                Delete
              </button>
            </div>
            {/* Said as it comes: always there, empty until then, so it is heard. */}
            <p role="status" className="pt-2 text-meta text-ink-muted empty:hidden">
              {line ?? ''}
            </p>
          </div>
        </div>
      )}
    </>
  )
}

/**
 * One group of what is filed in a space (people, memories or files), under its heading:
 * each thing a link that opens it, its kind's icon, its title and its line, muted, and at
 * its end a bin, "Take … out of <space>", which leaves the thing where it is kept.
 */
function Filed({
  items,
  space,
  busy,
  onFollow,
  onTakeOut,
}: {
  items: LinksBlock['items']
  space: string
  busy: string | null
  onFollow: (ref: Ref) => void
  onTakeOut: (ref: Ref) => void
}) {
  const kind = items[0]?.ref.kind ?? ''
  return (
    <div className="flex flex-col">
      {GROUP_HEADING[kind] !== undefined && (
        <h5 className="pt-2 pb-1.5 text-meta font-medium text-ink-muted">{GROUP_HEADING[kind]}</h5>
      )}
      <ul>
        {items.map((item) => {
          const taking = busy === refKey(item.ref)
          // A memory is named by what it is, as the quiet line names it: its words may be long.
          const named = item.ref.kind === 'memory' ? 'this memory' : item.title
          return (
            <li key={refKey(item.ref)} className="flex items-start gap-1 border-t border-rule py-1">
              <button
                type="button"
                id={knowledgeLinkId(item.ref)}
                onClick={() => onFollow(item.ref)}
                className="-ms-2 grid min-h-11 min-w-0 flex-1 cursor-pointer grid-cols-[1.125rem_minmax(0,1fr)] items-start gap-x-3 rounded-row px-2 py-2 text-left text-row leading-[1.4] pointer-fine:hover:bg-tint @max-[32rem]:gap-x-2.5"
              >
                <span className="mt-px text-ink-muted">
                  <ItemIcon kind={item.ref.kind} />
                </span>
                <span className="flex min-w-0 flex-col gap-0.5">
                  <span className="wrap-break-word text-ink">{item.title}</span>
                  {item.line !== '' && <span className="text-meta wrap-break-word text-ink-muted">{item.line}</span>}
                </span>
              </button>
              <button
                type="button"
                aria-label={`Take ${named} out of ${space}`}
                aria-disabled={busy !== null || undefined}
                aria-busy={taking || undefined}
                onClick={() => onTakeOut(item.ref)}
                className="-me-2 flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink-muted pointer-fine:hover:bg-tint pointer-fine:hover:text-ink aria-disabled:cursor-default"
              >
                <span className={taking ? 'animate-ebb motion-reduce:animate-none' : undefined}>
                  <EraseIcon />
                </span>
              </button>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

/**
 * A memory's, a person's or a file's list of spaces, in place in its foot ("Add to a
 * space"): each active space a toggle, pressed while the thing is filed in it, which files
 * it or takes it out at once; then "New space…", whose form makes a space and files the
 * thing into it. The line of a refusal under them. Escape closes the list and leaves the
 * island open. The list holds every active space, in the Spaces tab's order.
 */
export function SpacePicker({
  item,
  spaces,
  onClose,
}: {
  item: OpenKnowledge
  spaces: SpaceChanges
  onClose: () => void
}) {
  const { api } = useServices()
  const listed = useInfiniteQuery(itemsQuery(api, 'knowledge', { tab: SPACES_TAB }))
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = listed
  useEffect(() => {
    if (hasNextPage && !isFetchingNextPage) void fetchNextPage()
  }, [hasNextPage, isFetchingNextPage, fetchNextPage])
  const active = (rowsOf(listed.data) as KnowledgeRow[]).filter((row) => row.archived !== true)
  const holding = spacesHolding(item)
  const [making, setMaking] = useState(false)
  const [saving, setSaving] = useState<string | null>(null)
  const [line, setLine] = useState<string | null>(null)
  const list = useRef<HTMLDivElement>(null)
  const moreButton = useRef<HTMLButtonElement>(null)

  // Opened, the focus is on the first space (or "New space…" with none), once they are read.
  const read = listed.data !== undefined
  useEffect(() => {
    if (read) list.current?.querySelector<HTMLElement>('button')?.focus()
  }, [read])
  const wasMaking = useRef(making)
  useEffect(() => {
    if (wasMaking.current && !making) moreButton.current?.focus()
    wasMaking.current = making
  }, [making])

  async function toggle(space: Ref, filed: boolean) {
    if (saving !== null) return
    setSaving(refKey(space))
    setLine(null)
    const outcome = await spaces.file(item.ref, space, filed ? 'unfile' : 'file')
    setSaving(null)
    if (!outcome.done) setLine(outcome.line)
  }

  return (
    <div
      ref={list}
      role="group"
      aria-label={`Spaces for ${item.kind === 'memory' ? 'this memory' : item.title}`}
      onKeyDown={escapeKey(onClose, saving === null)}
      className="mb-3 flex max-h-[min(18rem,45vh)] flex-col overflow-y-auto"
    >
      {listed.isError && active.length === 0 ? (
        <p className="py-2 text-meta text-ink-muted">Couldn&rsquo;t read your spaces.</p>
      ) : !read ? (
        <p className="py-2 text-meta text-ink-muted">
          <span className="animate-ebb motion-reduce:animate-none">Reading your spaces…</span>
        </p>
      ) : (
        <ul>
          {active.map((space) => {
            const filed = holding.some((each) => sameRef(each, space.ref))
            return (
              <li key={refKey(space.ref)}>
                <button
                  type="button"
                  aria-pressed={filed}
                  aria-disabled={saving !== null || undefined}
                  aria-busy={saving === refKey(space.ref) || undefined}
                  onClick={() => void toggle(space.ref, filed)}
                  className="-mx-2 grid min-h-11 w-[calc(100%+1rem)] cursor-pointer grid-cols-[1.125rem_minmax(0,1fr)_1.25rem] items-center gap-x-3 rounded-row px-2 py-2 text-left text-row leading-[1.4] pointer-fine:hover:bg-tint aria-disabled:cursor-default @max-[32rem]:gap-x-2.5"
                >
                  <span className="text-ink-muted">
                    <ItemIcon kind="space" />
                  </span>
                  <span className="truncate text-ink">{space.title}</span>
                  <span
                    className={`flex size-5 items-center justify-center rounded-full ${filed ? 'bg-ink text-paper' : 'border border-rule'}`}
                  >
                    {filed && <CheckIcon />}
                  </span>
                </button>
              </li>
            )
          })}
        </ul>
      )}
      {making ? (
        <SpaceForm
          form="pick-space"
          label={NEW_SPACE}
          onSave={async (fields) => {
            const outcome = await spaces.make(fields, item.ref)
            if (outcome.done) setMaking(false)
            return outcome
          }}
          onCancel={() => setMaking(false)}
        />
      ) : (
        <button
          ref={moreButton}
          type="button"
          aria-disabled={saving !== null || undefined}
          onClick={() => {
            if (saving === null) setMaking(true)
          }}
          className="-mx-2 flex min-h-11 w-[calc(100%+1rem)] cursor-pointer items-center gap-3 rounded-row px-2 text-row font-medium text-ink pointer-fine:hover:bg-tint @max-[32rem]:gap-2.5"
        >
          <span className="flex w-[1.125rem] justify-center text-ink-muted">
            <PlusIcon />
          </span>
          {NEW_SPACE_MORE}
        </button>
      )}
      <p role="status" className="pt-1 text-meta text-ink-muted empty:hidden">
        {line ?? ''}
      </p>
    </div>
  )
}
