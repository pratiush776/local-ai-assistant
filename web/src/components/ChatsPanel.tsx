import { useContext, useId, useSyncExternalStore, type ReactNode } from 'react'
import { Link, useMatch } from 'react-router'
import { chatTitle, type ChatGroup } from '../core/time'
import type { ThreadSummary } from '../core/types'
import { PrivateDoor, useAnswering, usePendingMessage } from '../services'
import { chooseExpanded, groupExpanded, subscribeGroups } from '../theme/chatGroups'
import { choosePanel, CLOSE_CHATS_ID, handFocusTo, OPEN_CHATS_ID, ROW_HOVER } from '../theme/panel'
import { AppsButton } from './AppsMenu'
import { ChatMenu } from './ChatMenu'
import { LockIcon, PanelIcon, PlusIcon, RowChevronIcon, TodayIcon } from './Icons'
import { SettingsButton } from './Settings'
import { useChatGroups } from './useChatGroups'
import { Wordmark } from './Wordmark'

interface Props {
  /**
   * `panel`: docked at the side of a wide window, with a button that closes it. `sheet`:
   * the full-screen version of a narrow window, with larger rows.
   */
  variant: 'panel' | 'sheet'
  /** Shown at the right of the head (the sheet's close button). */
  extra?: ReactNode
  /** Called after a chat, Today or an app is chosen. */
  onChoose?: () => void
}

export function ChatsPanel({ variant, extra, onChoose }: Props) {
  const openId = useMatch('/c/:threadId')?.params.threadId
  const groups = useChatGroups()
  const privacy = useContext(PrivateDoor)
  const today = useMatch('/today')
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

      <div className="-mx-1 mt-3 min-h-0 flex-1 scroll-pt-[calc(var(--spacing-12)+0.75rem)] overflow-y-auto px-1 pb-1">
        {groups.map((group) => (
          <PeriodSection key={group.period} group={group} openId={openId}
            size={rowSize} sheet={sheet} onChoose={onChoose} />
        ))}
      </div>

      <div className="mt-3 flex flex-col">
        {today && privacy && (
          <button
            type="button"
            aria-label="Start private chat"
            className={`flex cursor-pointer items-center gap-2 rounded-row px-3 text-start font-medium hover:text-ink-muted ${ROW_HOVER} pointer-fine:active:bg-tint [&>svg]:size-4 ${rowSize}`}
            onClick={() => {
              onChoose?.()
              privacy.start()
            }}
          >
            <LockIcon />Private chat
          </button>
        )}
        <AppsButton size={rowSize} onChoose={onChoose} />
        <SettingsButton size={rowSize} />
      </div>
    </nav>
  )
}

/** Today stays pinned over its chats. Older headings only disclose their own chats. */
function PeriodSection({ group, openId, size, sheet, onChoose }: {
  group: ChatGroup
  openId?: string
  size: string
  sheet: boolean
  onChoose?: () => void
}) {
  const { period, label, threads } = group
  const today = period === 'today'
  const listId = useId()
  const read = () => today || groupExpanded(period)
  const expanded = useSyncExternalStore(subscribeGroups, read, read)
  const containsOpen = !expanded && threads.some((thread) => thread.thread_id === openId)
  return (
    <section className="contents">
      <h2 className={today ? 'sticky top-0 z-10 bg-paper py-1' : 'py-1'}>
        {today ? (
          <Link
            to="/today"
            onClick={onChoose}
            title="Start a conversation"
            className={`flex cursor-pointer items-center gap-2 rounded-row px-3 font-semibold ${ROW_HOVER} pointer-fine:active:bg-tint ${size}`}
          >
            <TodayIcon />
            {label}
            <span className="ms-auto"><PlusIcon /></span>
          </Link>
        ) : (
          <button
            type="button"
            aria-label={`${expanded ? 'Collapse' : 'Expand'} ${label}`}
            aria-expanded={expanded}
            aria-controls={listId}
            onClick={() => chooseExpanded(period, !expanded)}
            className={`group flex w-full cursor-pointer items-center justify-between rounded-row px-3 font-semibold hover:text-ink pointer-fine:active:bg-tint ${containsOpen ? 'bg-tint' : `text-ink-muted ${ROW_HOVER}`} ${size}`}
          >
            {label}
            <span className="transition-transform duration-(--motion-fast) ease-out group-aria-expanded:rotate-90">
              <RowChevronIcon />
            </span>
          </button>
        )}
      </h2>
      <div id={listId} hidden={!expanded} className="ms-4 space-y-0.5">
        {expanded && threads.map((thread) => (
          <ChatRow
            key={thread.thread_id}
            thread={thread}
            selected={thread.thread_id === openId}
            size={size}
            sheet={sheet}
            onChoose={onChoose}
          />
        ))}
      </div>
    </section>
  )
}

interface RowProps {
  thread: ThreadSummary
  selected: boolean
  /** The row's height and type, shared with its period heading. */
  size: string
  /** The row is in the chats sheet. */
  sheet: boolean
  onChoose?: () => void
}

/**
 * A chat: its title, then at the right end its menu button. While the chat is being saved
 * to memory or deleted the row ebbs (where motion is reduced it is muted instead) and does
 * not open. Under a pointer that can hover, the row is faintly tinted while hovered, as
 * Today and Apps are (`ROW_HOVER`), and tinted while its link is held; the selected row sits
 * on the tint already and stays as it is.
 */
function ChatRow({ thread, selected, size, sheet, onChoose }: RowProps) {
  const pending = usePendingMessage(thread.thread_id)
  const answering = useAnswering(thread.thread_id) || thread.running
  const saving = thread.memory === 'saving' || thread.deleting
  const title = <>
    <span className="min-w-0 flex-1 truncate">{chatTitle(thread.title, pending)}</span>
    {thread.pinned && (
      <svg role="img" aria-label="Pinned" viewBox="0 0 16 16" className="ms-1 size-3.5 shrink-0 rotate-45 text-ink-muted" fill="none" stroke="currentColor" strokeWidth="1.45" strokeLinecap="round" strokeLinejoin="round">
        <path d="M4.5 2h7l-1 5 2.5 3H3l2.5-3zM8 10v4.5" />
      </svg>
    )}
  </>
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
