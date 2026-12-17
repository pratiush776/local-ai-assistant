import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useLocation, useNavigate } from 'react-router'
import { ChatApp } from '../components/ChatApp'
import { Composer, MESSAGE_FIELD_ID, type MessageOptions } from '../components/Composer'
import { Island } from '../components/Island'
import { Splash } from '../components/Splash'
import { appName, fitsContent } from '../core/apps'
import type { Finding } from '../core/day'
import { NEW_CHAT } from '../core/looks'
import { greeting } from '../core/time'
import type { Screen } from '../core/types'
import {
  AWAY_PLACEHOLDER,
  createChat,
  refusedAsAway,
  statusQuery,
  useLook,
  useMessagesWait,
  threadsQuery,
  useReplyVoice,
  useServices,
} from '../services'
import { useIsland } from '../theme/island'
import { fadeIsland, relayout, seen, type Before, type Layout, type Parts } from '../theme/relayout'
import { sendSplashHome } from '../theme/splash'

const SUGGESTIONS = [
  "What's on my calendar today?",
  'Any unread mail?',
  "What's due this week?",
]

const COMPARISON_QUESTIONS = [
  'Which method looks better?',
  'What were my scores?',
  'How could I test this fairly?',
]

function todayQuestions(topics: Finding[], selected?: Finding) {
  const calendar = 'What’s on my calendar today?'
  if (!topics.length) return ['What’s next?', calendar]

  const questions: string[] = []
  if (selected?.comparison) {
    questions.push('What were my scores?', 'What about the comparison?')
  } else {
    questions.push('What did you find overnight?')
    const decision = topics.find(f => f.logistics)?.logistics
    if (decision) questions.push('What about the ' + decision.subject + '?')
    else if (topics.some(f => f.comparison)) questions.push('What were my scores?')
  }
  const personal = topics.find(f => f.personal)?.personal
  if (personal) questions.push('What about ' + personal.title.replace(/^(An?|The) /, article => article.toLowerCase()) + '?')
  const discovery = topics.find(f => f.research)?.summary.split(' · ')[0]
  if (topics.some(f => f.web)) questions.push('What did you find on the web?')
  else if (discovery) questions.push('What about ' + discovery + '?')
  return [...questions, calendar]
}

/**
 * `/`: the greeting with Splash beside it, the composer and three suggestions, centred
 * together. The greeting, the composer's outer edge and the first suggestion share one left
 * edge. An app opened here opens in the screen's own island, with no chat made (Shell), and
 * the screen takes a chat's layout while it is open: the composer sits at the bottom where a chat has it, with
 * Splash at home on it, and Splash island grows from that home and comes back to it. The
 * change of layout is one motion with the island's (`relayout`): the composer glides to its
 * new place over the island's opening or closing, on its curve; the greeting, Splash beside
 * it and the suggestions step out of the way over the first part of the opening and come
 * back over the last part of the closing; and the island fades in as it leaves Splash's
 * home and out as it comes back to it (`fadeIsland`). The first message makes the chat (or
 * goes into the one its pictures made), says what is on the screen, and takes the open app
 * with it into that chat.
 */
export function NewChat() {
  const { api, live, looks, voice, waiting } = useServices()
  const status = useQuery(statusQuery(api)).data
  const scoped = status?.decision_chat
  const initiative = status?.initiative_chat
  const focus = useLocation().state?.findingId
  const day = useQuery({
    queryKey: ['day', 0],
    queryFn: ({ signal }) => api.day(0, signal),
    select: day => day.morning?.findings ?? [],
    enabled: !!(scoped || initiative),
    refetchInterval: initiative ? 30_000 : false,
    retry: false,
    gcTime: 0,
  })
  // A failed refresh cannot vouch for the last selection or its title.
  const topics = day.isSuccess ? day.data : undefined
  const hasFindings = !!topics?.length
  const available = topics?.some(f => f.comparison)
  const selected = initiative ? topics?.find(f => f.id === focus) : undefined
  const starters = initiative ? todayQuestions(topics ?? [], selected) : scoped ? (available ? COMPARISON_QUESTIONS : []) : SUGGESTIONS
  const placeholder = initiative
    ? (hasFindings ? 'Ask about today’s schedule or a finding' : 'Ask about today’s schedule')
    : scoped ? 'Ask about the comparison in Today' : undefined
  const replyVoice = useReplyVoice()
  const messagesWait = useMessagesWait()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const starting = useRef(false)
  const greeter = useRef<HTMLElement>(null)
  // Says what is on the screen, while an app is open here (ChatApp).
  const screen = useRef<(() => Screen | null) | null>(null)
  // The chat the pictures attached here go to, made with the first; the message then goes there too.
  const pictureChat = useRef<Promise<string> | null>(null)
  const splash = useRef<HTMLElement>(null)
  const scroller = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLDivElement>(null)
  const words = useRef<HTMLHeadingElement>(null)
  const greeterPlace = useRef<HTMLSpanElement>(null)
  const suggestions = useRef<HTMLDivElement>(null)
  const [deviceGreeting] = useState(() => greeting(new Date()))
  const hello = status?.demo_at ? greeting(new Date(status.demo_at)) : deviceGreeting

  // The screen's app, in the island, drawn as a chat's is (Conversation): open exactly
  // while the screen has a look; as it was when you arrived it is drawn without the morph.
  const look = useLook(NEW_CHAT)
  const open = look !== null

  // The layout follows the app: a chat's exactly while it is open. Each part is measured
  // just before each change (`before`) and moves from there into its new place; arriving,
  // it is drawn in place.
  const [layout, setLayout] = useState<Layout>(open ? 'chat' : 'welcome')
  const chat = layout === 'chat'
  const before = useRef<Before | null>(null)
  const parts = (): Parts | null => {
    const steps = [words.current, greeterPlace.current, suggestions.current]
    if (!box.current || !steps.every((step) => step !== null)) return null
    return { box: box.current, steps }
  }

  // Into a chat's layout the parts move before the island measures Splash at home, so it
  // grows out of Splash where it is seen: on the box, still in the middle.
  useLayoutEffect(() => {
    const moving = parts()
    if (layout !== 'chat' || !before.current || !moving || !scroller.current) return
    relayout('chat', moving, before.current, scroller.current)
  }, [layout])

  // The island is given the app while the screen has a chat's layout. Closing, it keeps the
  // app it drew until the welcome layout is in, so it folds toward Splash's home where that
  // is then: on the box in the middle.
  const [drawn, setDrawn] = useState(look)
  if (look !== null && look !== drawn) setDrawn(look)
  const { phase, shown, folded, unfolding, island } = useIsland(chat ? (look ?? drawn) : null, splash)

  // Back into the welcome layout the parts move after the island has measured Splash's
  // home, so the box rises to where the island folds. Either way the island fades as it
  // leaves Splash's home or comes back to it.
  useLayoutEffect(() => {
    const start = before.current
    before.current = null
    const moving = parts()
    if (!start || !moving || !scroller.current) return
    if (layout === 'welcome') relayout('welcome', moving, start, scroller.current)
    const wrap = island.current?.parentElement
    if (wrap) fadeIsland(layout, wrap, start.island)
  }, [layout, island])

  const wanted: Layout = open ? 'chat' : 'welcome'
  useLayoutEffect(() => {
    if (wanted === layout) return
    // Measured here, before the change is drawn, where each part is seen (part way through
    // a move, too); then what still moves is stopped, and each part moves on from there.
    // The new layout follows at once, in the same frame.
    const moving = parts()
    const wrap = island.current?.parentElement
    if (moving) {
      before.current = {
        box: seen(moving.box),
        steps: moving.steps.map(seen),
        island: wrap ? Number(getComputedStyle(wrap).opacity) : 0,
      }
      for (const element of [moving.box, ...moving.steps, wrap]) {
        for (const animation of element?.getAnimations() ?? []) animation.cancel()
      }
    }
    // oxlint-disable-next-line react/set-state-in-effect -- the change needs this measure first
    setLayout(wanted)
  }, [wanted, layout, island])

  // Speed: while you type, the backend reads what every new chat begins with. If it can
  // not be told, the first word is only slower.
  useEffect(() => {
    api.prepare().catch(() => {})
  }, [api])

  // A new chat starts in silence: what was still being said stops.
  useEffect(() => voice.stopSpeaking(), [voice])

  /**
   * The chat the pictures attached here are uploaded to: made with the first, and the same
   * one for the rest and for the message. One that could not be made is asked for again.
   */
  function chatForPictures(): Promise<string> {
    const made = (pictureChat.current ??= createChat(api, queryClient))
    made.catch(() => {
      if (pictureChat.current === made) pictureChat.current = null
    })
    return made
  }

  async function start(text: string, options?: MessageOptions): Promise<boolean> {
    if (starting.current) return true // a second press while the chat is being made
    starting.current = true
    try {
      const id = await (pictureChat.current ?? createChat(api, queryClient))
      // The assistant is told what is on the screen as it is sent: the open app, its list
      // and the rows in sight.
      const onScreen = looks.get(NEW_CHAT) === null ? null : (screen.current?.() ?? null)
      // Splash goes home with the message: from beside the greeting to the message box of
      // the chat. With an app open it is the island already, and stays the island there:
      // the app open here goes with the message into the new chat.
      if (!chat && greeter.current) sendSplashHome(greeter.current)
      looks.move(NEW_CHAT, id)
      pictureChat.current = null
      navigate(`/c/${encodeURIComponent(id)}`)
      // Splash is away making a video, or messages wait already: this one waits after them,
      // above the new chat's message box.
      if (messagesWait.waits) {
        waiting.add(id, text, { ...options, screen: onScreen })
        return true
      }
      // A new chat, where nothing has been said: it can be neither busy nor missing.
      // Refused as away, it waits in line. An answer read aloud (Settings' spoken replies)
      // is read in the chat it opens.
      void live
        .send(id, text, 0, {
          ...replyVoice(id, options?.speak === true),
          attachments: options?.attachments,
          screen: onScreen,
        })
        .then((result) => {
          if (result !== 'away') return
          waiting.add(id, text, { ...options, screen: onScreen })
          refusedAsAway(queryClient, api, waiting)
        })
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
          margins), and nothing here scrolls. Centred, a screen taller than the window starts
          at the top and scrolls (`safe`), never cut off above. */}
      <div
        ref={scroller}
        className={`flex flex-1 flex-col px-side ${
          chat ? 'justify-end overflow-hidden pb-4 wide:pb-3' : 'justify-center-safe overflow-y-auto pt-6 pb-24'
        }`}
      >
        <div className="relative mx-auto flex w-full max-w-column flex-col gap-7">
          {/* Splash greets you beside the greeting; its larger box takes no height from the
              line, so the greeting keeps its rhythm. In a chat's layout both have stepped out
              of the way: unseen, and they take no presses or focus. */}
          <div inert={chat} className="flex items-center gap-2">
            <h1 ref={words} className={`min-w-0 font-display text-display ${chat ? 'opacity-0' : ''}`}>
              {initiative ? 'Ask about today' : scoped && available ? 'Compare my study notes' : hello}
            </h1>
            <span ref={greeterPlace} className={`my-[-1.3rem] flex ${chat ? 'opacity-0' : ''}`}>
              <Splash
                ref={greeter}
                place="greeting"
                away={false}
                working={false}
                fieldId={MESSAGE_FIELD_ID}
              />
            </span>
          </div>

          {/* The message box, one element in both layouts. `relative`: Splash's home is
              placed against it, drawn while the island is out or on its way home. */}
          <div ref={box} className="relative">
            {(chat || phase !== 'closed') && (
              <Splash
                ref={splash}
                place="home"
                away={phase !== 'closed'}
                working={false}
                fieldId={MESSAGE_FIELD_ID}
              />
            )}
            {/* A picture attached here goes to a chat made with the first, where the
                message then goes too. */}
            <Composer
              running={false}
              placeholder={messagesWait.away ? AWAY_PLACEHOLDER : placeholder}
              chat={chatForPictures}
              onSend={start}
            />
          </div>

          {/* Under the composer, where it is in the centred layout, but out of the flow in a
              chat's, so the composer is the column's last line. */}
          <div
            ref={suggestions}
            inert={chat}
            className={`flex flex-wrap gap-2 ${chat ? 'absolute inset-x-0 top-full mt-7 opacity-0' : ''}`}
          >
            {scoped && <p className="w-full pb-1 text-row text-ink-muted">
              {available ? 'This demo uses the current study comparison from Today. Earlier messages stay in this chat.'
                : available === false ? 'There’s no current comparison to discuss. Check Today for what’s available.'
                : 'This demo answers questions about the current study comparison in Today.'}
            </p>}
            {initiative && <p className="w-full pb-1 text-row text-ink-muted">
              {selected ? selected.summary + ' ' : ''}Earlier messages stay in this chat.
            </p>}
            {starters.map((suggestion) => (
              <button
                key={suggestion}
                type="button"
                onClick={() => void start(suggestion).catch(() => {})}
                className="min-h-11 cursor-pointer rounded-full border border-rule px-4.5 text-row font-medium text-ink"
              >
                {suggestion}
              </button>
            ))}
          </div>
        </div>
      </div>

      {phase !== 'closed' && shown !== null && (
        <Island
          ref={island}
          phase={phase}
          unfolding={unfolding}
          folded={folded}
          label={appName(shown.app)}
          fits={fitsContent(shown.app)}
          welcome
        >
          <ChatApp place={NEW_CHAT} threadId={null} look={shown} island={island} phase={phase} screenRef={screen} />
        </Island>
      )}
    </>
  )
}
