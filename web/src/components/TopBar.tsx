import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { Link, useMatch } from 'react-router'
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
import { APPS_MENU } from './islandDismiss'
import type { Paper } from '../services'
import { PaperChip } from './AboutYou'
import { ChatDetails, type Details } from './ChatDetails'
import { ChatsPanel } from './ChatsPanel'
import { CloseIcon, PanelIcon, TodayIcon } from './Icons'

const roundButton =
  'flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink'

// With no dock, the Chats control and sheet are the path to Apps. Tapping
// through them keeps the current Island in place for the app switch.
const opensApps = { [APPS_MENU]: '' }

interface Props {
  /** The open chat's title; `null` outside a conversation. */
  title: string | null
  /** The open chat's details; `null` outside a conversation. */
  details: Details | null
  /** The first meeting's chat is open: no chats panel is docked beside it. */
  meeting?: boolean
  /** Its paper, once it has a line. */
  paper?: Paper | null
}

/** Leave the centre of the bar free for Splash, including while a title changes. */
export function TopBar({ title, details, meeting = false, paper = null }: Props) {
  const [sheet, setSheet] = useState(false)
  const today = useMatch('/today')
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

  return (
    <header className="grid shrink-0 grid-cols-[minmax(0,1fr)_3.5rem_minmax(0,1fr)] items-center gap-y-2 bg-bone px-side pt-4 pb-2 wide:pt-0">
      <div className="flex min-h-11 min-w-0 items-center gap-2">
        {wide ? (
          !docked && !meeting && (
            <button
              {...opensApps}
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
          )
        ) : (
          <Dialog.Root open={sheet} onOpenChange={setSheet}>
            <Dialog.Trigger {...opensApps} aria-label="Chats" className={`${roundButton} bg-paper`}>
              <PanelIcon />
            </Dialog.Trigger>
            <Dialog.Portal>
              {/* Slides in from the left, and out the same way, faster. */}
              <Dialog.Popup
                {...opensApps}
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
        {wide && title !== null && <ChatTitle key={chatId} title={title} />}
      </div>
      <div className="col-start-3 flex justify-end gap-1">
        {!wide && paper ? (
          <PaperChip paper={paper} />
        ) : (
          details && <ChatDetails details={details} wide={wide} />
        )}
        {!today && (wide ? !docked || meeting : !paper) && (
          <Link to="/today" aria-label="Today" title="Today" className={`${roundButton} bg-paper`}>
            <TodayIcon />
          </Link>
        )}
      </div>
      {!wide && title !== null && (
        <div className="col-span-full min-w-0 text-center">
          <ChatTitle key={chatId} title={title} />
        </div>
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
