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
  /** The conversation below has scrolled: a hairline sits under the bar. */
  scrolled: boolean
}

/**
 * The bar above the screen, in both layouts. In a narrow window: the Chats button (it opens
 * the chats panel as a full-screen sheet), the chat's title, chat details, the new-chat
 * button. In a wide window with the panel docked: the title, at the conversation column's
 * left edge, and chat details at the right end; with the panel closed, the Chats button
 * (it docks the panel again) and the new-chat button at the left, then the title, then
 * chat details.
 */
export function TopBar({ title, details, scrolled }: Props) {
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
    // Three columns: the middle one lines up with the conversation column below (the same
    // side padding, the same 45rem at most); the buttons take the sides.
    <header
      className={`grid min-h-11 grid-cols-[1fr_minmax(0,var(--container-column))_1fr] items-center border-b bg-bone px-side pt-3 pb-2 wide:pt-2 ${
        scrolled ? 'border-rule' : 'border-transparent'
      }`}
    >
      <div className="col-start-1 flex items-center gap-2 pe-2">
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
        <h1 className="col-start-2 min-w-0 truncate font-display text-title">{title}</h1>
      )}

      <div className="col-start-3 flex items-center justify-end gap-2 ps-2">
        {details && <ChatDetails details={details} wide={wide} />}
        {!wide && newChat}
      </div>
    </header>
  )
}
