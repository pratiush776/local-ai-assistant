import { useContext, useEffect, useReducer, useRef, useState, type ReactNode, type RefObject } from 'react'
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
  type SourceAsks,
} from '../core/hand'
import {
  ANSWER_MS,
  DELETE_DRAFT_QUESTION,
  DraftAnswers,
  DISCARD_QUESTION,
  DRAFT_FIELDS,
  DRAFT_MARK,
  draftFields,
  draftIds,
  fieldsChanged,
  GMAIL_ASKS,
  MAIL_BACK_ID,
  mailRowId,
  NEW_SUBJECT_LINE,
  SEND_SIGN_IN_LINE,
  refusedSend,
  SENDING,
  sendQuestion,
  sendTo,
  startsNewEmail,
  type DraftAction,
  type DraftFields,
  type Leaving,
} from '../core/mail'
import type { DraftRow, OpenDraft } from '../core/types'
import { useRowsArrive } from '../theme/motion'
import { handFocusTo } from '../theme/panel'
import { Failure, WaitingLine } from './AppList'
import type { RowWait } from './AppShell'
import { BackBar } from './BackBar'
import { EraseIcon, PencilIcon, SendIcon } from './Icons'
import { IslandScroll } from './Island'
import { SwapLabel } from './RowControls'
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
 * An action on a draft by hand. Only an explicit send can deliver a message.
 * Checking or acknowledging a previous attempt never submits the draft again.
 */
type DraftChange = (action: DraftAction, fields?: DraftFields) => Promise<ChangeOutcome>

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
  onChange: (draft: OpenDraft, action: DraftAction, fields?: DraftFields) => Promise<ChangeOutcome>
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
      <BackBar id={MAIL_BACK_ID} back={back} onBack={onBack}>
        {pos !== null && <span className="shrink-0 text-meta text-ink-muted tabular-nums">Draft {pos}</span>}
      </BackBar>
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
  // A focus refresh can replace open while the editor or confirmation is on screen.
  // Save against the version the person started with, even on a second attempt.
  const original = useRef(draftFields(open))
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

  // The question before the send (the app's own, or Gmail's: `asked`) waits on the
  // person's answer; or the send, or the answer, is on its way (`sending`).
  const confirming = foot.mode === 'confirming' ? foot : null
  const asked = confirming !== null && !confirming.saving ? (confirming.asks ?? null) : null
  const stage: FootStage =
    foot.mode === 'confirming' ? (foot.saving ? 'sending' : 'question') : foot.mode

  // The focus follows the foot: into the form's first field, onto Delete (filled to
  // confirm) or the question's Cancel, and back to the button that opened it when it
  // closes (after a save, "Edit"; after a send refused, "Send", or "Edit" while it is not
  // offered). While a send is on its way it stays where it was.
  const lastStage = useRef<FootStage>(stage)
  useEffect(() => {
    const was = lastStage.current
    lastStage.current = stage
    if (was === stage || stage === 'sending') return
    if (stage === 'correcting') fields.current.to?.focus()
    else if (stage === 'erasing') deleteButton.current?.focus()
    else if (stage === 'question') notYetButton.current?.focus()
    else if (was === 'correcting') editButton.current?.focus()
    else if (was === 'question' || was === 'sending') (sendButton.current ?? editButton.current)?.focus()
    else deleteButton.current?.focus()
  }, [stage])

  // Gmail's question waits on the person: not answered in `ANSWER_MS`, it is declined and
  // the foot says so; left unanswered (the draft left, the island closed, the page gone),
  // it is declined too. The decline goes out with the page when the page goes away.
  const answerDraft = useContext(DraftAnswers)
  const answerRef = useRef(answerDraft)
  const openRef = useRef(open)
  useEffect(() => {
    answerRef.current = answerDraft
    openRef.current = open
  })
  const live = useRef(true)
  useEffect(() => {
    live.current = true
    return () => {
      live.current = false
    }
  }, [])
  const waitingAsk = useRef<SourceAsks | null>(null)
  useEffect(() => {
    waitingAsk.current = asked
  }, [asked])
  const askedId = asked?.id ?? null
  useEffect(() => {
    if (askedId === null) return
    const decline = (keepalive: boolean) => {
      const waiting = waitingAsk.current
      if (waiting === null) return null
      waitingAsk.current = null
      return answerRef.current(openRef.current, { id: waiting.id, accept: false, keepalive })
    }
    const timer = setTimeout(() => {
      dispatch({ type: 'send' })
      void decline(false)?.then((outcome) =>
        dispatch({
          type: 'answer',
          // A confirmed decline closes silently. Keep an uncertain result visible.
          outcome: !outcome.done && outcome.line === null ? refusedSend('unanswered') : outcome,
        }),
      )
    }, ANSWER_MS)
    const away = () => void decline(true)
    window.addEventListener('pagehide', away)
    return () => {
      clearTimeout(timer)
      window.removeEventListener('pagehide', away)
      void decline(true)
    }
  }, [askedId])

  async function pressSend() {
    if (foot.mode !== 'actions' || waiting) return
    setFlagged(null)
    if (!open.confirms) {
      dispatch({ type: 'confirm' })
      return
    }
    dispatch({ type: 'press' })
    const outcome = await onChange('send', draftFields(open))
    // Left before Gmail's question came, it is declined: no one is there to answer it.
    if (!live.current && !outcome.done && outcome.asks !== undefined) {
      void answerRef.current(open, { id: outcome.asks.id, accept: false, keepalive: true })
      return
    }
    dispatch({ type: 'answer', outcome })
  }

  /**
   * The question's Send, or its Cancel: the app's own sends, or closes; Gmail's is answered,
   * with the option picked (`choice`, its position) where Gmail asks a choice.
   */
  async function answerQuestion(accept: boolean, choice?: number) {
    if (confirming === null || confirming.saving) return
    const answering = confirming.asks
    if (answering === undefined) {
      if (accept) void send('send', draftFields(open))
      else dispatch({ type: 'cancel' })
      return
    }
    waitingAsk.current = null
    dispatch({ type: 'send' })
    dispatch({ type: 'answer', outcome: await answerDraft(open, { id: answering.id, accept, choice }) })
  }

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
    const before = original.current
    const fieldsToSave = action === 'edit' && draft
      ? { ...draft, before_to: before.to, before_subject: before.subject, before_body: before.body }
      : action === 'delete' ? before : draft
    const outcome = await onChange(action, fieldsToSave)
    dispatch({ type: 'answer', outcome })
    if (!outcome.done && !outcome.close && outcome.field !== undefined) setFlagged(outcome.field as keyof DraftFields)
  }

  function keep() {
    const from = asking?.from
    setAsking(null)
    if (from instanceof HTMLElement && from.isConnected) from.focus()
    else fields.current.to?.focus()
  }

  /** The form's Cancel, or Escape in it: the changes are dropped, unless they are being saved. */
  function cancelEdit() {
    if (editing && !editing.saving) dispatch({ type: 'cancel' })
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
      // Escape here drops the changes, and leaves the island open.
      onKeyDown={escapeKey(cancelEdit)}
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
        : foot.mode === 'confirming' && (foot.asks !== undefined || !open.confirms)
          ? [sendQuestion(open.to, open.reply !== null), foot.asks && `${GMAIL_ASKS} ${foot.asks.text}`]
              .filter(Boolean)
              .join(' ')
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
        // Escape here keeps the changes, and leaves the island open. (Inline: `keep` reads
        // a ref, which may not be handed to a call made while drawing.)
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
  ) : editing ? (
    // Escape on Save or Cancel drops the changes too, as in the form.
    <div onKeyDown={escapeKey(cancelEdit)} className="flex flex-col gap-2">
      <div className="flex flex-wrap gap-2">
        <button type="submit" form={ids.form} aria-disabled={editing.saving || undefined} className={FILLED}>
          Save
        </button>
        <button
          type="button"
          aria-disabled={editing.saving || undefined}
          onClick={cancelEdit}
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
  ) : open.unconfirmed || (open.sending && !confirming) ? (
    <CheckDelivery
      key={open.unconfirmed ?? 'sending'}
      uncertain={!!open.unconfirmed}
      waiting={waiting}
      onChange={onChange}
    />
  ) : (
    <DraftFoot
      open={open}
      foot={foot}
      ids={ids}
      waiting={waiting}
      sendRef={sendButton}
      editRef={editButton}
      deleteRef={deleteButton}
      cancelRef={notYetButton}
      onSend={() => void pressSend()}
      onAnswer={(accept, choice) => void answerQuestion(accept, choice)}
      onEdit={() => {
        if (erasing) {
          dispatch({ type: 'cancel' })
          return
        }
        setFlagged(null)
        original.current = draftFields(open)
        dispatch({ type: 'correct', text: original.current })
      }}
      onDelete={() => {
        if (erasing) void send('delete')
        else {
          original.current = draftFields(open)
          dispatch({ type: 'erase' })
        }
      }}
      onKeep={() => dispatch({ type: 'cancel' })}
    />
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

/** Checking a previous attempt can only refresh the draft or release the hold.
 * Sending again always requires a separate press and confirmation. */
function CheckDelivery({
  uncertain,
  waiting,
  onChange,
}: {
  uncertain: boolean
  waiting: boolean
  onChange: DraftChange
}) {
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)

  async function check() {
    if (busy) return
    setBusy(true)
    try {
      const result = await onChange(uncertain ? 'acknowledge_send' : 'check_send')
      setFailed(!result.done)
    } catch {
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex flex-wrap items-center justify-between gap-2.5">
      <p role="status" className="min-w-0 flex-[1_1_14rem] text-meta text-ink">
        {uncertain
          ? 'This email may have been sent. Check Sent in Gmail before unlocking the draft.'
          : 'Sending is still in progress.'}
        {failed && ' Couldn’t update the draft. Try again.'}
      </p>
      <button disabled={busy || waiting} type="button" className={QUIET} onClick={() => void check()}>
        {busy ? 'Checking…' : uncertain ? 'I checked Sent' : 'Check again'}
      </button>
    </div>
  )
}

/** Where a draft's foot is: what the focus follows, and what the answer to Gmail's question waits on. */
type FootStage = 'actions' | 'correcting' | 'erasing' | 'question' | 'sending'

/**
 * The foot of a draft not being edited, one control in every state: the actions ("Send",
 * "Edit", "Delete"); a delete asked in place (Delete filled in the danger colour, "Cancel"
 * where "Edit" was, Send off); the press of Send (its words turn to "Sending…" in place, the
 * others off); the question before the send, in the actions' place: one line of what will
 * happen ("Send to …", the subject after it, muted, cut to one line) and, for Gmail's own
 * question, a muted line of its words ("Gmail asks: …", at most two lines), with "Cancel"
 * and "Send" at the foot's end (Send says "Sending…" while the answer goes, Cancel gone);
 * and the line of a refusal, with what Gmail said under it, where the question's words
 * were. Every state is laid out at once, the ones not shown invisible, in two cells (the
 * words, the buttons), so at any window width the actions, the question (the app's or
 * Gmail's), the press and the answer on its way keep one height and width, and nothing
 * above the foot moves. A refusal's line takes the question's place too; only what Gmail
 * said of it, wrapping in full, may make the foot taller, downward. Escape cancels a
 * question or a delete, and leaves the island open.
 */
export function DraftFoot({
  open,
  foot,
  ids,
  waiting,
  sendRef,
  editRef,
  deleteRef,
  cancelRef,
  onSend,
  onAnswer,
  onEdit,
  onDelete,
  onKeep,
}: {
  open: OpenDraft
  /** Never the form's: the form has a foot of its own. */
  foot: Foot<DraftFields>
  ids: ReturnType<typeof draftIds>
  waiting: boolean
  sendRef: RefObject<HTMLButtonElement | null>
  editRef: RefObject<HTMLButtonElement | null>
  deleteRef: RefObject<HTMLButtonElement | null>
  cancelRef: RefObject<HTMLButtonElement | null>
  onSend: () => void
  /** Cancel (`false`), Send, or the option picked of Gmail's choice (`choice`, its position). */
  onAnswer: (accept: boolean, choice?: number) => void
  onEdit: () => void
  onDelete: () => void
  onKeep: () => void
}) {
  const erasing = foot.mode === 'erasing' ? foot : null
  const confirming = foot.mode === 'confirming' ? foot : null
  // The press of Send where Gmail asks its own question: on its way, nothing asked yet.
  const pressed = confirming !== null && confirming.saving && confirming.asks === undefined && open.confirms
  const asking = confirming !== null && !pressed
  const answering = asking && confirming.saving
  const asks = confirming?.asks
  // Gmail's own options, when it asks a choice: one button each, in its words and order.
  const choices = asking ? (asks?.choices ?? null) : null
  const line = foot.mode === 'actions' || foot.mode === 'erasing' ? foot.line : null
  const detail = foot.mode === 'actions' ? foot.detail : undefined
  const busy = pressed || (erasing?.saving ?? false)
  const shown = (on: boolean) => (on ? '' : 'invisible')
  const title = `${sendTo(open.to)} · ${open.subject}`

  return (
    <div
      className={`grid items-start gap-x-4 gap-y-2.5 @max-[32rem]:grid-cols-1 ${choices ? 'grid-cols-1' : 'grid-cols-[minmax(0,1fr)_auto]'}`}
    >
      {/* The words: the question's, or a refusal's; both in one cell. */}
      <div className="grid min-w-0 *:col-start-1 *:row-start-1">
        <div className={`min-w-0 ${shown(asking)}`}>
          <p id={ids.sendQuestion} title={title} className="truncate text-row text-ink">
            {sendTo(open.to)}
            <span className="text-ink-muted"> · {open.subject}</span>
          </p>
          <p className="line-clamp-2 min-h-[2lh] text-meta wrap-break-word text-ink-muted">
            {asks === undefined ? '' : `${GMAIL_ASKS} ${asks.text}`}
          </p>
        </div>
        {/* Said as it comes: always there, empty until then, so it is heard. */}
        <ActionsLine line={asking ? null : line} detail={asking ? undefined : detail} />
      </div>
      {/* The buttons, at the foot's end: the actions, or the question's; both in one cell. */}
      <div className="grid justify-items-end *:col-start-1 *:row-start-1 @max-[32rem]:justify-items-start">
        <div
          role={erasing ? 'group' : undefined}
          aria-labelledby={erasing ? ids.deleteQuestion : undefined}
          onKeyDown={escapeKey(onKeep, erasing !== null)}
          className={`flex flex-wrap gap-2 ${shown(!asking)}`}
        >
          {erasing && (
            <span id={ids.deleteQuestion} className="sr-only">
              {DELETE_DRAFT_QUESTION}
            </span>
          )}
          {!waiting && (
            <button
              ref={sendRef}
              id={ids.send}
              type="button"
              aria-disabled={erasing !== null || pressed || undefined}
              onClick={() => {
                if (!erasing && !pressed) onSend()
              }}
              className={FILLED}
            >
              <SwapLabel swapped={pressed} to={SENDING}>
                <SendIcon />
                Send<span className="sr-only"> this email</span>
              </SwapLabel>
            </button>
          )}
          <button
            ref={editRef}
            id={ids.edit}
            type="button"
            aria-disabled={busy || undefined}
            onClick={() => {
              if (!busy) onEdit()
            }}
            className={QUIET}
          >
            <SwapLabel swapped={erasing !== null} to="Cancel">
              <PencilIcon />
              Edit
            </SwapLabel>
          </button>
          <button
            ref={deleteRef}
            type="button"
            aria-disabled={busy || undefined}
            {...ownPress(() => {
              if (!busy) onDelete()
            })}
            className={erasing ? DANGER : QUIET}
          >
            <EraseIcon />
            Delete
          </button>
        </div>
        <div
          role="group"
          aria-labelledby={ids.sendQuestion}
          onKeyDown={escapeKey(() => onAnswer(false), asking)}
          className={`flex items-center gap-2 ${choices ? 'flex-wrap justify-end @max-[32rem]:justify-start ' : ''}${shown(asking)}`}
        >
          <button
            ref={cancelRef}
            type="button"
            onClick={() => onAnswer(false)}
            className={`flex min-h-11 min-w-11 cursor-pointer items-center justify-center px-3 text-row text-ink-muted pointer-fine:hover:text-ink ${shown(!answering)}`}
          >
            Cancel
          </button>
          {choices ? (
            // One weight for all: Splash does not know which of Gmail's options sends.
            choices.map((label, index) => (
              <button
                key={index}
                type="button"
                title={label}
                aria-disabled={answering || undefined}
                onClick={() => {
                  if (!answering) onAnswer(true, index)
                }}
                className={`${QUIET} max-w-64`}
              >
                <span className="truncate">{label}</span>
              </button>
            ))
          ) : (
            <button
              type="button"
              aria-disabled={answering || undefined}
              onClick={() => {
                if (!answering) onAnswer(true)
              }}
              className={FILLED}
            >
              <SwapLabel swapped={answering} to={SENDING}>
                <SendIcon />
                Send
              </SwapLabel>
            </button>
          )}
        </div>
      </div>
    </div>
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
 * The line in a draft's foot after a send or a change was refused (none: `null`; the status
 * stays, empty, so a line is heard as it comes); a send refused for Gmail's sign-in ends with
 * the way to allow sending, in Settings. What Gmail said of a refused send (`detail`) is a
 * second, quieter line under it: Gmail's words as plain text, set off by a hairline as
 * quoted, wrapping, all of them. It is laid over the question's words (DraftFoot), so the
 * foot keeps its place; only Gmail's longer words make it grow, downward.
 */
export function ActionsLine({ line, detail }: { line: string | null; detail?: string }) {
  return (
    <div role="status" className="min-w-0 text-meta text-ink-muted">
      {line !== null && (
        <p className="wrap-break-word">
          {line}
          {line === SEND_SIGN_IN_LINE && (
            <>
              {' '}
              <ConnectionsLink>Allow sending in Settings</ConnectionsLink>
            </>
          )}
        </p>
      )}
      {line !== null && detail !== undefined && (
        <p className="mt-1 border-s border-rule ps-2 wrap-break-word">Gmail said: {detail}</p>
      )}
    </div>
  )
}
