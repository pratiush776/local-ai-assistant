import { useEffect, useState, useSyncExternalStore } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { useNavigate } from 'react-router'
import { choosePanel, currentPanel, subscribePanel, WIDE_LAYOUT } from '../theme/panel'
import { ChatsPanel } from './ChatsPanel'
import { CloseIcon, PanelIcon, PlusIcon } from './Icons'

const roundButton =
  'flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink'

interface Props {
  /** The open chat's title; `null` on the new-chat screen. */
  title: string | null
  /** The conversation below has scrolled: a hairline sits under the bar. */
  scrolled: boolean
}

/**
 * The bar above the screen, in both layouts. In a narrow window: the Chats button (it opens
 * the chats panel as a full-screen sheet), the chat's title, the new-chat button. In a wide
 * window with the panel docked: the title alone, at the conversation column's left edge;
 * with the panel closed, the Chats button (it docks the panel again) and the new-chat
 * button at the left, then the title.
 */
export function TopBar({ title, scrolled }: Props) {
  const [open, setOpen] = useState(false)
  const navigate = useNavigate()
  const docked = useSyncExternalStore(subscribePanel, currentPanel) === 'open'

  // The sheet belongs to the narrow layout: widening the window past it closes the sheet.
  useEffect(() => {
    const wide = window.matchMedia(WIDE_LAYOUT)
    const close = (event: MediaQueryListEvent) => {
      if (event.matches) setOpen(false)
    }
    wide.addEventListener('change', close)
    return () => wide.removeEventListener('change', close)
  }, [])

  const newChat = (className: string) => (
    <button
      type="button"
      aria-label="New chat"
      onClick={() => navigate('/')}
      className={`${roundButton} bg-paper ${className}`}
    >
      <PlusIcon />
    </button>
  )

  return (
    // Three columns: the middle one lines up with the conversation column below (the same
    // side padding, the same 45rem at most); the buttons take the sides.
    <header
      className={`grid min-h-11 grid-cols-[1fr_minmax(0,var(--container-column))_1fr] items-center border-b bg-bone px-side pt-3 pb-2 wide:pt-2 ${
        scrolled ? 'border-rule' : 'border-transparent'
      } ${title === null && docked ? 'wide:hidden' : ''}`}
    >
      <div className={`col-start-1 flex items-center gap-2 pe-2 ${docked ? 'wide:hidden' : ''}`}>
        <Dialog.Root
          open={open}
          onOpenChange={(next) => {
            // In a wide window the Chats button docks the panel; in a narrow one it opens the sheet.
            if (next && window.matchMedia(WIDE_LAYOUT).matches) choosePanel('open')
            else setOpen(next)
          }}
        >
          <Dialog.Trigger aria-label="Chats" className={`${roundButton} bg-paper`}>
            <PanelIcon />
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
        {newChat('max-wide:hidden')}
      </div>

      {title !== null && (
        <h1 className="col-start-2 min-w-0 truncate font-display text-title">{title}</h1>
      )}

      <div className="col-start-3 flex justify-end ps-2 wide:hidden">{newChat('')}</div>
    </header>
  )
}
