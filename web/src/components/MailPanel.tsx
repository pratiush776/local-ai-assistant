import { useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  clickView,
  listLine,
  MAIL_BACK_ID,
  MAIL_BUTTON_ID,
  MAIL_CLOSE_ID,
  mailRowId,
  rowsLocked,
  setMailHidden,
} from '../core/mail'
import type { MailRow, OpenEmail, Thread, View, ViewAction } from '../core/types'
import { threadQuery, useServices } from '../services'
import { handFocusTo } from '../theme/panel'
import { BackIcon, CloseIcon, StarIcon } from './Icons'

const LIST_FOOT = 'Say "open 2", say a name, or tap a row. Bold means unread.'
const OPEN_FOOT = 'Say "reply", "archive this" or "back".'

interface Props {
  view: View
  /** The rows wait: a question is about one of them, or a turn runs in the chat. */
  locked: boolean
  /** The last click failed: one line says so. */
  failed: boolean
  onOpen: (n: number) => void
  onBack: () => void
  onClose: () => void
}

/**
 * The chat's Mail panel: the list the backend keeps for the chat, or the email open on it.
 * In a wide window it sits beside the conversation; under the wide breakpoint it is a
 * full-screen sheet over it. Other people's text in it is plain text, never markup.
 */
export function MailPanel({ view, locked, failed, onOpen, onBack, onClose }: Props) {
  const close = (
    <button
      type="button"
      id={MAIL_CLOSE_ID}
      aria-label="Close Mail"
      onClick={onClose}
      className="ms-auto flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink hover:bg-tint"
    >
      <CloseIcon />
    </button>
  )
  return (
    <section
      aria-label="Mail"
      className="fixed inset-0 z-20 flex bg-bone p-3 text-ink wide:static wide:z-auto wide:min-w-[22rem] wide:flex-1 wide:basis-0 wide:bg-transparent wide:p-0"
    >
      <div className="flex min-h-0 min-w-0 flex-1 flex-col rounded-panel bg-paper px-3 pt-3 pb-4 transition-[opacity,translate] duration-(--motion-base) ease-out starting:translate-y-2 starting:opacity-0 wide:pt-4">
        {view.open ? (
          <OpenView view={view} open={view.open} onBack={onBack} close={close} />
        ) : (
          <ListView view={view} locked={locked} onOpen={onOpen} close={close} />
        )}
        {failed && (
          <p role="status" className="px-3 pt-3 text-meta text-ink-muted">
            Couldn't open that email.
          </p>
        )}
        <p className="px-3 pt-4 text-meta text-ink-muted">{view.open ? OPEN_FOOT : LIST_FOOT}</p>
      </div>
    </section>
  )
}

function ListView({
  view,
  locked,
  onOpen,
  close,
}: {
  view: View
  locked: boolean
  onOpen: (n: number) => void
  close: ReactNode
}) {
  return (
    <>
      <div className="flex items-center gap-x-3 ps-3">
        <h2 className="font-display text-panel-title">Mail</h2>
        {close}
      </div>
      <p className="px-3 pb-3 text-meta text-ink-muted">{listLine(view)}</p>
      {/* `relative`: the words for screen readers inside are placed out of the flow. */}
      <div className="relative min-h-0 flex-1 overflow-y-auto">
        {view.rows.length === 0 ? (
          <p className="px-3 py-3 text-message text-ink-muted">No emails match.</p>
        ) : (
          <ul className="divide-y divide-rule border-y border-rule">
            {view.rows.map((row) => (
              <li key={row.n}>
                <Row row={row} asking={view.asking === row.n} locked={locked} onOpen={onOpen} />
              </li>
            ))}
          </ul>
        )}
      </div>
    </>
  )
}

function Row({
  row,
  asking,
  locked,
  onOpen,
}: {
  row: MailRow
  asking: boolean
  locked: boolean
  onOpen: (n: number) => void
}) {
  const strong = row.unread ? 'font-semibold' : ''
  return (
    <button
      type="button"
      id={mailRowId(row.n)}
      aria-disabled={locked || undefined}
      // Excluded from the press motion of index.css while the rows wait.
      data-disabled={locked ? '' : undefined}
      onClick={locked ? undefined : () => onOpen(row.n)}
      // The focus ring is drawn inside: the list's scrolling box would cut one outside.
      className={`flex min-h-11 w-full items-baseline gap-3 px-3 py-3.5 text-left text-message focus-visible:-outline-offset-2 ${
        asking ? 'rounded-row bg-tint' : ''
      } ${locked ? 'cursor-default' : 'cursor-pointer hover:bg-tint'}`}
    >
      <span className="w-5 shrink-0 text-ink-muted tabular-nums">{row.n}</span>
      <span className="min-w-0 flex-1 wrap-break-word">
        <span className={`block ${strong}`}>{row.sender}</span>
        <span className={`block ${row.unread ? strong : 'text-ink-muted'}`}>{row.subject}</span>
        {row.unread && <span className="sr-only">Unread.</span>}
        {asking && (
          <span className="block text-meta text-ink-muted">Splash is asking about this one</span>
        )}
      </span>
      {row.starred && <StarIcon />}
      <span className="shrink-0 text-meta text-ink-muted">{row.when}</span>
    </button>
  )
}

function OpenView({
  view,
  open,
  onBack,
  close,
}: {
  view: View
  open: OpenEmail
  onBack: () => void
  close: ReactNode
}) {
  return (
    <>
      <div className="flex items-center gap-x-3">
        <button
          type="button"
          id={MAIL_BACK_ID}
          onClick={onBack}
          className="flex min-h-11 min-w-0 cursor-pointer items-center gap-1.5 rounded-full px-3 text-chip font-semibold hover:bg-tint"
        >
          <BackIcon />
          <span className="sr-only">Back to </span>
          <span className="truncate">{view.title}</span>
        </button>
        <span className="shrink-0 text-meta text-ink-muted">
          {open.n} of {view.rows.length}
        </span>
        {close}
      </div>
      <div className="relative min-h-0 flex-1 overflow-y-auto px-3">
        <h2 className="pt-3 font-display text-panel-title wrap-break-word">{open.subject}</h2>
        <div className="flex flex-col divide-y divide-rule">
          {open.messages.map((message, index) => (
            <div key={index} className="flex flex-col gap-2 py-4">
              <p className="text-meta text-ink-muted">
                {message.who} · {message.when}
              </p>
              {/* Someone else's words: plain text, so no markup, link or image comes alive. */}
              <p className="max-w-measure text-body whitespace-pre-wrap wrap-break-word">
                {message.text}
              </p>
            </div>
          ))}
        </div>
      </div>
    </>
  )
}

/**
 * The open chat's Mail panel with its clicks: a click's answer takes the view's place in
 * the chat as read; a click on an older view reads the chat again; a refusal because the
 * chat is busy changes nothing; any other failure says so in one line.
 */
export function ChatMail({
  threadId,
  view,
  running,
}: {
  threadId: string
  view: View
  running: boolean
}) {
  const { api } = useServices()
  const queryClient = useQueryClient()
  // The version a click failed on: the line goes once the panel shows anything newer.
  const [failedOn, setFailedOn] = useState<number | null>(null)
  const key = threadQuery(api, threadId).queryKey

  async function click(action: ViewAction, focus: string) {
    setFailedOn(null)
    const outcome = await clickView(api, threadId, view, action, running)
    if (outcome.kind === 'view') {
      queryClient.setQueryData<Thread>(key, (thread) =>
        thread ? { ...thread, view: outcome.view } : thread,
      )
      handFocusTo(focus)
    } else if (outcome.kind === 'reread') {
      void queryClient.invalidateQueries({ queryKey: key })
    } else if (outcome.kind === 'error') {
      setFailedOn(view.version)
    }
  }

  return (
    <MailPanel
      view={view}
      locked={rowsLocked(view, running)}
      failed={failedOn === view.version}
      onOpen={(n) => void click({ action: 'open', row: n }, MAIL_BACK_ID)}
      onBack={() =>
        void click({ action: 'back' }, view.open ? mailRowId(view.open.n) : MAIL_CLOSE_ID)
      }
      onClose={() => {
        setMailHidden(threadId, true)
        handFocusTo(MAIL_BUTTON_ID)
      }}
    />
  )
}
