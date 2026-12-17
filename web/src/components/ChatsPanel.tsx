import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, NavLink, useMatch, useNavigate } from 'react-router'
import { chatTitle, groupThreads } from '../core/time'
import type { AppId, ThreadSummary } from '../core/types'
import { threadsQuery, useAnswering, usePendingMessage, useServices } from '../services'
import { choosePanel, CLOSE_CHATS_ID, handFocusTo, OPEN_CHATS_ID, ROW_HOVER } from '../theme/panel'
import { AppsMenu } from './AppsMenu'
import { ChatMenu } from './ChatMenu'
import { LockIcon, PanelIcon, PlusIcon, TodayIcon } from './Icons'
import { SettingsButton } from './Settings'
import { Wordmark } from './Wordmark'

interface Props {
  /**
   * `panel`: docked at the side of a wide window, with a button that closes it. `sheet`:
   * the full-screen version of a narrow window, with larger rows.
   */
  variant: 'panel' | 'sheet'
  /** Shown at the right of the head (the sheet's close button). */
  extra?: ReactNode
  /** Called after a chat, a new chat or an app is chosen. */
  onChoose?: () => void
  /** An app from the Apps menu. */
  onOpenApp: (app: AppId) => void
}

export function ChatsPanel({ variant, extra, onChoose, onOpenApp }: Props) {
  const { api } = useServices()
  const navigate = useNavigate()
  const openId = useMatch('/c/:threadId')?.params.threadId
  const { data: threads = [], dataUpdatedAt } = useQuery(threadsQuery(api))
  // Grouped against the time the list was read (it is read again as turns start and end,
  // and when the window regains focus).
  const groups = groupThreads(threads, new Date(dataUpdatedAt))
  const sheet = variant === 'sheet'
  const rowSize = sheet ? 'min-h-12 text-message' : 'min-h-11 text-row'

  return (
    <nav
      aria-label="Conversations"
      className="flex min-h-0 min-w-0 flex-1 flex-col rounded-panel bg-paper p-4"
    >
      <div className="flex items-center justify-between gap-3 pl-3">
        <Wordmark />
        {!sheet && (
          <button
            type="button"
            id={CLOSE_CHATS_ID}
            aria-label="Close chats"
            onClick={() => {
              choosePanel('closed')
              handFocusTo(OPEN_CHATS_ID)
            }}
            className="flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink"
          >
            <PanelIcon />
          </button>
        )}
        {extra}
      </div>

      {/* Drawn as a chat's row is: the same height, padding, corner and type. */}
      <div className="mt-4 flex flex-col gap-0.5">
        <button
          type="button"
          onClick={() => {
            navigate('/')
            onChoose?.()
          }}
          className={`flex cursor-pointer items-center gap-2 rounded-row ps-3 pe-3 text-start font-medium hover:text-ink-muted ${ROW_HOVER} pointer-fine:active:bg-tint ${rowSize}`}
        >
          <PlusIcon />
          New chat
        </button>
        <NavLink
          to="/today"
          state={{ threadId: openId }}
          onClick={onChoose}
          className={`flex items-center gap-2 rounded-row px-3 font-medium hover:text-ink-muted ${ROW_HOVER} aria-[current=page]:bg-tint aria-[current=page]:font-semibold ${rowSize}`}
        >
          <TodayIcon />
          Today
        </NavLink>
        <AppsMenu
          size={rowSize}
          sheet={sheet}
          onOpenApp={(app) => {
            onOpenApp(app)
            onChoose?.()
          }}
        />
      </div>

      <div className="-mx-1 mt-5 flex min-h-0 flex-1 flex-col gap-6 overflow-y-auto px-1">
        {groups.map((group) => (
          <section key={group.label} className="flex flex-col gap-0.5">
            <h2
              className={`px-3 pb-1.5 text-ink-muted ${sheet ? 'text-meta font-semibold' : 'text-label'}`}
            >
              {group.label}
            </h2>
            {group.threads.map((thread) => (
              <ChatRow
                key={thread.thread_id}
                thread={thread}
                selected={thread.thread_id === openId}
                size={rowSize}
                sheet={sheet}
                onChoose={onChoose}
              />
            ))}
          </section>
        ))}
      </div>

      <div className="mt-6 flex items-center justify-between gap-2 pl-3">
        <div className="flex items-center gap-2 text-meta text-ink-muted">
          <LockIcon />
          Chats on this Mac
        </div>
        <SettingsButton />
      </div>
    </nav>
  )
}

interface RowProps {
  thread: ThreadSummary
  selected: boolean
  /** The row's height and type, shared with the new-chat row. */
  size: string
  /** The row is in the chats sheet. */
  sheet: boolean
  onChoose?: () => void
}

/**
 * A chat: its title, then at the right end its menu button. While the chat is being saved
 * to memory or deleted the row ebbs (where motion is reduced it is muted instead) and does
 * not open. Under a pointer that can hover, the row is faintly tinted while hovered, as New
 * chat and Apps are (`ROW_HOVER`), and tinted while its link is held; the selected row sits
 * on the tint already and stays as it is.
 */
function ChatRow({ thread, selected, size, sheet, onChoose }: RowProps) {
  const pending = usePendingMessage(thread.thread_id)
  const answering = useAnswering(thread.thread_id) || thread.running
  const saving = thread.memory === 'saving' || thread.deleting
  const title = <span className="min-w-0 flex-1 truncate">{chatTitle(thread.title, pending)}</span>
  const titleBox = 'flex min-w-0 flex-1 items-center self-stretch rounded-row ps-3 pe-1'
  return (
    <div
      className={`chat-row flex items-center rounded-row ${size} ${
        selected ? 'bg-tint font-semibold' : 'font-medium'
      } ${
        saving
          ? 'animate-ebb motion-reduce:animate-none motion-reduce:text-ink-muted'
          : selected
            ? ''
            : `${ROW_HOVER} pointer-fine:has-[>a:active]:bg-tint`
      }`}
    >
      {saving ? (
        <span aria-disabled="true" className={`${titleBox} cursor-default`}>
          {title}
        </span>
      ) : (
        <Link
          to={`/c/${encodeURIComponent(thread.thread_id)}`}
          aria-current={selected ? 'page' : undefined}
          onClick={onChoose}
          className={`${titleBox} hover:text-ink-muted`}
        >
          {title}
        </Link>
      )}
      <ChatMenu thread={thread} isOpen={selected} answering={answering} sheet={sheet} />
    </div>
  )
}
