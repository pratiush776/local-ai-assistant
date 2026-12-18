import { useRef, useState } from 'react'
import { Menu } from '@base-ui/react/menu'
import { useQueryClient } from '@tanstack/react-query'
import type { SaveResult, ThreadSummary } from '../core/types'
import { threadsQuery, useServices } from '../services'
import { POPUP_MOTION } from '../theme/motion'
import { rem } from '../theme/rem'
import { DeleteChat } from './DeleteChat'
import { DotsIcon, TickIcon } from './Icons'
import { storageProblem, useStorageChange } from './useStorageChange'

const STILL_ANSWERING = 'This chat is still answering'
const BEING_SAVED = 'Saving this chat to memory'

/** A row of a small menu (a chat's menu, the Apps menu). */
export const MENU_ITEM =
  'flex min-h-10 cursor-pointer items-center gap-2 px-4 text-row font-medium pointer-coarse:min-h-11 focus-visible:-outline-offset-2 data-disabled:cursor-default data-highlighted:bg-tint'

interface Props {
  thread: ThreadSummary
  /** The chat is the one on the screen: deleting it goes to the new-chat screen. */
  isOpen: boolean
  /** A turn runs in the chat. */
  answering: boolean
  /** The row is in the chats sheet, where there is no room beside the panel. */
  sheet: boolean
}

/**
 * A chat row's menu button and its menu: the chat's memory (saving it now), pin, then Delete,
 * which opens the delete dialog. The menu opens beside the chats panel, level with the row,
 * so it never covers the list; in the sheet, under the button. The button is off while the
 * chat is being saved to memory or deleted.
 */
export function ChatMenu({ thread, isOpen, answering, sheet }: Props) {
  const { api, saves } = useServices()
  const queryClient = useQueryClient()
  const [confirming, setConfirming] = useState(false)
  const [open, setOpen] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  const id = thread.thread_id
  const listKey = threadsQuery(api).queryKey
  const saving = thread.memory === 'saving' || thread.deleting

  const deleteOff = answering ? STILL_ANSWERING : saving ? BEING_SAVED : null

  async function save() {
    let result: SaveResult | null
    try {
      result = await api.saveThread(id)
    } catch {
      result = null // the backend is not there, or answered outside the contract
    }
    if (result === 'saving') {
      // As the delete's 202: the row shows it at once, and a read of the list already on
      // its way (it would show the chat as not saved, a failure) is called off first.
      await queryClient.cancelQueries({ queryKey: listKey })
      queryClient.setQueryData<ThreadSummary[]>(listKey, (list) =>
        list?.map((t) => (t.thread_id === id ? { ...t, memory: 'saving' } : t)),
      )
    }
    // A save refused or not reached leaves the chat not saved: the watch finds it so in the
    // next list, and the line says so.
    if (result !== 'nothing' && result !== 'missing') saves.watch(id, 'keep')
    void queryClient.invalidateQueries({ queryKey: listKey })
  }

  return (
    <>
      <Menu.Root open={open} onOpenChange={setOpen}>
        <Menu.Trigger
          ref={button}
          aria-label="Chat options"
          disabled={saving}
          title={saving ? BEING_SAVED : undefined}
          className="chat-options flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink-muted disabled:cursor-default"
        >
          <DotsIcon />
        </Menu.Trigger>
        <Menu.Portal>
          {/* Beside the panel: past the panel's 1rem padding, and half a rem clear of its
              edge. In the sheet: just under the button. */}
          <Menu.Positioner
            side={sheet ? 'bottom' : 'right'}
            align={sheet ? 'end' : 'start'}
            sideOffset={() => rem(0.25)}
            collisionPadding={rem(0.75)}
          >
            <Menu.Popup
              className={`flex w-44 flex-col overflow-hidden rounded-row border border-rule bg-paper py-1 text-ink ${POPUP_MOTION}`}
            >
              {!thread.meeting && (thread.memory === 'pending' ? (
                <Menu.Item
                  disabled={answering}
                  title={answering ? STILL_ANSWERING : undefined}
                  onClick={() => void save()}
                  className={`${MENU_ITEM} data-disabled:text-ink-muted`}
                >
                  {thread.memory_paused ? (
                    <span className="flex flex-col py-2">
                      Retry memory save
                      <span className="text-meta font-normal text-ink-muted">Auto-retry paused</span>
                    </span>
                  ) : (
                    'Save to memory'
                  )}
                </Menu.Item>
              ) : (
                <Menu.Item disabled className={`${MENU_ITEM} text-ink-muted`}>
                  {thread.memory === 'saved' && <TickIcon />}
                  {thread.memory === 'saving'
                    ? 'Saving…'
                    : thread.memory === 'saved'
                      ? 'Saved to memory'
                      : 'Nothing to save'}
                </Menu.Item>
              ))}
              <PinChat thread={thread} close={() => setOpen(false)} />
              <Menu.Item
                disabled={deleteOff !== null}
                title={deleteOff ?? undefined}
                onClick={() => setConfirming(true)}
                className={`${MENU_ITEM} text-danger data-disabled:opacity-60`}
              >
                Delete
              </Menu.Item>
            </Menu.Popup>
          </Menu.Positioner>
        </Menu.Portal>
      </Menu.Root>
      <DeleteChat
        thread={thread}
        isOpen={isOpen}
        open={confirming}
        onOpenChange={setConfirming}
        returnFocus={button}
      />
    </>
  )
}

function PinChat({ thread, close }: { thread: ThreadSummary; close: () => void }) {
  const change = useStorageChange()
  const [warn, setWarn] = useState(false)
  return <>
    <Menu.Item
      closeOnClick={false}
      className={MENU_ITEM}
      disabled={change.isPending}
      onClick={() => {
        if (thread.pinned && !warn) { setWarn(true); return }
        change.mutate({ type: 'pin', thread: thread.thread_id, pinned: !thread.pinned }, { onSuccess: close })
      }}
    >
      {thread.pinned ? warn ? 'Confirm unpin' : 'Unpin chat' : 'Pin chat'}
    </Menu.Item>
    {warn && <p role="status" className="px-4 pb-1 text-meta text-ink-muted">
      After 30 idle days, processed chats can expire immediately when unpinned.
    </p>}
    {change.error && <p role="alert" className="px-4 pb-1 text-meta text-danger">
      {storageProblem(change.error)}
    </p>}
  </>
}
