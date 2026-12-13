import { useEffect, useReducer, useRef, useState, type RefObject } from 'react'
import { FILLED, FOOT_AT_START, footAfter, QUIET, type ChangeOutcome, type Foot } from '../core/hand'
import {
  DELETE_DRAFT_QUESTION,
  DISCARD_QUESTION,
  DRAFT_EDIT_ID,
  DRAFT_FIELDS,
  DRAFT_HEADING_ID,
  DRAFT_SEND_ID,
  draftFieldId,
  draftFields,
  fieldsChanged,
  MAIL_BACK_ID,
  mailRowId,
  NEW_EMAIL_LINE,
  SENDING,
  sendQuestion,
  sentAsNew,
  type DraftFields,
  type Leaving,
} from '../core/mail'
import type { DraftRow, OpenDraft } from '../core/types'
import { useRowsArrive } from '../theme/motion'
import { Failure, WaitingLine } from './AppList'
import type { RowWait } from './AppShell'
import { BackIcon, EraseIcon, PencilIcon, SendIcon } from './Icons'
import { IslandScroll } from './Island'

/*
 * Mail's Drafts tab (AppShell.tsx draws the rest): the rows of the person's drafts, and a
 * draft open, read, edited by hand, deleted, or sent by the person's own press. A draft is
 * the person's own text, shown as plain text, never markup. Splash never sends one.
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
  /**
   * An edit, a delete or a send of the draft by hand (`.../act`; a send carries the
   * draft's fields as shown), answered with how it was taken.
   */
  onChange: (action: 'edit' | 'delete' | 'send', fields?: DraftFields) => Promise<ChangeOutcome>
  /** Set while the form holds changes not saved: leaving the draft then asks first. */
  leavingRef: RefObject<Leaving | null>
}

/**
 * A draft open on the Drafts tab: the quiet way back, named after the list, and its
 * position; its subject as the title, pinned; then whom it is to, for a reply the subject
 * of the email it answers (one quiet line: never that email's text; for a draft that
 * reads as a reply but answers none, that it goes as a new email), and its text, which
 * scroll. Under them the foot: "Send" (not while a question waits on the draft), "Edit"
 * and "Delete". "Send" asks first in the foot's place, naming whom it goes to (a reply,
 * or an email) with the subject under it ("Send" or "Not yet"); while it is sent its
 * button says so, and a
 * refusal closes the question with its line under the actions. "Edit" turns the
 * recipient, the subject and the text into labelled fields in place (the text a field
 * that grows with it), with "Save" and "Cancel" in the foot and the line of a refusal
 * under them; Escape cancels.
 * Leaving the draft by hand in the island while the form holds changes not saved (back,
 * another app from the menu under the app's name, the island closed by its button, Escape
 * or a press outside) asks once, in the foot's place, before they are discarded. "Delete" puts its
 * confirm in the foot's place. While the draft is being read only the way back shows.
 */
export function DraftOpen({ back, pos, open, failure, waiting, onBack, onChange, leavingRef }: OpenProps) {
  const [foot, dispatch] = useReducer(footAfter<DraftFields>, FOOT_AT_START)
  // The field the last refusal is about, and the leaving waiting on the person's answer.
  const [flagged, setFlagged] = useState<keyof DraftFields | null>(null)
  const [asking, setAsking] = useState<{ go: () => void; from: Element | null } | null>(null)
  const fields = useRef<Partial<Record<keyof DraftFields, HTMLInputElement | HTMLTextAreaElement | null>>>({})
  const editButton = useRef<HTMLButtonElement>(null)
  const deleteButton = useRef<HTMLButtonElement>(null)
  const sendButton = useRef<HTMLButtonElement>(null)
  const keepButton = useRef<HTMLButtonElement>(null)
  const notYetButton = useRef<HTMLButtonElement>(null)
  const keepEditing = useRef<HTMLButtonElement>(null)

  const editing = foot.mode === 'correcting' ? foot : null
  const dirty = open !== undefined && editing !== null && fieldsChanged(editing.draft, draftFields(open))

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

  // The focus follows the foot: into the form's first field, onto "Keep it" or "Not yet",
  // and back to the button that opened it when it closes (after a save, "Edit"; after a
  // send refused, "Send", or "Edit" while it is not offered).
  const lastMode = useRef<Foot<DraftFields>['mode']>(foot.mode)
  useEffect(() => {
    const was = lastMode.current
    lastMode.current = foot.mode
    if (was === foot.mode) return
    if (foot.mode === 'correcting') fields.current.to?.focus()
    else if (foot.mode === 'erasing') keepButton.current?.focus()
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

  const lineId = 'draft-line'
  const line = foot.mode !== 'actions' ? foot.line : null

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
      {open && !editing && (
        <h3
          id={DRAFT_HEADING_ID}
          tabIndex={-1}
          className="shrink-0 px-5 pt-1 pb-4 font-display text-panel-title leading-[1.3] wrap-break-word @max-[32rem]:px-3.5 @max-[32rem]:pb-3"
        >
          {open.subject}
        </h3>
      )}
      <Failure line={failure} />
      {open && (
        // Another draft opened in its place starts at its top too.
        <IslandScroll key={open.ref.id} className="px-5 @max-[32rem]:px-3.5">
          {editing ? (
            <form
              id="draft-form"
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
              className="flex flex-col gap-4 pt-2 pb-4"
            >
              {DRAFT_FIELDS.map(({ name, label }) => {
                const shared = {
                  id: draftFieldId(name),
                  value: editing.draft[name],
                  readOnly: editing.saving,
                  'aria-invalid': flagged === name || undefined,
                  'aria-describedby': flagged === name && line !== null ? lineId : undefined,
                  className:
                    'w-full rounded-row border border-rule bg-transparent px-3.5 py-2.5 text-message text-ink aria-invalid:border-ink',
                }
                const edit = (value: string) => dispatch({ type: 'edit', draft: { ...editing.draft, [name]: value } })
                return (
                  <div key={name} className="flex flex-col gap-1.5">
                    <label htmlFor={draftFieldId(name)} className="text-meta font-medium text-ink-muted">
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
                  </div>
                )
              })}
            </form>
          ) : (
            <div className="flex flex-col gap-4 pb-4">
              <div className="flex flex-col gap-1 text-meta text-ink-muted">
                <p className="wrap-break-word">
                  To <span className="text-ink">{open.to}</span>
                </p>
                {open.reply && (
                  <p className="wrap-break-word">
                    {open.reply.subject !== null ? `A reply to “${open.reply.subject}”` : 'A reply to an email'}
                  </p>
                )}
                {sentAsNew(open) && <p className="wrap-break-word">{NEW_EMAIL_LINE}</p>}
              </div>
              <p className="max-w-measure text-body whitespace-pre-wrap wrap-break-word">{open.body}</p>
            </div>
          )}
        </IslandScroll>
      )}
      {/* The confirm and the question are said as they come: always there, empty until then, so they are heard. */}
      <p aria-live="polite" className="sr-only">
        {foot.mode === 'erasing'
          ? DELETE_DRAFT_QUESTION
          : foot.mode === 'confirming' && open
            ? sendQuestion(open.to, open.reply !== null)
            : asking
              ? DISCARD_QUESTION
              : ''}
      </p>
      {open && (
        <div className="shrink-0 border-t border-rule px-5 pt-4 pb-1 @max-[32rem]:px-3.5 @max-[32rem]:pt-3">
          {asking ? (
            <div
              role="group"
              aria-labelledby="discard-question"
              onKeyDown={(event) => {
                // Escape here keeps the changes, and leaves the island open.
                if (event.key !== 'Escape') return
                event.stopPropagation()
                keep()
              }}
              className="flex flex-col gap-2"
            >
              <h4 id="discard-question" className="font-display text-title">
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
            <div
              role="group"
              aria-labelledby="send-question"
              onKeyDown={(event) => {
                // Escape here keeps the draft unsent, and leaves the island open.
                if (event.key !== 'Escape') return
                event.stopPropagation()
                if (!foot.saving) dispatch({ type: 'cancel' })
              }}
              className="flex flex-col gap-2"
            >
              <h4 id="send-question" className="font-display text-title wrap-break-word">
                {sendQuestion(open.to, open.reply !== null)}
              </h4>
              <p className="text-meta wrap-break-word text-ink-muted">{open.subject}</p>
              <div className="flex flex-wrap gap-2 pt-2">
                <button
                  type="button"
                  aria-disabled={foot.saving || undefined}
                  onClick={() => void send('send', draftFields(open))}
                  className={FILLED}
                >
                  <SendIcon />
                  {foot.saving ? SENDING : 'Send'}
                </button>
                <button
                  ref={notYetButton}
                  type="button"
                  aria-disabled={foot.saving || undefined}
                  onClick={() => {
                    if (!foot.saving) dispatch({ type: 'cancel' })
                  }}
                  className={QUIET}
                >
                  Not yet
                </button>
              </div>
              {foot.line !== null && (
                <p role="status" className="text-meta text-ink-muted">
                  {foot.line}
                </p>
              )}
            </div>
          ) : foot.mode === 'erasing' ? (
            <div
              role="group"
              aria-labelledby="delete-question"
              onKeyDown={(event) => {
                // Escape here keeps the draft, and leaves the island open.
                if (event.key !== 'Escape') return
                event.stopPropagation()
                if (!foot.saving) dispatch({ type: 'cancel' })
              }}
              className="flex flex-col gap-2"
            >
              <h4 id="delete-question" className="font-display text-title">
                {DELETE_DRAFT_QUESTION}
              </h4>
              <div className="flex flex-wrap gap-2 pt-2">
                <button
                  type="button"
                  aria-disabled={foot.saving || undefined}
                  onClick={() => void send('delete')}
                  className={FILLED}
                >
                  Delete
                </button>
                <button
                  ref={keepButton}
                  type="button"
                  aria-disabled={foot.saving || undefined}
                  onClick={() => {
                    if (!foot.saving) dispatch({ type: 'cancel' })
                  }}
                  className={QUIET}
                >
                  Keep it
                </button>
              </div>
              {foot.line !== null && (
                <p role="status" className="text-meta text-ink-muted">
                  {foot.line}
                </p>
              )}
            </div>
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
                <button type="submit" form="draft-form" aria-disabled={editing.saving || undefined} className={FILLED}>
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
                <p id={lineId} role="status" className="text-meta text-ink-muted">
                  {editing.line}
                </p>
              )}
            </div>
          ) : (
            <>
              <div className="flex flex-wrap gap-2">
                {!waiting && (
                  <button
                    ref={sendButton}
                    id={DRAFT_SEND_ID}
                    type="button"
                    onClick={() => dispatch({ type: 'confirm' })}
                    className={FILLED}
                  >
                    <SendIcon />
                    Send<span className="sr-only"> this email</span>
                  </button>
                )}
                <button
                  ref={editButton}
                  id={DRAFT_EDIT_ID}
                  type="button"
                  onClick={() => {
                    setFlagged(null)
                    dispatch({ type: 'correct', text: draftFields(open) })
                  }}
                  className={QUIET}
                >
                  <PencilIcon />
                  Edit
                </button>
                <button ref={deleteButton} type="button" onClick={() => dispatch({ type: 'erase' })} className={QUIET}>
                  <EraseIcon />
                  Delete
                </button>
              </div>
              {foot.mode === 'actions' && foot.line !== null && (
                <p role="status" className="pt-2 text-meta text-ink-muted">
                  {foot.line}
                </p>
              )}
            </>
          )}
        </div>
      )}
    </>
  )
}
