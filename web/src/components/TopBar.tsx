import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { useMatch, useNavigate } from 'react-router'
import { MAIL_BUTTON_ID } from '../core/mail'
import { afterTransitions } from '../theme/motion'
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
  /** Shows the open chat's Mail panel again; set while the chat has one and it is closed. */
  onShowMail?: () => void
}

/**
 * The bar above the screen, in both layouts. In a narrow window: the Chats button (it opens
 * the chats panel as a full-screen sheet), the chat's title, chat details, the new-chat
 * button. In a wide window with the panel docked: the title, at the conversation column's
 * left edge, and chat details at the right end; with the panel closed, the Chats button
 * (it docks the panel again) and the new-chat button at the left, then the title, then
 * chat details. In both, a chat whose Mail panel is closed has a Mail button before chat
 * details that shows the panel again.
 */
export function TopBar({ title, details, onShowMail }: Props) {
  const [sheet, setSheet] = useState(false)
  const navigate = useNavigate()
  const docked = useSyncExternalStore(subscribePanel, currentPanel) === 'open'
  const wide = useSyncExternalStore(subscribeWide, isWide)
  const chatId = useMatch('/c/:threadId')?.params.threadId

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

  const showMail = onShowMail && (
    <button
      type="button"
      id={MAIL_BUTTON_ID}
      onClick={onShowMail}
      className="flex min-h-11 shrink-0 cursor-pointer items-center rounded-full bg-paper px-4 text-chip font-semibold text-ink"
    >
      Mail
    </button>
  )

  return (
    // Opaque, so the conversation disappears under it and never runs into the title.
    <header className="relative flex min-h-11 items-center gap-2 bg-bone px-side pt-4 pb-4 wide:pt-3 wide:pb-5">
      <div
        className={
          wide
            ? // The panel is closed: its two buttons stack at the corner, the second hanging
              // below the bar in the page's margin, and the title keeps clear of them.
              'contents'
            : 'flex shrink-0 items-center gap-2'
        }
      >
        {wide ? (
          !docked && (
            <div className="absolute top-3 left-(--spacing-side) z-10 flex flex-col gap-3">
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
            </div>
          )
        ) : (
          <Dialog.Root open={sheet} onOpenChange={setSheet}>
            <Dialog.Trigger aria-label="Chats" className={`${roundButton} bg-paper`}>
              <PanelIcon />
            </Dialog.Trigger>
            <Dialog.Portal>
              {/* Slides in from the left, and out the same way, faster. */}
              <Dialog.Popup
                aria-label="Chats"
                className="fixed inset-0 flex bg-bone p-3 text-ink transition-[translate] duration-(--motion-base) ease-out data-ending-style:-translate-x-full data-ending-style:duration-(--motion-fast) data-starting-style:-translate-x-full"
              >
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

      {/* Another chat's title is not a change of name: it is drawn at once. */}
      {wide ? (
        // The title keeps one distance from whatever is at its left: the docked panel's
        // edge, or the corner's buttons when the panel is closed. Chat details balance it
        // at the right edge.
        <div
          className={`flex min-w-0 flex-1 items-center justify-between gap-3 ${
            docked ? 'ms-4' : 'ms-[calc(3.75rem+var(--spacing-side))]'
          }`}
        >
          {title !== null && <ChatTitle key={chatId} title={title} />}
          <div className="ms-auto flex shrink-0 items-center gap-2">
            {showMail}
            {details && <ChatDetails details={details} wide />}
          </div>
        </div>
      ) : (
        <>
          {title !== null && <ChatTitle key={chatId} title={title} />}
          <div className="ms-auto flex shrink-0 items-center gap-2">
            {showMail}
            {details && <ChatDetails details={details} wide={false} />}
            {newChat}
          </div>
        </>
      )}
    </header>
  )
}

/**
 * The chat's title. When it changes in the same chat (its written name arriving), the old
 * title fades out where it stood as the new one fades in.
 */
function ChatTitle({ title }: { title: string }) {
  const [shown, setShown] = useState(title)
  const [old, setOld] = useState<string | null>(null)
  const leaving = useRef<HTMLSpanElement>(null)
  if (title !== shown) {
    setOld(shown)
    setShown(title)
  }

  // The old title goes once it has faded (at once where motion is reduced).
  useLayoutEffect(() => {
    if (old === null || !leaving.current) return
    let current = true
    void afterTransitions(leaving.current).then(() => {
      if (current) setOld(null)
    })
    return () => {
      current = false
    }
  }, [old])

  const fade = 'transition-opacity duration-(--motion-base) ease-out'
  return (
    <div className="grid min-w-0 grid-cols-1">
      <h1
        key={shown}
        className={`col-start-1 row-start-1 min-w-0 truncate font-display text-panel-title text-ink ${
          old === null ? '' : `${fade} starting:opacity-0`
        }`}
      >
        {shown}
      </h1>
      {old !== null && (
        <span
          ref={leaving}
          key={old}
          aria-hidden="true"
          className={`pointer-events-none col-start-1 row-start-1 min-w-0 truncate font-display text-panel-title text-ink opacity-0 ${fade} starting:opacity-100`}
        >
          {old}
        </span>
      )}
    </div>
  )
}
