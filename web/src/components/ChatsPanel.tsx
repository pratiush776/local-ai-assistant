import { useId, useSyncExternalStore, type ReactNode } from 'react'
import { Link, NavLink, useMatch } from 'react-router'
import { chatTitle, type ChatGroup } from '../core/time'
import type { AppId, ThreadSummary } from '../core/types'
import { useAnswering, usePendingMessage } from '../services'
import { chooseExpanded, groupExpanded, subscribeGroups } from '../theme/chatGroups'
import { choosePanel, CLOSE_CHATS_ID, handFocusTo, OPEN_CHATS_ID, ROW_HOVER } from '../theme/panel'
import { AppsMenu } from './AppsMenu'
import { ChatMenu } from './ChatMenu'
import { AppIcon, LockIcon, PanelIcon, RowChevronIcon, TodayIcon } from './Icons'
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
  /** Called after a chat, a period or an app is chosen. */
  onChoose?: () => void
  /** An app from the Apps menu. */
  onOpenApp: (app: AppId) => void
}

export function ChatsPanel({ variant, extra, onChoose, onOpenApp }: Props) {
  const openId = useMatch('/c/:threadId')?.params.threadId
  const { groups } = useChatGroups()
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
        <AppsMenu
          size={rowSize}
          sheet={sheet}
          onOpenApp={(app) => {
            onOpenApp(app)
            onChoose?.()
          }}
        />
      </div>

      <div className="mt-1 flex items-center justify-between gap-2 pl-3">
        <div className="flex items-center gap-2 text-meta text-ink-muted">
          <LockIcon />
          Chats on this Mac
        </div>
        <SettingsButton />
      </div>
    </nav>
  )
}

/** Keep Today in reach as the list scrolls. The name always opens the overview and the
 * chevron alone changes which chats are shown, including in the narrow sheet. */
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
  const read = () => groupExpanded(period)
  const expanded = useSyncExternalStore(subscribeGroups, read, read)
  const containsOpen = !expanded && threads.some((thread) => thread.thread_id === openId)
  return (
    <section className="contents">
      <div className={today ? 'sticky top-0 z-10 bg-paper py-1' : 'py-1'}>
        <div className={`flex rounded-row has-[[aria-current=page]]:bg-tint ${containsOpen ? 'bg-tint' : ''}`}>
          <h2 className="min-w-0 flex-1">
            <NavLink
              to={today ? '/today' : `/history/${period}`}
              onClick={onChoose}
              className={`flex items-center gap-2 rounded-row px-3 font-semibold hover:text-ink-muted ${ROW_HOVER} pointer-fine:active:bg-tint ${size}`}
            >
              {today ? <TodayIcon /> : <AppIcon app="calendar" />}
              {label}
            </NavLink>
          </h2>
          {threads.length > 0 && (
            <button
              type="button"
              aria-label={`${expanded ? 'Collapse' : 'Expand'} ${label}`}
              aria-expanded={expanded}
              aria-controls={listId}
              onClick={() => chooseExpanded(period, !expanded)}
              className={`group flex w-11 shrink-0 cursor-pointer items-center justify-center rounded-row text-ink-muted hover:text-ink ${ROW_HOVER}`}
            >
              <span className="transition-transform duration-(--motion-fast) ease-out group-aria-expanded:rotate-90">
                <RowChevronIcon />
              </span>
            </button>
          )}
        </div>
      </div>
      <div id={listId} hidden={!expanded} className="ms-5 space-y-0.5 border-s border-rule ps-2">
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
