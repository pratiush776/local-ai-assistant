import { useEffect, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { useNavigate } from 'react-router'
import { ChatsPanel } from './ChatsPanel'
import { ChatsIcon, CloseIcon, PlusIcon } from './Icons'

const roundButton =
  'flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink'

/**
 * The phone's top bar (under 768px): the Chats button, the chat's title, the new-chat
 * button. The Chats button opens the chats panel as a full-screen sheet.
 */
export function TopBar({ title }: { title: string | null }) {
  const [open, setOpen] = useState(false)
  const navigate = useNavigate()

  // The sheet belongs to the phone layout: widening the window past it closes the sheet.
  useEffect(() => {
    const wide = window.matchMedia('(min-width: 768px)')
    const close = (event: MediaQueryListEvent) => {
      if (event.matches) setOpen(false)
    }
    wide.addEventListener('change', close)
    return () => wide.removeEventListener('change', close)
  }, [])

  return (
    <header className="flex items-center justify-between gap-2 px-3 pt-3 pb-2 md:hidden">
      <Dialog.Root open={open} onOpenChange={setOpen}>
        <Dialog.Trigger aria-label="Chats" className={`${roundButton} bg-paper`}>
          <ChatsIcon />
        </Dialog.Trigger>
        <Dialog.Portal>
          <Dialog.Popup aria-label="Chats" className="fixed inset-0 flex bg-bone p-3 text-ink">
            <ChatsPanel
              variant="sheet"
              onChoose={() => setOpen(false)}
              extra={
                <Dialog.Close aria-label="Close" className={roundButton}>
                  <CloseIcon />
                </Dialog.Close>
              }
            />
          </Dialog.Popup>
        </Dialog.Portal>
      </Dialog.Root>

      {title === null ? (
        <span />
      ) : (
        <h1 className="min-w-0 truncate font-display text-[17px] font-bold tracking-[-0.01em]">
          {title}
        </h1>
      )}

      <button
        type="button"
        aria-label="New chat"
        onClick={() => navigate('/')}
        className={`${roundButton} bg-paper`}
      >
        <PlusIcon />
      </button>
    </header>
  )
}
