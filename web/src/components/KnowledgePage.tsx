import { useEffect, useReducer, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ApiError } from '../core/api'
import { appName } from '../core/apps'
import { DANGER, escapeKey, FILLED, FOOT_AT_START, footAfter, ownPress, QUIET, type ChangeOutcome } from '../core/hand'
import {
  chatDay,
  DELETED_CHAT,
  ERASE_LINE,
  ERASE_QUESTION,
  FILE_START_CHARS,
  fileTextQuery,
  IN_THE_FILE,
  ITEM_HEADING_ID,
  knowledgeLinkId,
  NO_TEXT,
  noTextLine,
  OPENER_ID,
  paragraphs,
  SCREEN_NAME,
  spaceLine,
  UNDO_ID,
  type ScreenKind,
  type TrailStep,
} from '../core/knowledge'
import { sameRef } from '../core/looks'
import { deleteQuestion, IN_SPACE, SPACES_HEADING, spacesHolding, thingName } from '../core/spaces'
import { chatTitle } from '../core/time'
import type { ChatBlock, KnowledgeBlock, KnowledgeSection, LinesBlock, LinksBlock, OpenKnowledge, Ref } from '../core/types'
import { useServices } from '../services'
import { handFocusTo } from '../theme/panel'
import { Failure } from './AppList'
import { EraseIcon, ItemIcon, KindIcon, PencilIcon, PhoneIcon, PlusIcon, RowChevronIcon } from './Icons'
import { IslandScroll } from './Island'
import {
  Card,
  CardAction,
  CardRows,
  Cards,
  DownloadOriginal,
  FootLine,
  IconWords,
  OPENS,
  OPENS_COLUMNS,
  PageFoot,
  PageHeader,
  PageTrail,
  RowIcon,
  RowText,
  SAYS,
} from './KnowledgeParts'
import { AddKnowledge, FileTextScreen, SpaceFormScreen, SpacesFor } from './KnowledgeScreens'
import type { SpaceChanges } from './SpacesApp'

/*
 * A Knowledge item opened, one page shape for every kind (web/DESIGN.md, "Knowledge's
 * pages"): the trail, the header, the cards, the foot. A choice (what to add to a space,
 * the spaces a thing is in, a space's name, a file's whole text) opens a screen of its own
 * in the page's place (KnowledgeScreens.tsx). The words of a memory, a person's notes, a
 * file's name and its text are shown as plain text, never markup.
 */

/** A thing taken out of the space open: its place in the list, and how Undo names it. */
interface Removed {
  ref: Ref
  at: number
  named: string
}

/** The ids of the foot's buttons the focus is handed to as the foot changes. */
const CORRECT_ID = 'knowledge-correct'
const REMOVE_ID = 'knowledge-remove-whole'
const CONFIRM_ID = 'knowledge-confirm'

interface OpenProps {
  /** The trail's steps before the item: Knowledge, the list it was opened from, each item come through. */
  steps: TrailStep[]
  /** The item, once it is read. */
  open: OpenKnowledge | undefined
  failure: string | null
  /** The person has just opened it: its name takes the focus once it is drawn. */
  arriving: boolean
  /** A row of the item followed: that item opens, this one (`from`, its title) in the trail. */
  onFollow: (ref: Ref, from: string) => void
  onOpenChat: (threadId: string) => void
  /** A change of a memory by hand (`.../act`), answered with how it was taken. */
  onChange: (action: 'correct' | 'erase', text?: string) => Promise<ChangeOutcome>
  /** How spaces are changed and filed into by hand; none: they are not offered. */
  spaces?: SpaceChanges
}

/**
 * A Knowledge item opened: its trail, then the item's page, or a screen of a choice in its
 * place, the screen's name at the end of the trail. A screen goes back one step with
 * Escape or its Cancel and changes nothing until its main button; the focus goes to its
 * name as it opens and back to what opened it as it closes. "New space…" on the screen of
 * a thing's spaces opens the New space screen over it; once made, the space is ticked
 * there, nothing yet saved for the thing (`placing`, the spaces ticked).
 */
export function KnowledgeOpen({ steps, open, failure, arriving, onFollow, onOpenChat, onChange, spaces }: OpenProps) {
  const [screens, setScreens] = useState<ScreenKind[]>([])
  // A background refresh can change the open item while the person is choosing.
  // Keep both the original set and the ticks through refreshes and New space.
  const [placing, setPlacing] = useState<{ before: Ref[]; ticked: Ref[] }>({ before: [], ticked: [] })
  // What a screen closed by the backend's answer said (a space changed meanwhile), for the page's foot.
  const [closedLine, setClosedLine] = useState<string | null>(null)
  const screen = screens.at(-1) ?? null

  // Opened by the person, the item's name takes the focus once, as soon as it is drawn.
  const drawn = open !== undefined
  const greeted = useRef(false)
  useEffect(() => {
    if (!arriving || !drawn || greeted.current) return
    greeted.current = true
    document.getElementById(ITEM_HEADING_ID)?.focus()
  }, [arriving, drawn])

  function show(kind: ScreenKind) {
    if (kind === 'spaces' && open) {
      const before = spacesHolding(open)
      setPlacing({ before, ticked: before })
    }
    setClosedLine(null)
    setScreens((now) => [...now, kind])
  }
  /** Back to the first `depth` screens (0: the page); the focus on what opened the first one closed. */
  function closeTo(depth: number) {
    const closing = screens[depth]
    setScreens((now) => now.slice(0, depth))
    if (closing !== undefined) opener.current = OPENER_ID[closing]
  }
  // Handed once what opened the screen is drawn again (a screen may close after a change
  // is awaited, when the page is drawn later than the next frame).
  const opener = useRef<string | null>(null)
  useEffect(() => {
    const id = opener.current
    if (id === null) return
    opener.current = null
    // After the frame: the screen back in place takes the focus to its name as it is drawn.
    handFocusTo(id)
  }, [screens])

  const title = open?.title ?? null
  const trail: TrailStep[] =
    screen === null
      ? steps
      : [
          ...steps,
          ...(title === null ? [] : [{ label: title, onGo: () => closeTo(0) }]),
          ...screens.slice(0, -1).map((kind, at) => ({ label: SCREEN_NAME[kind], onGo: () => closeTo(at + 1) })),
        ]

  let body = null
  if (open !== undefined) {
    const back = () => closeTo(screens.length - 1)
    switch (screen) {
      case null:
        body = (
          <ItemPage
            open={open}
            startLine={closedLine}
            spaces={spaces}
            onFollow={onFollow}
            onOpenChat={onOpenChat}
            onChange={onChange}
            onScreen={show}
          />
        )
        break
      case 'add':
        body = spaces && <AddKnowledge space={open} spaces={spaces} onClose={back} />
        break
      case 'spaces':
        body = spaces && (
          <SpacesFor
            thing={open}
            start={placing.before}
            ticked={placing.ticked}
            onTick={(ticked) => setPlacing((now) => ({ ...now, ticked }))}
            spaces={spaces}
            onMake={() => show('make')}
            onClose={(line) => {
              setClosedLine(line ?? null)
              back()
            }}
          />
        )
        break
      case 'make':
        body = spaces && (
          <SpaceFormScreen
            form="make-space"
            onSave={async (fields) => {
              const outcome = await spaces.make(fields)
              if (outcome.done) {
                const made = 'made' in outcome ? outcome.made : undefined
                if (made !== undefined) setPlacing((now) => ({ ...now, ticked: [...now.ticked, made] }))
                back()
              }
              return outcome
            }}
            onClose={back}
          />
        )
        break
      case 'edit':
        body = spaces && (
          <SpaceFormScreen
            form="edit-space"
            space={open}
            onSave={async (fields) => {
              const outcome = await spaces.change('edit', fields)
              if (outcome.done || outcome.close) {
                if (!outcome.done) setClosedLine(outcome.line)
                back()
              }
              return outcome
            }}
            onClose={back}
          />
        )
        break
      case 'text':
        body = <FileTextScreen file={open} onClose={back} />
        break
    }
  }

  return (
    <>
      <PageTrail
        steps={trail}
        here={screen === null ? title : SCREEN_NAME[screen]}
        onEscape={screen === null ? undefined : () => closeTo(screens.length - 1)}
      />
      <Failure line={failure} />
      {body}
    </>
  )
}

/**
 * "New space" from the Spaces tab: the New space screen in the list's place, under the
 * trail to it (Knowledge, then the list it was opened from, `list`: Spaces or the search's
 * words). Cancel, Escape, or the list's step close it, the focus back on "New space";
 * Knowledge's step goes to its first tab. Once made, the new space opens (`onMade`).
 */
export function NewSpaceFromTab({
  list,
  spaces,
  onAll,
  onClose,
  onMade,
}: {
  list: string
  spaces: SpaceChanges
  onAll: () => void
  onClose: () => void
  onMade: (space: Ref) => void
}) {
  return (
    <>
      <PageTrail
        steps={[
          { label: appName('knowledge'), onGo: onAll },
          { label: list, onGo: onClose },
        ]}
        here={SCREEN_NAME.make}
        onEscape={onClose}
      />
      <SpaceFormScreen
        form="new-space"
        onSave={async (fields) => {
          const outcome = await spaces.make(fields)
          const made = outcome.done && 'made' in outcome ? outcome.made : undefined
          if (made !== undefined) onMade(made)
          else if (outcome.done) onClose()
          return outcome
        }}
        onClose={onClose}
      />
    </>
  )
}

/**
 * The item's own page: its header, its cards (a file's first lines first), which scroll,
 * and its foot, which stays: a space's Edit, Archive (or Bring back) and Delete; a memory's
 * Correct and Erase; a file's Download original; none for a person. Delete and Erase ask to
 * confirm in the foot: the question, Cancel, and the button filled in the danger colour; a
 * second, separate press of it removes the item. Correct turns the name into a field
 * holding the words, with Save and Cancel in the foot and the line of a refusal under the
 * field. A thing taken out of a space leaves "Removed from <space>" and Undo in its place
 * until the next change, or until the page is left.
 */
function ItemPage({
  open,
  startLine,
  spaces,
  onFollow,
  onOpenChat,
  onChange,
  onScreen,
}: {
  open: OpenKnowledge
  /** The line its foot starts with: what a screen closed by the backend's answer said. */
  startLine: string | null
  spaces: SpaceChanges | undefined
  onFollow: (ref: Ref, from: string) => void
  onOpenChat: (threadId: string) => void
  onChange: (action: 'correct' | 'erase', text?: string) => Promise<ChangeOutcome>
  onScreen: (kind: ScreenKind) => void
}) {
  const [foot, dispatch] = useReducer(footAfter<string>, startLine === null ? FOOT_AT_START : { mode: 'actions', line: startLine })
  // A space archived or brought back, a thing taken out or put back: being sent.
  const [busy, setBusy] = useState(false)
  // The thing being taken out of the space open (`taking`), or taken out (`removed`), at its place in the list.
  const [taking, setTaking] = useState<Removed | null>(null)
  const [removed, setRemoved] = useState<Removed | null>(null)
  // Being put back by Undo, until the space is read again after it: "Removed from" stays till then.
  const [returning, setReturning] = useState<Ref | null>(null)
  // Put back: the row the focus goes to once the space read again draws it (a new object
  // each time); `from` is the space as it was when Undo was pressed.
  const [welcomed, setWelcomed] = useState<{ ref: Ref; from: OpenKnowledge } | null>(null)
  const welcomedDone = useRef<object | null>(null)
  const field = useRef<HTMLTextAreaElement>(null)

  // The row takes the focus as soon as it is drawn; once the space as read again is drawn
  // without it, nothing does.
  useEffect(() => {
    if (welcomed === null || welcomedDone.current === welcomed) return
    const link = document.getElementById(knowledgeLinkId(welcomed.ref))
    link?.focus()
    if (link !== null || open !== welcomed.from) welcomedDone.current = welcomed
  }, [welcomed, open])
  // Taken out: Undo, once drawn in its place, takes the focus (a new object each time).
  useEffect(() => {
    if (removed !== null) handFocusTo(UNDO_ID)
  }, [removed])

  /** Forgets a thing taken out: its "Removed from" goes, at the next change. */
  function forget() {
    setRemoved(null)
    setReturning(null)
    setWelcomed(null)
  }

  // The focus follows the foot: into the field, onto the filled button to confirm, and back
  // to the button that opened either as it closes.
  const lastMode = useRef(foot.mode)
  useEffect(() => {
    const was = lastMode.current
    lastMode.current = foot.mode
    if (was === foot.mode) return
    if (foot.mode === 'correcting') {
      const box = field.current
      box?.focus()
      box?.setSelectionRange(box.value.length, box.value.length)
    } else if (foot.mode === 'erasing') handFocusTo(CONFIRM_ID)
    else handFocusTo(was === 'correcting' ? CORRECT_ID : REMOVE_ID)
  }, [foot.mode])

  const can = (action: string) => open.actions.includes(action)
  const isSpace = open.kind === 'space'
  const correcting = foot.mode === 'correcting' ? foot : null
  const confirming = foot.mode === 'erasing' ? foot : null

  async function send(action: 'correct' | 'erase' | 'delete', text?: string) {
    if (foot.mode === 'actions' || foot.saving) return
    if (action === 'delete' && !spaces) return
    dispatch({ type: 'send' })
    const outcome =
      action === 'delete' ? await (spaces as SpaceChanges).change('delete') : await onChange(action, text)
    dispatch({ type: 'answer', outcome })
  }

  /** A change from the foot's actions or a row, its refusal said in the foot. */
  async function quick(change: () => Promise<ChangeOutcome>): Promise<boolean> {
    if (busy || foot.mode !== 'actions') return false
    setBusy(true)
    dispatch({ type: 'answer', outcome: { done: false, line: null, close: true } })
    const outcome = await change()
    setBusy(false)
    if (!outcome.done) dispatch({ type: 'answer', outcome: { ...outcome, close: true } })
    return outcome.done
  }

  async function takeOut(thing: Ref, title: string, at: number) {
    if (!spaces || busy) return
    const leaving = { ref: thing, at, named: thing.kind === 'memory' ? 'the memory' : title }
    setReturning(null)
    setWelcomed(null)
    setTaking(leaving)
    const done = await quick(() => spaces.file(thing, open.ref, 'unfile'))
    setTaking(null)
    setRemoved(done ? leaving : null)
  }

  /**
   * Undo: the thing filed back. The change settles once the space is read again after it
   * (`knowledgeChanged`), whether or not the thing shows in it again; then "Removed from"
   * goes and the thing's row, if it is there, takes the focus. A refusal says why in the
   * foot and leaves Undo to press again.
   */
  async function putBack() {
    const was = removed
    const from = open
    if (!spaces || was === null || returning !== null) return
    setReturning(was.ref)
    try {
      const done = await quick(() => spaces.file(was.ref, from.ref, 'file'))
      if (!done) return
      setRemoved(null)
      setWelcomed({ ref: was.ref, from })
    } finally {
      setReturning(null)
    }
  }

  const follow = (ref: Ref) => onFollow(ref, open.title)
  const held = open.sections.find((section) => section.heading === IN_SPACE)
  return (
    <>
      <IslandScroll>
        <PageHeader id={ITEM_HEADING_ID} title={open.title} subtitle={correcting ? null : open.subtitle}>
          {correcting ? (
            <>
              <textarea
                ref={field}
                aria-label="The memory's words"
                aria-describedby={correcting.line ? 'correct-line' : undefined}
                value={correcting.draft}
                rows={2}
                onChange={(event) => dispatch({ type: 'edit', draft: event.target.value })}
                className="mt-1.5 field-sizing-content max-h-[calc(6lh+1.25rem)] min-h-[calc(2lh+1.25rem)] w-full resize-none rounded-row border border-rule bg-transparent px-3.5 py-2.5 text-message text-ink"
              />
              {correcting.line !== null && (
                <p id="correct-line" role="status" className="mt-1 text-meta text-ink-muted">
                  {correcting.line}
                </p>
              )}
            </>
          ) : undefined}
        </PageHeader>
        <Cards>
          {open.kind === 'file' && <FileStart file={open} onRead={() => onScreen('text')} />}
          {open.sections.map((section, at) => {
            const action = cardAction(open, section, spaces !== undefined, onScreen)
            if (isSpace && section === held) {
              return (
                <Card key={at} heading={section.heading} count={section.count ?? null} action={action}>
                  <SpaceThings
                    section={section}
                    space={open.title}
                    taking={taking}
                    removed={removed}
                    busy={busy || returning !== null}
                    canRemove={spaces !== undefined && can('add')}
                    onFollow={follow}
                    onTakeOut={(thing, title, place) => void takeOut(thing, title, place)}
                    onUndo={() => void putBack()}
                  />
                </Card>
              )
            }
            const blocks = section.blocks.filter(known)
            if (blocks.length === 0 && action === undefined) return null
            return (
              <Card key={at} heading={section.heading} count={section.count ?? null} action={action}>
                {blocks.map((block, index) => (
                  <Block
                    key={index}
                    block={block}
                    spacesCard={section.heading === SPACES_HEADING && !isSpace}
                    onFollow={follow}
                    onOpenChat={onOpenChat}
                  />
                ))}
              </Card>
            )
          })}
        </Cards>
      </IslandScroll>
      {correcting ? (
        <PageFoot>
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
        </PageFoot>
      ) : confirming ? (
        <ConfirmFoot
          open={open}
          saving={confirming.saving}
          line={confirming.line}
          count={held?.count ?? 0}
          onCancel={() => dispatch({ type: 'cancel' })}
          onConfirm={() => void send(isSpace ? 'delete' : 'erase')}
        />
      ) : isSpace ? (
        <PageFoot>
          <button
            type="button"
            id={OPENER_ID.edit}
            aria-disabled={busy || undefined}
            onClick={() => {
              if (!busy) onScreen('edit')
            }}
            className={QUIET}
          >
            <IconWords icon={<PencilIcon />} words="Edit" />
          </button>
          <button
            type="button"
            aria-disabled={busy || undefined}
            onClick={() => {
              if (!spaces) return
              forget()
              void quick(() => spaces.change(can('restore') ? 'restore' : 'archive'))
            }}
            className={QUIET}
          >
            {can('restore') ? 'Bring back' : 'Archive'}
          </button>
          <button
            type="button"
            id={REMOVE_ID}
            aria-disabled={busy || undefined}
            onClick={() => {
              if (busy) return
              forget()
              dispatch({ type: 'erase' })
            }}
            className={`${QUIET} ms-auto`}
          >
            <IconWords icon={<EraseIcon />} words="Delete" />
          </button>
          <FootLine line={foot.mode === 'actions' ? foot.line : null} />
        </PageFoot>
      ) : can('correct') || can('erase') ? (
        <PageFoot>
          {can('correct') && (
            <button
              type="button"
              id={CORRECT_ID}
              onClick={() => dispatch({ type: 'correct', text: open.title })}
              className={QUIET}
            >
              <IconWords icon={<PencilIcon />} words="Correct" />
            </button>
          )}
          {can('erase') && (
            <button type="button" id={REMOVE_ID} onClick={() => dispatch({ type: 'erase' })} className={`${QUIET} ms-auto`}>
              <IconWords icon={<EraseIcon />} words="Erase" />
            </button>
          )}
          <FootLine line={foot.mode === 'actions' ? foot.line : null} />
        </PageFoot>
      ) : open.kind === 'file' ? (
        <PageFoot>
          <DownloadOriginal file={open.ref} />
        </PageFoot>
      ) : null}
    </>
  )
}

/**
 * The confirm before a space is deleted or a memory erased, in the foot's place: the
 * question in one line (a space's says what stays in Knowledge), "Cancel", and the button
 * filled in the danger colour, the focus on it; a second, separate press of it removes the
 * item. Escape, or Cancel, keeps the item.
 */
function ConfirmFoot({
  open,
  saving,
  line,
  count,
  onCancel,
  onConfirm,
}: {
  open: OpenKnowledge
  saving: boolean
  line: string | null
  count: number
  onCancel: () => void
  onConfirm: () => void
}) {
  const space = open.kind === 'space'
  const asked = space ? deleteQuestion(open.title, count) : { question: ERASE_QUESTION, line: null }
  return (
    <PageFoot
      confirm
      role="group"
      aria-label={asked.question}
      aria-describedby={space ? undefined : 'erase-line'}
      onKeyDown={escapeKey(() => {
        if (!saving) onCancel()
      })}
    >
      <p role="status" className="text-row leading-[1.45]">
        <span className="font-semibold">{asked.question}</span>
        {asked.line !== null && ` ${asked.line}`}
      </p>
      {!space && (
        <span id="erase-line" className="sr-only">
          {`${open.title} ${ERASE_LINE}`}
        </span>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          aria-disabled={saving || undefined}
          onClick={() => {
            if (!saving) onCancel()
          }}
          className={QUIET}
        >
          Cancel
        </button>
        <button
          type="button"
          id={CONFIRM_ID}
          aria-disabled={saving || undefined}
          {...ownPress(onConfirm)}
          className={`${DANGER} ms-auto`}
        >
          <IconWords icon={<EraseIcon />} words={space ? 'Delete' : 'Erase'} />
        </button>
      </div>
      <FootLine line={line} />
    </PageFoot>
  )
}

/**
 * A card's one action, by its section: "Add" on what is filed in a space (the screen that
 * adds to it); "Change" on the spaces a thing is in, or "Add" while it is in none (the
 * screen of its spaces). `undefined`: none.
 */
function cardAction(open: OpenKnowledge, section: KnowledgeSection, offered: boolean, onScreen: (kind: ScreenKind) => void) {
  if (!offered) return undefined
  if (open.kind === 'space' && section.heading === IN_SPACE && open.actions.includes('add')) {
    return (
      <CardAction
        id={OPENER_ID.add}
        label="Add"
        named={`Add knowledge to ${open.title}`}
        before={<PlusIcon />}
        onPress={() => onScreen('add')}
      />
    )
  }
  if (open.kind !== 'space' && section.heading === SPACES_HEADING && open.actions.includes('spaces')) {
    const named = thingName(open)
    return section.blocks.length > 0 ? (
      <CardAction
        id={OPENER_ID.spaces}
        label="Change"
        named={`Change the spaces ${named} is in`}
        onPress={() => onScreen('spaces')}
      />
    ) : (
      <CardAction
        id={OPENER_ID.spaces}
        label="Add"
        named={`Add ${named} to a space`}
        before={<PlusIcon />}
        onPress={() => onScreen('spaces')}
      />
    )
  }
  return undefined
}

/**
 * A file's first lines (`FILE_START_CHARS`), as its card "In the file", with "Read all",
 * which opens its whole text. While they are read the card holds its height; a file with
 * no text to show (being read, could not be read) says so in one line, with no "Read all".
 */
function FileStart({ file, onRead }: { file: OpenKnowledge; onRead: () => void }) {
  const { api } = useServices()
  const text = useQuery(fileTextQuery(api.fileText, file, FILE_START_CHARS))
  const words = text.data && text.data.text.trim() !== '' ? text.data : null
  const empty = text.data !== undefined && words === null
  return (
    <Card
      heading={IN_THE_FILE}
      action={
        words ? (
          <CardAction
            id={OPENER_ID.text}
            label="Read all"
            named={`Read all of ${file.title}`}
            after={<RowChevronIcon />}
            onPress={onRead}
          />
        ) : null
      }
    >
      {text.isPending ? (
        <div aria-busy="true" className="h-[calc(4lh+1rem)] px-4 pb-4 text-row leading-[1.55]" />
      ) : words ? (
        <FileWords text={words.text} cut={words.cut} />
      ) : (
        <p className="px-4 pb-4 text-row leading-[1.4] text-ink-muted @max-[32rem]:px-3.5">
          {empty ? NO_TEXT : noTextLine(text.error instanceof ApiError ? text.error.error : null)}
        </p>
      )}
    </Card>
  )
}

/** A file's text in its card, paragraph by paragraph; cut, the last one fades out at its second line. */
function FileWords({ text, cut }: { text: string; cut: boolean }) {
  const parts = paragraphs(text)
  return (
    <div className="flex max-w-[38.75rem] flex-col gap-2 px-4 pb-4 text-row leading-[1.55] @max-[32rem]:px-3.5">
      {parts.map((part, at) => (
        <p
          key={at}
          className={`whitespace-pre-wrap wrap-break-word ${cut && at === parts.length - 1 ? 'line-clamp-2' : ''}`}
        >
          {part}
        </p>
      ))}
    </div>
  )
}

/**
 * What is filed in a space: one list, people, then memories, then files, each a row that
 * opens it, with "Remove" at its end, which takes it out of the space (it stays in
 * Knowledge). A thing taken out leaves "Removed from <space>" and Undo in its place, which
 * puts it back.
 */
function SpaceThings({
  section,
  space,
  taking,
  removed,
  busy,
  canRemove,
  onFollow,
  onTakeOut,
  onUndo,
}: {
  section: KnowledgeSection
  space: string
  taking: Removed | null
  removed: Removed | null
  busy: boolean
  canRemove: boolean
  onFollow: (ref: Ref) => void
  onTakeOut: (thing: Ref, title: string, at: number) => void
  onUndo: () => void
}) {
  const items = section.blocks.flatMap((block) => (block.type === 'links' ? block.items : []))
  // Taken out and read again before the page knew it was done: its place is kept already.
  const gone = removed ?? (taking !== null && !items.some((item) => sameRef(item.ref, taking.ref)) ? taking : null)
  const shown = items.filter((item) => !(gone && sameRef(item.ref, gone.ref)))
  const rows = shown.map((item, at) => {
    const leaving = taking !== null && sameRef(taking.ref, item.ref)
    return (
      <li key={`${item.ref.kind}:${item.ref.id}`} className="flex items-center gap-1 border-t border-rule">
        <button
          type="button"
          id={knowledgeLinkId(item.ref)}
          onClick={() => onFollow(item.ref)}
          className="-ms-2 grid min-h-11 min-w-0 flex-1 cursor-pointer grid-cols-[1.125rem_minmax(0,1fr)] gap-x-3 rounded-row py-3 ps-2 text-left text-row leading-[1.4] text-ink-muted pointer-fine:hover:bg-tint @max-[32rem]:gap-x-2.5"
        >
          <RowIcon>
            <ItemIcon kind={item.ref.kind} />
          </RowIcon>
          <RowText title={item.title} line={item.line} />
        </button>
        {canRemove && (
          <button
            type="button"
            aria-label={`Remove ${thingName({ kind: item.ref.kind, title: item.title })} from ${space}`}
            aria-disabled={busy || undefined}
            aria-busy={leaving || undefined}
            onClick={() => {
              if (!busy) onTakeOut(item.ref, item.title, at)
            }}
            className="-me-3 flex min-h-11 shrink-0 cursor-pointer items-center rounded-full px-3 text-meta font-medium text-ink-muted pointer-fine:hover:bg-tint pointer-fine:hover:text-ink aria-disabled:cursor-default"
          >
            <span className={leaving ? 'animate-ebb motion-reduce:animate-none' : undefined}>Remove</span>
          </button>
        )}
      </li>
    )
  })
  if (gone !== null) {
    rows.splice(
      Math.min(gone.at, rows.length),
      0,
      <li key="removed" className="flex min-h-13 items-center justify-between gap-3 border-t border-rule">
        <p role="status" className="py-2 text-meta leading-[1.45] text-ink-muted">
          Removed from {space}
        </p>
        <button
          type="button"
          id={UNDO_ID}
          aria-label={`Undo: put ${gone.named} back in ${space}`}
          aria-disabled={busy || undefined}
          onClick={() => {
            if (!busy) onUndo()
          }}
          className="-me-3 flex min-h-11 shrink-0 cursor-pointer items-center rounded-full px-3 text-meta font-semibold text-ink pointer-fine:hover:bg-tint aria-disabled:cursor-default"
        >
          Undo
        </button>
      </li>,
    )
  }
  if (rows.length === 0) return null
  return <CardRows>{rows}</CardRows>
}

const BLOCK_TYPES: readonly string[] = ['text', 'lines', 'links', 'chat'] satisfies KnowledgeBlock['type'][]

/** Whether the page knows how to draw `block`. */
const known = (block: KnowledgeBlock): boolean => BLOCK_TYPES.includes(block.type)

/** A block of a card: plain words, rows of what reaches a person, rows that open other items, or a memory's chat. */
function Block({
  block,
  spacesCard,
  onFollow,
  onOpenChat,
}: {
  block: KnowledgeBlock
  /** The card of the spaces a thing is in: a space's line is what it holds. */
  spacesCard: boolean
  onFollow: (ref: Ref) => void
  onOpenChat: (threadId: string) => void
}) {
  switch (block.type) {
    case 'text':
      return (
        <p className="px-4 pb-4 text-row leading-normal whitespace-pre-wrap wrap-break-word @max-[32rem]:px-3.5">
          {block.text}
        </p>
      )
    case 'lines':
      return <Lines rows={block.rows} />
    case 'links':
      return <Links items={block.items} spacesCard={spacesCard} onFollow={onFollow} />
    case 'chat':
      return (
        <ul className="px-4 pb-1 @max-[32rem]:px-3.5">
          <Chat block={block} onOpenChat={onOpenChat} />
        </ul>
      )
    default:
      return null
  }
}

/** The icon of a way to reach a person, by its label. */
function ReachIcon({ label }: { label: string }) {
  if (label === 'Phone') return <PhoneIcon />
  if (label === 'Email') return <KindIcon kind="email" />
  return null
}

/** Label and value rows: the way's icon, the value, and under it the label with its state. */
function Lines({ rows }: { rows: LinesBlock['rows'] }) {
  return (
    <CardRows>
      {rows.map((row, at) => (
        <li key={at} className={`border-t border-rule ${SAYS}`}>
          <RowIcon>
            <ReachIcon label={row.label} />
          </RowIcon>
          <RowText title={row.value} line={row.state === null ? row.label : `${row.label} · ${row.state}`} />
        </li>
      ))}
    </CardRows>
  )
}

/** Other items, each a row that opens it in the island, with a chevron at its end. */
function Links({
  items,
  spacesCard,
  onFollow,
}: {
  items: LinksBlock['items']
  spacesCard: boolean
  onFollow: (ref: Ref) => void
}) {
  return (
    <CardRows>
      {items.map((item) => (
        <li key={`${item.ref.kind}:${item.ref.id}`} className="border-t border-rule">
          <button
            type="button"
            id={knowledgeLinkId(item.ref)}
            onClick={() => onFollow(item.ref)}
            className={`${OPENS} ${OPENS_COLUMNS}`}
          >
            <RowIcon>
              <ItemIcon kind={item.ref.kind} />
            </RowIcon>
            <RowText title={item.title} line={spacesCard ? spaceLine(item.line) : item.line} />
            <RowChevronIcon />
          </button>
        </li>
      ))}
    </CardRows>
  )
}

/**
 * The chat a memory came from: one row that goes to it, its title and its day, and "Open
 * chat"; a chat that was deleted is said in words, with no way to it.
 */
function Chat({ block, onOpenChat }: { block: ChatBlock; onOpenChat: (threadId: string) => void }) {
  if (!block.exists) {
    return (
      <li className={`border-t border-rule ${SAYS}`}>
        <RowIcon>
          <ItemIcon kind="chat" />
        </RowIcon>
        <span className="text-ink-muted">{DELETED_CHAT}</span>
      </li>
    )
  }
  const title = chatTitle(block.title ?? '')
  return (
    <li className="border-t border-rule">
      <button
        type="button"
        aria-label={`Open the chat ${title}`}
        onClick={() => onOpenChat(block.thread_id)}
        className={`${OPENS} grid-cols-[1.125rem_minmax(0,1fr)_auto]`}
      >
        <RowIcon>
          <ItemIcon kind="chat" />
        </RowIcon>
        <RowText title={title} line={block.date === null ? null : `A chat on ${chatDay(block.date)}`} />
        <span className="flex items-center gap-1.5 text-meta font-medium">
          Open chat
          <RowChevronIcon />
        </span>
      </button>
    </li>
  )
}
