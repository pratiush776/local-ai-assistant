import { useEffect, useState, useSyncExternalStore } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { useNavigate } from 'react-router'
import {
  choosePanel,
  CLOSE_CHATS_ID,
  currentPanel,
  handFocusTo,
  isWide,
  OPEN_CHATS_ID,
  subscribePanel,
  subscribeWide,
} from '../theme/panel'
import { ChatDetails, type Details } from './ChatDetails'
import { ChatsPanel } from './ChatsPanel'
import { CloseIcon, PanelIcon, PlusIcon } from './Icons'

const roundButton =
  'flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink'

interface Props {
  /** The open chat's title; `null` on the new-chat screen. */
  title: string | null
  /** The open chat's details; `null` on the new-chat screen. */
  details: Details | null
}

/**
 * The bar above the screen, in both layouts. In a narrow window: the Chats button (it opens
 * the chats panel as a full-screen sheet), the chat's title, chat details, the new-chat
 * button. In a wide window with the panel docked: the title, at the conversation column's
 * left edge, and chat details at the right end; with the panel closed, the Chats button
 * (it docks the panel again) and the new-chat button at the left, then the title, then
 * chat details.
 */
export function TopBar({ title, details }: Props) {
  const [sheet, setSheet] = useState(false)
  const navigate = useNavigate()
  const docked = useSyncExternalStore(subscribePanel, currentPanel) === 'open'
  const wide = useSyncExternalStore(subscribeWide, isWide)

  // The sheet belongs to the narrow layout: widening the window closes it for good.
  useEffect(
    () =>
      subscribeWide(() => {
        if (isWide()) setSheet(false)
      }),
    [],
  )

  // On the new-chat screen of a wide window with the panel docked the bar would be empty.
  if (wide && docked && title === null) return null

  const newChat = (
    <button
      type="button"
      aria-label="New chat"
      onClick={() => navigate('/')}
      className={`${roundButton} bg-paper`}
    >
      <PlusIcon />
    </button>
  )

  return (
    // Opaque, so the conversation disappears under it and never runs into the title. The
    // title starts at the left edge and chat details end at the right edge.
    <header className="flex min-h-11 items-center gap-2 bg-bone px-side pt-3 pb-2 wide:pt-2">
      <div className="flex shrink-0 items-center gap-2 empty:hidden">
        {wide ? (
          !docked && (
            <>
              <button
                type="button"
                id={OPEN_CHATS_ID}
                aria-label="Chats"
                onClick={() => {
                  choosePanel('open')
                  handFocusTo(CLOSE_CHATS_ID)
                }}
                className={`${roundButton} bg-paper`}
              >
                <PanelIcon />
              </button>
              {newChat}
            </>
          )
        ) : (
          <Dialog.Root open={sheet} onOpenChange={setSheet}>
            <Dialog.Trigger aria-label="Chats" className={`${roundButton} bg-paper`}>
              <PanelIcon />
            </Dialog.Trigger>
            <Dialog.Portal>
              <Dialog.Popup aria-label="Chats" className="fixed inset-0 flex bg-bone p-3 text-ink">
                <ChatsPanel
                  variant="sheet"
                  onChoose={() => setSheet(false)}
                  extra={
                    <Dialog.Close aria-label="Close" className={roundButton}>
                      <CloseIcon />
                    </Dialog.Close>
                  }
                />
              </Dialog.Popup>
            </Dialog.Portal>
          </Dialog.Root>
        )}
      </div>

      {title !== null && (
        <h1 className="min-w-0 truncate text-row font-medium text-ink-muted">{title}</h1>
      )}

      <div className="ms-auto flex shrink-0 items-center gap-2">
        {details && <ChatDetails details={details} wide={wide} />}
        {!wide && newChat}
      </div>
    </header>
  )
}
