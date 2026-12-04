import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useMatch, useNavigate } from 'react-router'
import { chatTitle, groupThreads } from '../core/time'
import type { ThreadSummary } from '../core/types'
import { threadsQuery, usePendingMessage, useServices } from '../services'
import { choosePanel, CLOSE_CHATS_ID, handFocusTo, OPEN_CHATS_ID } from '../theme/panel'
import { LockIcon, PanelIcon, PlusIcon } from './Icons'
import { ThemeSwitch } from './ThemeSwitch'
import { Wordmark } from './Wordmark'

interface Props {
  /**
   * `panel`: docked at the side of a wide window, with a button that closes it. `sheet`:
   * the full-screen version of a narrow window, with larger rows.
   */
  variant: 'panel' | 'sheet'
  /** Shown after the new-chat button (the sheet's close button). */
  extra?: ReactNode
  /** Called after a chat or a new chat is chosen. */
  onChoose?: () => void
}

export function ChatsPanel({ variant, extra, onChoose }: Props) {
  const { api } = useServices()
  const navigate = useNavigate()
  const openId = useMatch('/c/:threadId')?.params.threadId
  const { data: threads = [], dataUpdatedAt } = useQuery(threadsQuery(api))
  // Grouped against the time the list was read (it is read again as turns start and end,
  // and when the window regains focus).
  const groups = groupThreads(threads, new Date(dataUpdatedAt))
  const sheet = variant === 'sheet'

  return (
    <nav
      aria-label="Conversations"
      className="flex min-h-0 min-w-0 flex-1 flex-col gap-6 rounded-panel bg-paper p-4"
    >
      <div className="flex items-center justify-between gap-3 pl-3">
        <Wordmark />
        <div className="flex items-center gap-2">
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
          <button
            type="button"
            aria-label="New chat"
            onClick={() => {
              navigate('/')
              onChoose?.()
            }}
            className="flex size-11 cursor-pointer items-center justify-center rounded-full bg-tint text-ink"
          >
            <PlusIcon />
          </button>
          {extra}
        </div>
      </div>

      <div className="-mx-1 flex min-h-0 flex-1 flex-col gap-6 overflow-y-auto px-1">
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
                sheet={sheet}
                onChoose={onChoose}
              />
            ))}
          </section>
        ))}
      </div>

      <div className="flex items-center justify-between gap-2 pl-3">
        <div className="flex items-center gap-2 text-meta text-ink-muted">
          <LockIcon />
          Private, on this Mac
        </div>
        <ThemeSwitch />
      </div>
    </nav>
  )
}

interface RowProps {
  thread: ThreadSummary
  selected: boolean
  sheet: boolean
  onChoose?: () => void
}

function ChatRow({ thread, selected, sheet, onChoose }: RowProps) {
  const pending = usePendingMessage(thread.thread_id)
  return (
    <Link
      to={`/c/${encodeURIComponent(thread.thread_id)}`}
      aria-current={selected ? 'page' : undefined}
      onClick={onChoose}
      className={`flex items-center rounded-row px-3 hover:text-ink-muted ${
        sheet ? 'min-h-12 text-message' : 'min-h-11 text-row'
      } ${selected ? 'bg-tint font-semibold' : 'font-medium'}`}
    >
      <span className="truncate">{chatTitle(thread.title, pending)}</span>
    </Link>
  )
}
