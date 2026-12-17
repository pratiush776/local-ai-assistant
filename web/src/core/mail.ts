import { createContext } from 'react'
import { REFUSED_LINE } from './apps'
import type { ChangeOutcome } from './hand'
import type { OpenDraft } from './types'

/**
 * The sender as a row shows it: the name of `Name <address>`, or the address when the
 * sender has no name.
 */
export function senderName(sender: string): string {
  const parts = /^(.*)<([^<>]*)>\s*$/.exec(sender)
  if (!parts) return sender.trim()
  const name = parts[1].trim().replace(/^"(.*)"$/, '$1').trim()
  return name || parts[2].trim() || sender.trim()
}

/** The first line of a message with words on it, as a folded message shows it. */
export function firstLine(text: string): string {
  return (
    text
      .split('\n')
      .map((line) => line.trim())
      .find((line) => line !== '') ?? ''
  )
}

/**
 * A message's place in its conversation, counted from its oldest message (0), of the
 * `count` messages listed newest first: a newer message arriving on top leaves it the same.
 */
export const placeOf = (count: number, index: number) => count - 1 - index

/**
 * The places of the messages that fold, decided once as a conversation opens: the older
 * read ones. The newest and every unread one are open, and so is any message that arrives
 * later.
 */
export function foldingAtOpen(messages: readonly { unread: boolean }[]): ReadonlySet<number> {
  const places = new Set<number>()
  messages.forEach((message, index) => {
    if (index > 0 && !message.unread) places.add(placeOf(messages.length, index))
  })
  return places
}

/**
 * How the message at `place` is drawn: `open` (it never folds), or one that folds, `folded`
 * now or opened. `folding` is decided as the conversation opened (foldingAtOpen); `folded`
 * is what is folded now.
 */
export function foldOf(
  folding: ReadonlySet<number>,
  folded: ReadonlySet<number>,
  place: number,
): 'open' | 'folded' | 'opened' {
  if (!folding.has(place)) return 'open'
  return folded.has(place) ? 'folded' : 'opened'
}

/** `folded` with the message at `place` opened if it was folded, folded if it was opened. */
export function toggleFold(folded: ReadonlySet<number>, place: number): ReadonlySet<number> {
  const next = new Set(folded)
  if (!next.delete(place)) next.add(place)
  return next
}

/** The ids the focus is handed to when Mail changes what it shows; a row by its position. */
export const MAIL_BACK_ID = 'mail-back'
export const MAIL_HEADING_ID = 'mail-heading'
export const mailRowId = (pos: number) => `mail-row-${pos}`

/*
 * Mail's Drafts tab (web/API.md): the person's own drafts, each opened, read, edited by
 * hand (its recipient, subject and text), deleted, or sent by the person's own press
 * (Splash never sends). Drawn by components/MailDrafts.tsx;
 * the foot's steps are core/hand.ts's.
 */

/** The tab of drafts, and its line when it holds none. */
export const DRAFTS_TAB = 'drafts'
export const NO_DRAFTS = 'No drafts.'

export type DraftAction = 'edit' | 'delete' | 'send' | 'check_send' | 'acknowledge_send'

/** The three fields of the draft editor. */
export interface DraftFields {
  to: string
  subject: string
  body: string
}

/** The fields of a draft, in the form's order, with their labels. */
export const DRAFT_FIELDS: readonly { name: keyof DraftFields; label: string }[] = [
  { name: 'to', label: 'To' },
  { name: 'subject', label: 'Subject' },
  { name: 'body', label: 'Body' },
]

/** The fields of the draft `open` as they are stored. */
export const draftFields = (open: DraftFields): DraftFields => ({ to: open.to, subject: open.subject, body: open.body })

/** Whether the form holds changes not saved: any field differs from the draft's own. */
export const fieldsChanged = (form: DraftFields, stored: DraftFields): boolean =>
  DRAFT_FIELDS.some(({ name }) => form[name] !== stored[name])

/** The confirm that takes the foot's place before a draft is deleted. */
export const DELETE_DRAFT_QUESTION = 'Delete this draft?'

/**
 * The question that takes the foot's place before a draft is sent, naming whom it goes
 * to: a reply (`reply`, sent inside its conversation) or a new email.
 */
export const sendQuestion = (to: string, reply: boolean) => `Send this ${reply ? 'reply' : 'email'} to ${to}?`

/** The confirm's first line, what will happen in the person's terms; the subject follows it, muted. */
export const sendTo = (to: string) => `Send to ${to}`

/** What starts the line of Gmail's own confirmation question, under the confirm's first line. */
export const GMAIL_ASKS = 'Gmail asks:'

/**
 * How long Gmail's own question waits on the person's answer before it is declined (the
 * backend's own wait is the same, `hub.ANSWER_SECONDS`).
 */
export const ANSWER_MS = 120_000

/** The line said when Gmail's own question was not answered in time, or the person left it. */
export const UNANSWERED_LINE = "Not sent: the confirmation wasn't answered."

/** The mark of a draft in its conversation, and of the row of a conversation a draft answers. */
export const DRAFT_MARK = 'Draft'

/** The line under the Subject field of a reply's form when the subject typed starts a new email. */
export const NEW_SUBJECT_LINE = 'A new subject sends this as a new email.'

/**
 * A subject as the backend compares it with its conversation's: without its "Re:", "Fwd:"
 * and "Fw:" starts, its spaces squeezed, in one case.
 */
export const plainSubject = (subject: string) =>
  subject
    .replace(/^\s*((re|fwd?)\s*:\s*)+/i, '')
    .split(/\s+/)
    .filter(Boolean)
    .join(' ')
    .toLowerCase()

/**
 * Whether saving the subject `typed` in the reply `open` makes it a new email (as in Gmail):
 * a subject changed from the stored one that is not its conversation's. Not known when the
 * copy of the mailbox does not hold that conversation's subject: the backend keeps the link.
 */
export function startsNewEmail(open: { subject: string; reply: { subject: string | null } | null }, typed: string) {
  const replied = open.reply?.subject ?? null
  if (replied === null || typed.trim() === open.subject) return false
  return plainSubject(typed) !== plainSubject(replied)
}

/** What the confirm's "Send" says while the draft is being sent. */
export const SENDING = 'Sending…'

/** The question asked once when the person leaves a draft whose form holds changes not saved. */
export const DISCARD_QUESTION = 'Discard your changes?'

/** The ids the focus is handed to in an open draft: its heading, the foot's Edit, a field of the form. */
const DRAFT_HEADING_ID = 'draft-heading'
export const DRAFT_EDIT_ID = 'draft-edit'
const DRAFT_SEND_ID = 'draft-send'
const draftFieldId = (name: keyof DraftFields) => `draft-${name}`

/**
 * The ids of a draft's parts: a draft open alone has the plain ones; a draft in its
 * conversation, of which there may be several, has them followed by its own id (`within`).
 */
export function draftIds(within: string | null) {
  const of = (id: string) => (within === null ? id : `${id}-${within}`)
  return {
    block: of('draft-block'),
    heading: of(DRAFT_HEADING_ID),
    edit: of(DRAFT_EDIT_ID),
    send: of(DRAFT_SEND_ID),
    form: of('draft-form'),
    line: of('draft-line'),
    subjectLine: of('draft-subject-line'),
    sendQuestion: of('send-question'),
    deleteQuestion: of('delete-question'),
    discardQuestion: of('discard-question'),
    field: (name: keyof DraftFields) => of(draftFieldId(name)),
  }
}

/**
 * Why an edit or a delete of a draft was not made, as the line under the form or the
 * confirm, by the refusal's word (web/API.md; `null` when the backend was not reached),
 * with the field it is about: a recipient that is not an address, an empty subject or
 * text, the draft's own fields again (the form closes, saying nothing), the draft changed
 * meanwhile (keep unsaved edits) or gone, the three refusals of any
 * hand change, and anything else.
 */
export function refusedDraft(action: 'edit' | 'delete', word: string | null): ChangeOutcome {
  const line = (said: string, field?: keyof DraftFields): ChangeOutcome => ({ done: false, line: said, close: false, field })
  switch (word) {
    case 'to':
      return line("That isn't an email address.", 'to')
    case 'subject':
      return line('A draft needs a subject.', 'subject')
    case 'body':
      return line('A draft needs some text.', 'body')
    case 'unchanged':
      return { done: false, line: null, close: true }
    case 'changed':
      if (action === 'edit') return line('This draft changed elsewhere. Copy your edits, then cancel and review the latest draft.')
      return { done: false, line: 'This draft just changed. Look at it again.', close: true }
    case 'not_found':
      return { done: false, line: 'This draft is no longer there.', close: true }
    case 'waiting':
    case 'busy':
    case 'away':
      return line(REFUSED_LINE[word])
    default:
      return line(action === 'edit' ? "Couldn't save that just now." : "Couldn't delete that just now.")
  }
}

/**
 * Asked before the island leaves what it shows by the person's hand in it (back, another
 * app from the menu under its name, closed; ChatApp's `show`): true when it
 * holds the leaving back to ask the person first, who leaves with `go`; false to let it
 * go now. An open draft whose form holds changes not saved holds it back.
 */
export type Leaving = (go: () => void) => boolean

/**
 * The person's answer to Gmail's own question about the send of the draft `draft`: the
 * question's id, Send (`accept`) or Cancel, and whether it goes out as the page goes away
 * (`keepalive`); how the send was taken.
 */
export type DraftAnswer = (
  draft: OpenDraft,
  answer: { id: string; accept: boolean; choice?: number; keepalive?: boolean },
) => Promise<ChangeOutcome>

/**
 * Where a draft's foot finds `DraftAnswer` (ChatApp gives it, past the apps between). With
 * none given, an answer is not taken, as when the backend is not reached.
 */
export const DraftAnswers = createContext<DraftAnswer>(async () => refusedSend(null))

/** The line said when Gmail's sign-in doesn't permit sending; it ends with the way to allow it. */
export const SEND_SIGN_IN_LINE = "Gmail's sign-in doesn't allow sending, so nothing was sent."

/** The line said when a send's outcome is not known: it may have gone. */
export const UNCONFIRMED_LINE = "Couldn't confirm it was sent. Check Gmail before sending again."

/**
 * Why a draft was not sent, as the line under the draft's actions, by the refusal's word
 * (web/API.md; `null` when the backend was not reached). Every refusal closes the
 * question, so a send is asked again from the start. A draft changed meanwhile or gone is
 * read again. An outcome not known, and anything else, says to look in Gmail first: the
 * email may have gone. What Gmail said of it (`detail`, the refusal's own), when it said
 * anything, goes with the line, to be shown under it. Gmail's own question answered
 * "Cancel" closes it saying nothing.
 */
export function refusedSend(word: string | null, detail: string | null = null): ChangeOutcome {
  const line = (said: string): ChangeOutcome =>
    detail === null ? { done: false, line: said, close: true } : { done: false, line: said, close: true, detail }
  switch (word) {
    case 'declined':
      return { done: false, line: null, close: true }
    case 'unanswered':
      return line(UNANSWERED_LINE)
    case 'unanswerable':
      return line("Gmail asked for something Splash can't answer here. Nothing was sent.")
    case 'changed':
      return line('This draft just changed. Look at it again.')
    case 'not_found':
      return line('This draft is no longer there.')
    case 'to':
      return line('This draft has no email address. Edit it first.')
    case 'body':
      return line('This draft has no text. Edit it first.')
    case 'sending':
      return line('This email is already being sent.')
    case 'mailbox_changed':
      return line('Your Gmail sign-in changed. Nothing was sent. Check the account before trying again.')
    case 'not_connected':
      return line("Gmail isn't connected, so nothing was sent.")
    case 'sign_in':
      return line(SEND_SIGN_IN_LINE)
    case 'reply':
      return line('The email this answers is no longer in Gmail, so nothing was sent.')
    case 'unreachable':
      return line("Couldn't reach Gmail. Nothing was sent.")
    case 'limited':
      return line('Gmail is limiting requests right now, so nothing was sent. Try again in a few minutes.')
    case 'not_sent':
      return line("Gmail didn't send it. The draft is kept.")
    case 'waiting':
    case 'busy':
    case 'away':
      return line(REFUSED_LINE[word])
    default:
      return line(UNCONFIRMED_LINE)
  }
}
