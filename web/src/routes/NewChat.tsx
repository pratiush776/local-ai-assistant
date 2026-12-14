import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { ChatApp } from '../components/ChatApp'
import { Composer, MESSAGE_FIELD_ID, type MessageOptions } from '../components/Composer'
import { DayView } from '../components/DayView'
import { Island } from '../components/Island'
import { Splash } from '../components/Splash'
import { appName, fitsContent } from '../core/apps'
import { dayLook, dayPart, hasDay, TODAY, waitingPath, type Day } from '../core/day'
import { NEW_CHAT } from '../core/looks'
import { greeting } from '../core/time'
import type { CalendarRow, ReminderRow, Screen } from '../core/types'
import {
  AWAY_PLACEHOLDER,
  createChat,
  itemsQuery,
  refusedAsAway,
  rowsOf,
  useLook,
  useMessagesWait,
  threadsQuery,
  useReplyVoice,
  waitingQuery,
  useServices,
} from '../services'
import { useIsland } from '../theme/island'
import { motionMs } from '../theme/motion'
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

/** How far the greeting, Splash beside it and the suggestions drift as they leave or come back, in rem. */
const DRIFT_REM = 1.25
/** Between the greeting, Splash beside it and the suggestions, each in turn. */
const STAGGER_MS = 40
/** The turn of the last of those three: the day, after them, leaves and comes back with the suggestions. */
const LAST_TURN = 2
/** The part of Splash island's opening over which they leave. */
const LEAVE_SHARE = 0.4
/** The part of its closing over which they come back. */
const RETURN_SHARE = 0.45

/** A part of the screen as it was seen just before the layout changed: where, and how visible. */
interface Seen {
  top: number
  opacity: number
}

/** The parts of the screen that move as its layout changes. */
interface Parts {
  /** The message box, with Splash at home on it: one element in both layouts. */
  box: HTMLElement
  /**
   * What steps out of the way in a chat's layout, in the order it leaves and comes back:
   * the greeting, Splash beside it, the suggestions, and the day while it is drawn.
   */
  steps: HTMLElement[]
}

/** The parts as they were seen just before the layout changed, and Splash island's own visibility (0 when it is not drawn). */
interface Before {
  box: Seen
  steps: Seen[]
  island: number
}

/**
 * `/`: the greeting with Splash beside it, the person's day under it while there is one
 * (DayView), the composer and three suggestions, centred together. The greeting, the composer's outer edge and the first suggestion share one left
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
  const dayPlace = useRef<HTMLDivElement>(null)
  const [opened] = useState(() => new Date())
  const hello = greeting(opened) // by the hour the screen opened

  // The day under the greeting, from the lists the island shows (the same kept lists) and
  // the questions waiting. A part not read, or whose read failed, is left out, unsaid.
  const events = useInfiniteQuery(itemsQuery(api, 'calendar', TODAY))
  const due = useInfiniteQuery(itemsQuery(api, 'reminders', TODAY))
  const asked = useQuery(waitingQuery(api))
  const day: Day = {
    events: dayPart(events.isError ? null : rowsOf<CalendarRow>(events.data), events.hasNextPage),
    reminders: dayPart(due.isError ? null : rowsOf<ReminderRow>(due.data), due.hasNextPage),
    waiting: dayPart(asked.isError ? null : (asked.data ?? null)),
  }
  const hasDayRows = hasDay(day)
  // The day is the one of the lists' last read, so a screen left open overnight names the new one.
  const readAt = new Date(Math.max(opened.getTime(), events.dataUpdatedAt, due.dataUpdatedAt, asked.dataUpdatedAt))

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
    return { box: box.current, steps: dayPlace.current ? [...steps, dayPlace.current] : steps }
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
          margins), and nothing here scrolls. Centred, a day taller than the window starts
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
              {hello}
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

          {/* The day, between the greeting and the message box while there is one. In a
              chat's layout it steps out of the way with the greeting, out of the flow. */}
          {hasDayRows && (
            <div
              ref={dayPlace}
              inert={chat}
              className={chat ? 'absolute inset-x-0 bottom-full opacity-0' : undefined}
            >
              <DayView
                day={day}
                now={readAt}
                onOpen={(app) => looks.set(NEW_CHAT, dayLook(app))}
                onChat={(question) => void navigate(waitingPath(question))}
              />
            </div>
          )}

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
              placeholder={messagesWait.away ? AWAY_PLACEHOLDER : undefined}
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

/** Where `element` is seen now, and how visible, part way through a move included. */
function seen(element: Element): Seen {
  return { top: element.getBoundingClientRect().top, opacity: Number(getComputedStyle(element).opacity) }
}

/**
 * Moves the parts of the screen from where they were seen (`start`) into their places in
 * the layout it now has (`into`), as one motion with Splash island's, by transform and
 * opacity alone. The box glides over the island's opening or closing on its curve. The
 * greeting, Splash beside it and the suggestions, each in turn, leave over the first part
 * of the opening and come back over the last part of the closing, drifting a little the way
 * the box goes; one still in sight (a change of mind soon after) turns back from where it
 * is at once. Where motion is reduced nothing travels: the box fades in where it now is,
 * and the rest fades out or in. While they move `scroller` does not scroll, so the move
 * shows no scroll bar.
 */
function relayout(into: Layout, { box, steps }: Parts, start: Before, scroller: HTMLElement): void {
  const root = getComputedStyle(document.documentElement)
  const moves: Animation[] = []
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
    const fade = { duration: motionMs('--motion-fast'), easing: 'linear' }
    moves.push(box.animate([{ opacity: 0 }, { opacity: 1 }], fade))
    steps.forEach((step, index) => {
      const from = start.steps[index] ?? seen(step)
      moves.push(step.animate([{ opacity: from.opacity }, { opacity: into === 'chat' ? 0 : 1 }], fade))
    })
  } else {
    const duration = motionMs(into === 'chat' ? '--motion-island-open' : '--motion-island-close')
    const shift = (element: Element, from: Seen) => from.top - element.getBoundingClientRect().top
    moves.push(
      box.animate([{ transform: `translateY(${shift(box, start.box)}px)` }, { transform: 'none' }], {
        duration,
        easing: root.getPropertyValue('--ease-in-out-expo'),
      }),
    )
    const drift = DRIFT_REM * parseFloat(root.fontSize) * (into === 'chat' ? 1 : -1)
    const easing = root.getPropertyValue('--ease-out')
    steps.forEach((step, index) => {
      // The day, drawn between the measure and this move, moves on from where it is.
      const from = start.steps[index] ?? seen(step)
      const there = shift(step, from)
      const turn = Math.min(index, LAST_TURN)
      if (into === 'chat') {
        const keyframes = [
          { transform: `translateY(${there}px)`, opacity: from.opacity },
          { transform: `translateY(${there + drift}px)`, opacity: 0 },
        ]
        moves.push(
          step.animate(keyframes, { duration: duration * LEAVE_SHARE, delay: turn * STAGGER_MS, easing, fill: 'backwards' }),
        )
        return
      }
      const inSight = from.opacity > 0
      const length = duration * RETURN_SHARE
      const keyframes = [
        { transform: `translateY(${inSight ? there : -drift}px)`, opacity: from.opacity },
        { transform: 'none', opacity: 1 },
      ]
      const delay = inSight ? 0 : duration - length - (LAST_TURN - turn) * STAGGER_MS
      moves.push(step.animate(keyframes, { duration: length, delay, easing, fill: 'backwards' }))
    })
  }
  scroller.style.overflowY = 'hidden'
  // A move called off for another leaves the scroller to the one that took its place.
  const done = () => {
    if ([box, ...steps].every((part) => part.getAnimations().length === 0)) scroller.style.overflowY = ''
  }
  for (const move of moves) move.finished.then(done, done)
}

/**
 * Splash island, by its outer box (`wrap`), fades in from how visible it was (`from`) as it
 * leaves Splash's home on the box, and out over the last moment of its closing, as it comes
 * back to it: on this screen Splash is not drawn at home once the island is home. Where
 * motion is reduced the island fades in its place already (index.css).
 */
function fadeIsland(into: Layout, wrap: HTMLElement, from: number): void {
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return
  const root = getComputedStyle(document.documentElement)
  const fast = motionMs('--motion-fast')
  if (into === 'chat') {
    wrap.animate([{ opacity: from }, { opacity: 1 }], { duration: fast, easing: root.getPropertyValue('--ease-out') })
    return
  }
  const closing = motionMs('--motion-island-close')
  wrap.animate([{ opacity: from }, { opacity: from, offset: 1 - fast / closing }, { opacity: 0 }], {
    duration: closing,
    easing: 'linear',
    fill: 'forwards',
  })
}
