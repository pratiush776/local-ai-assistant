import { useEffect, useReducer, useRef, useState, type ReactNode, type RefObject } from 'react'
import { DANGER, FILLED, FOOT_AT_START, footAfter, ownPress, QUIET, type ChangeOutcome, type Foot } from '../core/hand'
import {
  DELETE_DRAFT_QUESTION,
  DISCARD_QUESTION,
  DRAFT_FIELDS,
  DRAFT_MARK,
  draftFields,
  draftIds,
  fieldsChanged,
  MAIL_BACK_ID,
  mailRowId,
  NEW_SUBJECT_LINE,
  SEND_SIGN_IN_LINE,
  SENDING,
  sendQuestion,
  startsNewEmail,
  type DraftFields,
  type Leaving,
} from '../core/mail'
import type { DraftRow, OpenDraft } from '../core/types'
import { useRowsArrive } from '../theme/motion'
import { handFocusTo } from '../theme/panel'
import { Failure, WaitingLine } from './AppList'
import type { RowWait } from './AppShell'
import { BackIcon, EraseIcon, PencilIcon, SendIcon } from './Icons'
import { IslandScroll } from './Island'
import { QuietConfirm, SwapLabel } from './RowControls'
import { ConnectionsLink } from './Settings'

/*
 * Mail's Drafts tab (AppShell.tsx draws the rest): the rows of the person's drafts, and a
 * draft open, read, edited by hand, deleted, or sent by the person's own press. A draft is
 * the person's own text, shown as plain text, never markup. Splash never sends one. A reply
 * lives in its conversation, as in Gmail: drawn at the conversation's end (MailApp.tsx),
 * with the same foot it has open alone.
 */

/**
 * The drafts of the list, each a button that opens it, marked with its position (AppList):
 * whom it is to, its subject with the first words of its text, and when it was changed. A
 * row a waiting question is about takes no press, and says so under it. Where the island is
 * narrow, the recipient with the time at its right, the subject and the words under them.
 */
export function DraftRows({
  rows,
  name,
  wait,
  onOpen,
}: {
  rows: DraftRow[]
  name: string
  wait: RowWait
  onOpen: (row: DraftRow) => void
}) {
  const list = useRef<HTMLUListElement>(null)
  useRowsArrive(list, name)
  return (
    <ul ref={list}>
      {rows.map((row) => {
        const waiting = wait(row.ref)
        const locked = waiting !== null
        return (
          <li key={row.ref.id} className={`border-t border-rule ${waiting ? 'bg-tint' : ''}`} data-row={row.pos}>
            <button
              type="button"
              id={mailRowId(row.pos)}
              aria-disabled={locked || undefined}
              data-disabled={locked ? '' : undefined}
              onClick={locked ? undefined : () => onOpen(row)}
              className={`grid min-h-12 w-full grid-cols-[1.25rem_9rem_minmax(0,1fr)_auto] content-center items-baseline gap-x-3 px-5 py-2.5 text-left text-row leading-[1.4] focus-visible:-outline-offset-2 @max-[32rem]:grid-cols-[1.25rem_minmax(0,1fr)_auto] @max-[32rem]:gap-x-2.5 @max-[32rem]:gap-y-1 @max-[32rem]:px-3.5 @max-[32rem]:py-3 ${
                locked ? 'cursor-default' : 'cursor-pointer pointer-fine:hover:bg-tint'
              }`}
            >
              <span className="col-start-1 row-start-1 text-end text-meta text-ink-muted tabular-nums">{row.pos}</span>
              <span className="col-start-2 row-start-1 truncate text-ink">
                <span className="sr-only">To </span>
                {row.to}
              </span>
              <span className="col-start-3 row-start-1 truncate text-ink-muted @max-[32rem]:col-span-2 @max-[32rem]:col-start-2 @max-[32rem]:row-start-2">
                <span className="text-ink">{row.subject}</span>
                {row.preview !== '' && <> · {row.preview}</>}
              </span>
              <span className="col-start-4 row-start-1 text-end text-meta whitespace-nowrap text-ink-muted tabular-nums @max-[32rem]:col-start-3">
                {row.when}
              </span>
            </button>
            {waiting && (
              <WaitingLine
                onGoTo={waiting.onGoTo}
                className="-mt-1.5 ps-[3.25rem] pe-5 pb-1 @max-[32rem]:ps-[2.75rem] @max-[32rem]:pe-3.5"
              />
            )}
          </li>
        )
      })}
    </ul>
  )
}

/**
 * An edit, a delete or a send of a draft by hand (`.../act`; a send carries the draft's
 * fields as shown), answered with how it was taken.
 */
type DraftChange =(action: 'edit' | 'delete' | 'send', fields?: DraftFields) => Promise<ChangeOutcome>

interface OpenProps {
  /** The words of the way back: the list's. */
  back: string
  /** The draft's position on the list it was opened from. */
  pos: number | null
  /** The draft, once it is read. */
  open: OpenDraft | undefined
  failure: string | null
  /** A question waits on the draft: it is not offered to be sent. */
  waiting: boolean
  onBack: () => void
  /** An edit, a delete or a send of the draft by hand. */
  onChange: (draft: OpenDraft, action: 'edit' | 'delete' | 'send', fields?: DraftFields) => Promise<ChangeOutcome>
  /** Set while the form holds changes not saved: leaving the draft then asks first. */
  leavingRef: RefObject<Leaving | null>
}

/**
 * A draft open alone on the Drafts tab (a new email, or a reply whose conversation can not
 * be read): the quiet way back, named after the list, and its position; then the draft
 * (DraftCard), its subject as the title. While the draft is being read only the way back
 * shows.
 */
export function DraftOpen({ back, pos, open, failure, waiting, onBack, onChange, leavingRef }: OpenProps) {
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
        {pos !== null && <span className="shrink-0 text-meta text-ink-muted tabular-nums">Draft {pos}</span>}
      </div>
      {open ? (
        <DraftCard
          open={open}
          within={null}
          failure={failure}
          waiting={waiting}
          arriving={false}
          onChange={(action, fields) => onChange(open, action, fields)}
          leavingRef={leavingRef}
        />
      ) : (
        <Failure line={failure} />
      )}
    </>
  )
}

interface CardProps {
  open: OpenDraft
  /**
   * `null` for a draft open alone: its subject the pinned title, its text scrolling, its foot
   * pinned under it. Else the id of the conversation it is drawn in, at its end: marked
   * "Draft", its foot under its text.
   */
  within: string | null
  /** The line that says the last thing tried failed (a draft open alone). */
  failure: string | null
  waiting: boolean
  /** The person opened this draft from the Drafts tab: it takes the focus once drawn, in sight. */
  arriving: boolean
  onChange: DraftChange
  leavingRef: RefObject<Leaving | null>
}

/**
 * A draft: whom it is to, for a reply open alone the subject of the email it answers (one
 * quiet line: never that email's text), and its text. Under them the foot: "Send" (not while
 * a question waits on the draft), "Edit" and "Delete". "Send" asks first in the foot's place,
 * naming whom it goes to (a reply, or an email) with the subject under it ("Send" or "Not
 * yet"); while it is sent its button says so, and a refusal closes the question with its line
 * under the actions. "Edit" turns the recipient, the subject and the text into labelled
 * fields in place (the text a field that grows with it), with "Save" and "Cancel" in the foot
 * and the line of a refusal under them; Escape cancels. In a reply's form, a subject typed
 * that is not its conversation's says under the field that it sends the draft as a new email
 * (startsNewEmail). Leaving the draft by hand in the island while the form holds changes not
 * saved (back, another app from the menu under the app's name, the island closed by its
 * button, Escape or a press outside) asks once, in the foot's place, before they are
 * discarded. "Delete" puts its confirm in the foot's place.
 */
export function DraftCard({ open, within, failure, waiting, arriving, onChange, leavingRef }: CardProps) {
  const [foot, dispatch] = useReducer(footAfter<DraftFields>, FOOT_AT_START)
  // The field the last refusal is about, and the leaving waiting on the person's answer.
  const [flagged, setFlagged] = useState<keyof DraftFields | null>(null)
  const [asking, setAsking] = useState<{ go: () => void; from: Element | null } | null>(null)
  const fields = useRef<Partial<Record<keyof DraftFields, HTMLInputElement | HTMLTextAreaElement | null>>>({})
  const editButton = useRef<HTMLButtonElement>(null)
  const deleteButton = useRef<HTMLButtonElement>(null)
  const sendButton = useRef<HTMLButtonElement>(null)
  const notYetButton = useRef<HTMLButtonElement>(null)
  const keepEditing = useRef<HTMLButtonElement>(null)
  const ids = draftIds(within === null ? null : open.ref.id)
  const alone = within === null

  const editing = foot.mode === 'correcting' ? foot : null
  const erasing = foot.mode === 'erasing' ? foot : null
  const dirty = editing !== null && fieldsChanged(editing.draft, draftFields(open))

  // Opened by the person from the Drafts tab, the draft at its conversation's end takes the
  // focus once it is drawn (after the way back, which takes it as the island opens it).
  const blockId = ids.block
  useEffect(() => {
    if (arriving) handFocusTo(blockId)
  }, [arriving, blockId])

  // While the form holds changes not saved, leaving the draft is held back to ask first.
  useEffect(() => {
    if (!dirty) return
    const hold: Leaving = (go) => {
      setAsking({ go, from: document.activeElement })
      return true
    }
    leavingRef.current = hold
    return () => {
      if (leavingRef.current === hold) leavingRef.current = null
    }
  }, [dirty, leavingRef])
  if (asking !== null && !dirty) setAsking(null)

  // The focus follows the foot: into the form's first field, onto Delete (filled to
  // confirm) or "Not yet", and back to the button that opened it when it closes (after a
  // save, "Edit"; after a send refused, "Send", or "Edit" while it is not offered).
  const lastMode = useRef<Foot<DraftFields>['mode']>(foot.mode)
  useEffect(() => {
    const was = lastMode.current
    lastMode.current = foot.mode
    if (was === foot.mode) return
    if (foot.mode === 'correcting') fields.current.to?.focus()
    else if (foot.mode === 'erasing') deleteButton.current?.focus()
    else if (foot.mode === 'confirming') notYetButton.current?.focus()
    else if (was === 'correcting') editButton.current?.focus()
    else if (was === 'confirming') (sendButton.current ?? editButton.current)?.focus()
    else deleteButton.current?.focus()
  }, [foot.mode])

  // Asked whether to discard, the focus is on "Keep editing".
  const isAsking = asking !== null
  useEffect(() => {
    if (isAsking) keepEditing.current?.focus()
  }, [isAsking])

  // A refusal about one field puts the focus in it.
  useEffect(() => {
    if (flagged !== null) fields.current[flagged]?.focus()
  }, [flagged])

  async function send(action: 'edit' | 'delete' | 'send', draft?: DraftFields) {
    if (foot.mode === 'actions' || foot.saving) return
    setFlagged(null)
    dispatch({ type: 'send' })
    const outcome = await onChange(action, draft)
    dispatch({ type: 'answer', outcome })
    if (!outcome.done && !outcome.close && outcome.field !== undefined) setFlagged(outcome.field as keyof DraftFields)
  }

  function keep() {
    const from = asking?.from
    setAsking(null)
    if (from instanceof HTMLElement && from.isConnected) from.focus()
    else fields.current.to?.focus()
  }

  const line = foot.mode !== 'actions' ? foot.line : null
  const newEmail = editing !== null && startsNewEmail(open, editing.draft.subject)

  const content = editing ? (
    <form
      id={ids.form}
      aria-label="Edit the draft"
      // The backend checks the fields and says what is wrong, in the island's words.
      noValidate
      onSubmit={(event) => {
        event.preventDefault()
        void send('edit', editing.draft)
      }}
      onKeyDown={(event) => {
        // Escape here drops the changes, and leaves the island open.
        if (event.key !== 'Escape') return
        event.stopPropagation()
        if (!editing.saving) dispatch({ type: 'cancel' })
      }}
      className={`flex flex-col gap-4 ${alone ? 'pt-2 pb-4' : ''}`}
    >
      {DRAFT_FIELDS.map(({ name, label }) => {
        const describedBy = [
          flagged === name && line !== null ? ids.line : null,
          name === 'subject' && newEmail ? ids.subjectLine : null,
        ].filter((id) => id !== null)
        const shared = {
          id: ids.field(name),
          value: editing.draft[name],
          readOnly: editing.saving,
          'aria-invalid': flagged === name || undefined,
          'aria-describedby': describedBy.length > 0 ? describedBy.join(' ') : undefined,
          className:
            'w-full rounded-row border border-rule bg-transparent px-3.5 py-2.5 text-message text-ink aria-invalid:border-ink',
        }
        const edit = (value: string) => dispatch({ type: 'edit', draft: { ...editing.draft, [name]: value } })
        return (
          <div key={name} className="flex flex-col gap-1.5">
            <label htmlFor={ids.field(name)} className="text-meta font-medium text-ink-muted">
              {label}
            </label>
            {name === 'body' ? (
              <textarea
                {...shared}
                ref={(element) => {
                  fields.current[name] = element
                }}
                rows={4}
                onChange={(event) => edit(event.target.value)}
                className={`${shared.className} field-sizing-content min-h-[calc(4lh+1.25rem)] resize-none`}
              />
            ) : (
              <input
                {...shared}
                ref={(element) => {
                  fields.current[name] = element
                }}
                type={name === 'to' ? 'email' : 'text'}
                autoComplete={name === 'to' ? 'email' : 'off'}
                onChange={(event) => edit(event.target.value)}
                className={`${shared.className} min-h-11`}
              />
            )}
            {name === 'subject' && <NewSubjectLine open={open} typed={editing.draft.subject} id={ids.subjectLine} />}
          </div>
        )
      })}
    </form>
  ) : (
    <div className={`flex flex-col gap-4 ${alone ? 'pb-4' : ''}`}>
      <div className="flex flex-col gap-1 text-meta text-ink-muted">
        <p className="wrap-break-word">
          To <span className="text-ink">{open.to}</span>
        </p>
        {alone && open.reply && (
          <p className="wrap-break-word">
            {open.reply.subject !== null ? `A reply to “${open.reply.subject}”` : 'A reply to an email'}
          </p>
        )}
      </div>
      <p className="max-w-measure text-body whitespace-pre-wrap wrap-break-word">{open.body}</p>
    </div>
  )

  // The confirm and the question are said as they come: always there, empty until then, so they are heard.
  const said = (
    <p aria-live="polite" className="sr-only">
      {foot.mode === 'erasing'
        ? DELETE_DRAFT_QUESTION
        : foot.mode === 'confirming'
          ? sendQuestion(open.to, open.reply !== null)
          : asking
            ? DISCARD_QUESTION
            : ''}
    </p>
  )

  const footer = asking ? (
    <div
      role="group"
      aria-labelledby={ids.discardQuestion}
      onKeyDown={(event) => {
        // Escape here keeps the changes, and leaves the island open.
        if (event.key !== 'Escape') return
        event.stopPropagation()
        keep()
      }}
      className="flex flex-col gap-2"
    >
      <h4 id={ids.discardQuestion} className="font-display text-title">
        {DISCARD_QUESTION}
      </h4>
      <div className="flex flex-wrap gap-2 pt-2">
        <button
          type="button"
          onClick={() => {
            const { go } = asking
            setAsking(null)
            go()
          }}
          className={FILLED}
        >
          Discard
        </button>
        <button ref={keepEditing} type="button" onClick={keep} className={QUIET}>
          Keep editing
        </button>
      </div>
    </div>
  ) : foot.mode === 'confirming' ? (
    // Escape here keeps the draft unsent, and leaves the island open. Send stays filled:
    // it goes out of the Mac.
    <QuietConfirm
      id={ids.sendQuestion}
      question={
        <h4 id={ids.sendQuestion} className="me-1 text-row font-normal wrap-break-word text-ink-muted">
          {sendQuestion(open.to, open.reply !== null)}
        </h4>
      }
      action={
        <>
          <SendIcon />
          {foot.saving ? SENDING : 'Send'}
        </>
      }
      actionClass={FILLED}
      keepLabel="Not yet"
      keepRef={notYetButton}
      saving={foot.saving}
      line={foot.line}
      detail={<p className="text-meta wrap-break-word text-ink-muted">{open.subject}</p>}
      onAction={() => void send('send', draftFields(open))}
      onKeep={() => dispatch({ type: 'cancel' })}
    />
  ) : editing ? (
    <div
      onKeyDown={(event) => {
        // Escape on Save or Cancel drops the changes too, as in the form.
        if (event.key !== 'Escape') return
        event.stopPropagation()
        if (!editing.saving) dispatch({ type: 'cancel' })
      }}
      className="flex flex-col gap-2"
    >
      <div className="flex flex-wrap gap-2">
        <button type="submit" form={ids.form} aria-disabled={editing.saving || undefined} className={FILLED}>
          Save
        </button>
        <button
          type="button"
          aria-disabled={editing.saving || undefined}
          onClick={() => {
            if (!editing.saving) dispatch({ type: 'cancel' })
          }}
          className={QUIET}
        >
          Cancel
        </button>
      </div>
      {editing.line !== null && (
        <p id={ids.line} role="status" className="text-meta text-ink-muted">
          {editing.line}
        </p>
      )}
    </div>
  ) : (
    // The actions, and the confirm before a delete in their place: Delete filled in the
    // danger colour, the focus on it, "Cancel" where "Edit" was, "Send" off; nothing moves
    // and no words are added (the group is named by the question for a screen reader).
    // Escape, or Cancel, keeps the draft and leaves the island open.
    <div
      role={erasing ? 'group' : undefined}
      aria-labelledby={erasing ? ids.deleteQuestion : undefined}
      onKeyDown={(event) => {
        if (!erasing || event.key !== 'Escape') return
        event.stopPropagation()
        dispatch({ type: 'cancel' })
      }}
    >
      {erasing && (
        <span id={ids.deleteQuestion} className="sr-only">
          {DELETE_DRAFT_QUESTION}
        </span>
      )}
      <div className="flex flex-wrap gap-2">
        {!waiting && (
          <button
            ref={sendButton}
            id={ids.send}
            type="button"
            aria-disabled={erasing !== null || undefined}
            onClick={() => {
              if (!erasing) dispatch({ type: 'confirm' })
            }}
            className={FILLED}
          >
            <SendIcon />
            Send<span className="sr-only"> this email</span>
          </button>
        )}
        <button
          ref={editButton}
          id={ids.edit}
          type="button"
          aria-disabled={erasing?.saving || undefined}
          onClick={() => {
            if (erasing) {
              dispatch({ type: 'cancel' })
              return
            }
            setFlagged(null)
            dispatch({ type: 'correct', text: draftFields(open) })
          }}
          className={QUIET}
        >
          <SwapLabel swapped={erasing !== null} to="Cancel">
            <PencilIcon />
            Edit
          </SwapLabel>
        </button>
        <button
          ref={deleteButton}
          type="button"
          aria-disabled={erasing?.saving || undefined}
          {...ownPress(() => {
            if (erasing) void send('delete')
            else dispatch({ type: 'erase' })
          })}
          className={erasing ? DANGER : QUIET}
        >
          <EraseIcon />
          Delete
        </button>
      </div>
      {erasing ? (
        // Said as it comes: always there, empty until then, so it is heard.
        <p role="status" className="pt-2 text-meta text-ink-muted empty:hidden">
          {erasing.line ?? ''}
        </p>
      ) : (
        foot.mode === 'actions' && foot.line !== null && <ActionsLine line={foot.line} detail={foot.detail} />
      )}
    </div>
  )

  if (alone) {
    return (
      <>
        {!editing && (
          <h3
            id={ids.heading}
            tabIndex={-1}
            className="shrink-0 px-5 pt-1 pb-4 font-display text-panel-title leading-[1.3] wrap-break-word @max-[32rem]:px-3.5 @max-[32rem]:pb-3"
          >
            {open.subject}
          </h3>
        )}
        <Failure line={failure} />
        {/* Another draft opened in its place starts at its top too. */}
        <IslandScroll key={open.ref.id} className="px-5 @max-[32rem]:px-3.5">
          {content}
        </IslandScroll>
        {said}
        <div className="shrink-0 border-t border-rule px-5 pt-4 pb-1 @max-[32rem]:px-3.5 @max-[32rem]:pt-3">{footer}</div>
      </>
    )
  }
  return (
    <InConversation id={ids.block} when={open.when}>
      {content}
      {said}
      <div className="pt-1">{footer}</div>
    </InConversation>
  )
}

/**
 * The quiet line under a reply's Subject field, there while the subject typed (`typed`)
 * would make the draft a new email when saved (startsNewEmail), as in Gmail.
 */
export function NewSubjectLine({ open, typed, id }: { open: OpenDraft; typed: string; id: string }) {
  if (!startsNewEmail(open, typed)) return null
  return (
    <p id={id} className="text-meta wrap-break-word text-ink-muted">
      {NEW_SUBJECT_LINE}
    </p>
  )
}

/**
 * A draft at the end of its conversation, after its last message: a section that says
 * "Draft" and when it was changed where a message says its sender and time, then the draft.
 * It takes the focus (and so comes into sight) when the person opened it from the Drafts tab.
 */
function InConversation({ id, when, children }: { id: string; when: string; children: ReactNode }) {
  const label = `${id}-mark`
  return (
    <section
      id={id}
      tabIndex={-1}
      aria-labelledby={label}
      className="flex scroll-mb-4 flex-col gap-3.5 border-t border-rule py-5 focus-visible:-outline-offset-2 @max-[32rem]:gap-3 @max-[32rem]:py-4"
    >
      <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <span id={label} className="text-row font-semibold">
          {DRAFT_MARK}
        </span>
        <span className="text-meta text-ink-muted">{when}</span>
      </p>
      {children}
    </section>
  )
}

/**
 * The line under a draft's actions after a send or a change was refused; a send refused for
 * Gmail's sign-in ends with the way to allow sending, in Settings. What Gmail said of a
 * refused send (`detail`) is a second, quieter line under it: Gmail's words as plain text,
 * set off by a hairline as quoted, wrapping.
 */
export function ActionsLine({ line, detail }: { line: string; detail?: string }) {
  return (
    <div role="status" className="pt-2 text-meta text-ink-muted">
      <p>
        {line}
        {line === SEND_SIGN_IN_LINE && (
          <>
            {' '}
            <ConnectionsLink>Allow sending in Settings</ConnectionsLink>
          </>
        )}
      </p>
      {detail !== undefined && (
        <p className="mt-1 border-s border-rule ps-2 wrap-break-word">Gmail said: {detail}</p>
      )}
    </div>
  )
}
