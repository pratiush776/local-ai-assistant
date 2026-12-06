import { useEffect, useRef, useState } from 'react'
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
} from '../services'
import { useIslandPhase } from '../theme/island'
import { sendSplashHome } from '../theme/splash'

const SUGGESTIONS = [
  "What's on my calendar today?",
  'Any unread mail?',
  "What's due this week?",
]

/**
 * `/`: the greeting with Splash beside it, the composer and three suggestions, centred
 * together. The greeting, its line, the composer's outer edge and the first suggestion share
 * one left edge. An app opened here opens over the screen, growing out of Splash beside
 * the greeting, in the screen's draft chat (Shell); the first message goes into that chat,
 * when there is one, so the assistant is told what is on the screen.
 */
export function NewChat() {
  const { api, live, draft } = useServices()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const starting = useRef(false)
  const splash = useRef<HTMLElement>(null)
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
  const [lastView, setLastView] = useState(app.view)
  if (app.view !== null && app.view !== lastView) setLastView(app.view)
  const shownView = app.view ?? lastView
  const { phase, island } = useIslandPhase(app.view !== null, isFetchedAfterMount, splash)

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
      // Splash goes home with the message: from here, to the message box of the chat.
      if (splash.current) sendSplashHome(splash.current)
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
      <div className="flex flex-1 flex-col justify-center overflow-y-auto px-side pt-6 pb-24">
        <div className="mx-auto flex w-full max-w-column flex-col gap-7">
          <div className="flex flex-col gap-2.5">
            {/* Splash greets you beside the greeting; its larger box takes no height from
                the line, so the greeting keeps its rhythm. */}
            <div className="flex items-center gap-2">
              <h1 className="min-w-0 font-display text-display">{hello}</h1>
              <span className="my-[-1.3rem] flex">
                <Splash
                  ref={splash}
                  place="greeting"
                  away={phase !== 'closed'}
                  working={false}
                  fieldId={MESSAGE_FIELD_ID}
                />
              </span>
            </div>
            <p className="text-[1.0625rem] leading-normal text-ink-muted">
              Ask about your mail, calendar, reminders or files.
            </p>
          </div>

          <Composer running={false} onSend={start} />

          <div className="flex flex-wrap gap-2">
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

      {draftId !== undefined && phase !== 'closed' && shownView !== null && (
        <Island ref={island} phase={phase} label={appName(shownView.app)}>
          <ChatApp
            threadId={draftId}
            view={shownView}
            running={app.running}
            island={island}
            dismissable={phase === 'open'}
          />
        </Island>
      )}
    </>
  )
}
