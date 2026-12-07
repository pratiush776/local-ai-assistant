import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { ChatApp } from '../components/ChatApp'
import { Composer, MESSAGE_FIELD_ID } from '../components/Composer'
import { Island } from '../components/Island'
import { Splash } from '../components/Splash'
import { appName } from '../core/apps'
import { greeting } from '../core/time'
import {
  createChat,
  threadQuery,
  threadsQuery,
  useAppView,
  useDraftChat,
  useServices,
  useShell,
} from '../services'
import { useIsland } from '../theme/island'
import { sendSplashHome } from '../theme/splash'

const SUGGESTIONS = [
  "What's on my calendar today?",
  'Any unread mail?',
  "What's due this week?",
]

/**
 * How the new-chat screen is laid out: `welcome`, centred; `chat`, a chat's layout, while
 * an app is open over it.
 */
type Layout = 'welcome' | 'chat'

/** What steps out of the way in a chat's layout: it fades, and takes no presses or focus. */
const STEPS_AWAY = 'transition-opacity duration-(--motion-base) ease-out'

/**
 * `/`: the greeting with Splash beside it, the composer and three suggestions, centred
 * together. The greeting, its line, the composer's outer edge and the first suggestion share
 * one left edge. An app opened here opens in the screen's draft chat (Shell), and the
 * screen takes a chat's layout while it is open: the greeting and the suggestions fade out
 * of the way, the composer sits at the bottom where a chat has it, with Splash at home on
 * it, and the island grows from that home and comes back to it. Once the app is closed the
 * screen is centred again. The first message goes into the draft chat, when there is one,
 * so the assistant is told what is on the screen.
 */
export function NewChat() {
  const { api, live, draft } = useServices()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const starting = useRef(false)
  const greeter = useRef<HTMLElement>(null)
  // Sends the island's report of the rows on the screen that waits, if any (ChatApp).
  const flushWindow = useRef<(() => Promise<void>) | null>(null)
  const splash = useRef<HTMLElement>(null)
  const scroller = useRef<HTMLDivElement>(null)
  const column = useRef<HTMLDivElement>(null)
  const [hello] = useState(() => greeting(new Date())) // by the hour the screen opened

  // The draft chat's app, in the island, drawn as a chat's is (Conversation): open exactly
  // while the draft has a view; the draft as it was when you arrived is drawn without the
  // morph, and so is the first read after arriving.
  const draftId = useDraftChat()
  const { isFetchedAfterMount } = useQuery({
    ...threadQuery(api, draftId ?? ''),
    enabled: draftId !== undefined,
  })
  const app = useAppView(draftId)
  const open = app.view !== null
  const { switching } = useShell()

  // The layout follows the app: a chat's from before the island grows until it is home
  // again. The column is measured just before each change (`from`) and moves from there
  // into its new place; arriving, it is drawn in place. This runs before the island's own
  // measuring, so the island grows from Splash where it is seen, on the moving composer.
  const [layout, setLayout] = useState<Layout>(open ? 'chat' : 'welcome')
  const chat = layout === 'chat'
  const from = useRef<DOMRect | null>(null)
  useLayoutEffect(() => {
    const start = from.current
    from.current = null
    const box = column.current
    if (!start || !box || !scroller.current) return
    for (const moving of box.getAnimations()) moving.cancel()
    if (isFetchedAfterMount) moveFrom(box, scroller.current, start)
  }, [layout, isFetchedAfterMount])

  const { phase, shown, folded, unfolding, island } = useIsland(
    chat ? app.view : null,
    switching === draftId,
    isFetchedAfterMount,
    splash,
  )

  const wanted: Layout = open || phase !== 'closed' ? 'chat' : 'welcome'
  useLayoutEffect(() => {
    if (wanted === layout) return
    // Measured here, before the change is drawn: the new layout follows at once, in the
    // same frame.
    from.current = column.current?.getBoundingClientRect() ?? null
    // oxlint-disable-next-line react/set-state-in-effect -- the change needs this measure first
    setLayout(wanted)
  }, [wanted, layout])

  // Speed: while you type, the backend reads what every new chat begins with. If it can
  // not be told, the first word is only slower.
  useEffect(() => {
    api.prepare().catch(() => {})
  }, [api])

  async function start(text: string): Promise<boolean> {
    if (starting.current) return true // a second press while the chat is being made
    starting.current = true
    try {
      await draft.ready
      const id = draft.current() ?? (await createChat(api, queryClient))
      // The assistant sees the rows the person sees in the draft's app as they send.
      await flushWindow.current?.()
      // Splash goes home with the message: from beside the greeting to the message box of
      // the chat. With an app open it is the island already, and stays the island there.
      if (!chat && greeter.current) sendSplashHome(greeter.current)
      navigate(`/c/${encodeURIComponent(id)}`)
      // A new chat, or the draft, where nothing has been said: it can be neither busy nor
      // missing, so the result needs no handling here.
      void live.send(id, text, 0)
      return true
    } catch (error) {
      // The chat could not be made. Asking for the chats again is how the page finds out,
      // and says, that the backend is not there (Shell).
      void queryClient.invalidateQueries({ queryKey: threadsQuery(api).queryKey })
      throw error
    } finally {
      starting.current = false
    }
  }

  return (
    <>
      {/* In a chat's layout the composer sits on the bottom edge as a chat's does (its
          margins), and nothing here scrolls. */}
      <div
        ref={scroller}
        className={`flex flex-1 flex-col px-side ${
          chat ? 'justify-end overflow-hidden pb-4 wide:pb-3' : 'justify-center overflow-y-auto pt-6 pb-24'
        }`}
      >
        <div ref={column} className="relative mx-auto flex w-full max-w-column flex-col gap-7">
          <div inert={chat} className={`flex flex-col gap-2.5 ${STEPS_AWAY} ${chat ? 'opacity-0' : ''}`}>
            {/* Splash greets you beside the greeting; its larger box takes no height from
                the line, so the greeting keeps its rhythm. */}
            <div className="flex items-center gap-2">
              <h1 className="min-w-0 font-display text-display">{hello}</h1>
              <span className="my-[-1.3rem] flex">
                <Splash
                  ref={greeter}
                  place="greeting"
                  away={false}
                  working={false}
                  fieldId={MESSAGE_FIELD_ID}
                />
              </span>
            </div>
            <p className="text-[1.0625rem] leading-normal text-ink-muted">
              Ask about your mail, calendar, reminders or files.
            </p>
          </div>

          {/* `relative`: Splash's home is placed against the message box. */}
          <div className="relative">
            {chat && (
              <Splash
                ref={splash}
                place="home"
                away={phase !== 'closed'}
                working={false}
                fieldId={MESSAGE_FIELD_ID}
              />
            )}
            <Composer running={false} onSend={start} />
          </div>

          {/* Under the composer, where it is in the centred layout, but out of the flow in a
              chat's, so the composer is the column's last line. */}
          <div
            inert={chat}
            className={`flex flex-wrap gap-2 ${STEPS_AWAY} ${chat ? 'absolute inset-x-0 top-full mt-7 opacity-0' : ''}`}
          >
            {SUGGESTIONS.map((suggestion) => (
              <button
                key={suggestion}
                type="button"
                onClick={() => void start(suggestion).catch(() => {})}
                className="min-h-11 cursor-pointer rounded-full border border-rule px-4.5 text-[0.9375rem] font-medium text-ink"
              >
                {suggestion}
              </button>
            ))}
          </div>
        </div>
      </div>

      {draftId !== undefined && phase !== 'closed' && shown !== null && (
        <Island ref={island} phase={phase} unfolding={unfolding} folded={folded} label={appName(shown.app)}>
          <ChatApp
            threadId={draftId}
            view={shown}
            running={app.running}
            island={island}
            phase={phase}
            flushRef={flushWindow}
          />
        </Island>
      )}
    </>
  )
}

/**
 * Moves `column` from where it was (`start`, its box before the layout changed) into its
 * place now, on Splash's travel (its duration and the drawer curve); where motion is
 * reduced it fades in there instead. While it moves, `scroller` does not scroll, so the
 * move shows no scroll bar.
 */
function moveFrom(column: HTMLElement, scroller: HTMLElement, start: DOMRect): void {
  const root = getComputedStyle(document.documentElement)
  const move = matchMedia('(prefers-reduced-motion: reduce)').matches
    ? column.animate([{ opacity: 0 }, { opacity: 1 }], {
        duration: parseFloat(root.getPropertyValue('--motion-fast')),
        easing: 'linear',
      })
    : column.animate(
        [{ transform: `translateY(${start.top - column.getBoundingClientRect().top}px)` }, { transform: 'none' }],
        {
          duration: parseFloat(root.getPropertyValue('--motion-travel')),
          easing: root.getPropertyValue('--ease-drawer'),
        },
      )
  scroller.style.overflowY = 'hidden'
  // A move called off for another leaves the scroller to the one that took its place.
  const done = () => {
    if (column.getAnimations().length === 0) scroller.style.overflowY = ''
  }
  move.finished.then(done, done)
}
