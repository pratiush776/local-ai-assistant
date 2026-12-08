import { useState, type RefObject } from 'react'
import { AlertDialog } from '@base-ui/react/alert-dialog'
import { useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import type { DeleteResult, ThreadSummary } from '../core/types'
import { threadQuery, threadsQuery, useServices } from '../services'

const button =
  'min-h-11 cursor-pointer rounded-full px-5 text-row font-semibold disabled:cursor-default disabled:opacity-60'

interface Props {
  thread: ThreadSummary
  /** The chat is the one on the screen: deleting it goes to the new-chat screen. */
  isOpen: boolean
  /** Whether the dialog shows; the chat's menu opens it. */
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Where focus goes when the dialog closes: the chat's menu button. */
  returnFocus: RefObject<HTMLElement | null>
}

/**
 * A chat's delete dialog. What it says follows the chat's memory as the list last read it:
 * a chat not yet in memory warns, and offers to save it first.
 */
export function DeleteChat({ thread, isOpen, open, onOpenChange, returnFocus }: Props) {
  const { api, saves } = useServices()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [sending, setSending] = useState(false)
  const [failed, setFailed] = useState(false)
  const id = thread.thread_id
  const listKey = threadsQuery(api).queryKey

  const unsaved = thread.memory === 'pending'

  function readList() {
    return queryClient.invalidateQueries({ queryKey: listKey })
  }

  async function remove(choice?: 'save' | 'discard') {
    setSending(true)
    setFailed(false)
    let result: DeleteResult
    try {
      result = await api.deleteThread(id, choice)
    } catch {
      setSending(false)
      setFailed(true) // the backend is not there: the dialog stays, to try again
      return
    }

    switch (result.kind) {
      case 'deleted':
      case 'missing':
        onOpenChange(false)
        if (isOpen) navigate('/')
        queryClient.removeQueries({ queryKey: threadQuery(api, id).queryKey })
        void readList()
        break
      case 'saving':
        // The backend took it: the row shows it at once, as being saved. A read of the list
        // already on its way would still show the chat as it was (and as a failed saving),
        // so it is called off before the list is read again.
        await queryClient.cancelQueries({ queryKey: listKey })
        queryClient.setQueryData<ThreadSummary[]>(listKey, (list) =>
          list?.map((t) => (t.thread_id === id ? { ...t, memory: 'saving', deleting: true } : t)),
        )
        saves.watch(id, 'delete')
        onOpenChange(false)
        if (isOpen) navigate('/')
        queryClient.removeQueries({ queryKey: threadQuery(api, id).queryKey })
        void readList()
        break
      case 'refused':
        if (result.reason === 'not_saved') {
          // Something was said in the chat since the list was read: the dialog shows it as
          // it is now.
          await readList()
        } else {
          onOpenChange(false)
          void readList()
        }
        break
    }
    setSending(false)
  }

  return (
    <AlertDialog.Root
      open={open}
      onOpenChange={(next) => {
        if (!next && sending) return
        if (!next) setFailed(false)
        onOpenChange(next)
      }}
    >
      <AlertDialog.Portal>
        {/* Opened from the chats sheet the dialog is nested, and a nested backdrop is only
            drawn when forced. */}
        <AlertDialog.Backdrop
          forceRender
          className="fixed inset-0 bg-bone/80 transition-opacity duration-(--motion-base) ease-out data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:opacity-0"
        />
        {/* Grows into place as it fades in, from its own centre; leaves the same way, faster. */}
        <AlertDialog.Popup
          finalFocus={returnFocus}
          className="fixed top-1/2 left-1/2 flex max-h-[calc(100dvh-2rem)] w-[min(26rem,100%-2rem)] -translate-x-1/2 -translate-y-1/2 flex-col gap-5 overflow-y-auto rounded-panel border border-rule bg-paper p-6 text-ink transition-[opacity,scale] duration-(--motion-base) ease-out data-ending-style:scale-96 data-ending-style:opacity-0 data-ending-style:duration-(--motion-fast) data-starting-style:scale-96 data-starting-style:opacity-0"
        >
          <div className="flex flex-col gap-2">
            <AlertDialog.Title className="font-display text-panel-title">
              {unsaved ? "This chat isn't in memory yet" : 'Delete this chat?'}
            </AlertDialog.Title>
            <AlertDialog.Description className="text-message text-ink-muted">
              {unsaved
                ? "Splash hasn't saved anything from this chat to memory. If you delete it now, nothing from it will be remembered."
                : thread.memory === 'none'
                  ? 'The conversation is removed.'
                  : 'The conversation is removed. What Splash learned from it stays in memory.'}
            </AlertDialog.Description>
          </div>
          {failed && (
            <p role="alert" className="text-meta text-ink-muted">
              That didn't work. Try again.
            </p>
          )}
          {/* Cancel first in the page's order, so it holds focus when the dialog opens. The
              buttons stack with the filled one on top in a narrow window, and at every width
              when there are three: they do not fit one row of the dialog. */}
          <div
            className={`flex flex-col-reverse gap-2 ${unsaved ? '' : 'wide:flex-row wide:justify-end'}`}
          >
            <AlertDialog.Close disabled={sending} className={`${button} text-ink`}>
              Cancel
            </AlertDialog.Close>
            {unsaved && (
              <button
                type="button"
                disabled={sending}
                onClick={() => void remove('discard')}
                className={`${button} bg-tint text-ink`}
              >
                Delete without saving
              </button>
            )}
            <button
              type="button"
              disabled={sending}
              onClick={() => void remove(unsaved ? 'save' : undefined)}
              className={`${button} bg-ink text-paper`}
            >
              {unsaved ? 'Save to memory, then delete' : 'Delete'}
            </button>
          </div>
        </AlertDialog.Popup>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  )
}
