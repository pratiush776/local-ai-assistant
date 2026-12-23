import { useContext, useEffect, useRef, useState, type RefObject } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useLocation, useNavigate } from 'react-router'
import { Composer, type MessageOptions } from './Composer'
import { WorkingLine } from './WorkingLine'
import { useDesktopProfile } from './useDesktopProfile'
import { aboutMe, asksForMeeting, PROFILE } from '../core/meeting'
import { pictureIntent } from '../core/pictures'
import type { Finding } from '../core/day'
import { NEW_CHAT, screenOf } from '../core/looks'
import { dayPlaceholder } from './todayScreen'
import type { MessageScreen, Screen, TodayScreen } from '../core/types'
import {
  appsQuery,
  PrivateDoor,
  createChat,
  refusedAsAway,
  statusQuery,
  useMessagesWait,
  threadsQuery,
  useReplyVoice,
  useServices,
} from '../services'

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
 * The first message uses the same composer and delivery path as a running conversation.
 * Keep this outside the keyed day panels so a refresh never discards a draft or upload.
 */
export function FirstMessage({ screen, focus, hello = false }: { hello?: boolean; focus?: TodayScreen | null; screen: RefObject<(() => Screen | null) | null> }) {
  const { api, live, looks, voice, waiting } = useServices()
  const profile = useDesktopProfile()
  const privacy = useContext(PrivateDoor)
  const status = useQuery(statusQuery(api)).data
  const scoped = status?.decision_chat
  const initiative = status?.initiative_chat
  const findingId = useLocation().state?.findingId
  const day = useQuery({
    queryKey: ['day', 0],
    // Today shares this cache key. Invalidating it after a settings change
    // must still request the live overview, including the greeting.
    queryFn: ({ signal }) => api.day(0, signal, true),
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
  const selected = initiative ? topics?.find(f => f.id === findingId) : undefined
  const starters = initiative ? todayQuestions(topics ?? [], selected) : scoped && available ? COMPARISON_QUESTIONS : []
  const context = scoped || initiative ? null : focus
  const placeholder = context ? dayPlaceholder[context.kind] : initiative
    ? (hasFindings ? 'Ask about today’s schedule or a finding' : 'Ask about today’s schedule')
    : scoped ? 'Ask about the comparison in Today' : undefined
  const replyVoice = useReplyVoice()
  const transferMicTo = useRef<string | null>(null)
  const messagesWait = useMessagesWait()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const starting = useRef(false)
  const [creating, setCreating] = useState(false)
  const [couldNotStart, setCouldNotStart] = useState(false)
  // The chat the pictures attached here go to, made with the first; the message then goes there too.
  const pictureChat = useRef<Promise<string> | null>(null)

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
    const made = (pictureChat.current ??= createChat(api, queryClient, hello))
    made.catch(() => {
      if (pictureChat.current === made) pictureChat.current = null
    })
    return made
  }

  /** What the message says is on the screen: the app or the item open on Today. */
  function onScreenNow(): MessageScreen | null {
    const look = looks.get(NEW_CHAT)
    if (aboutMe(look)) return null
    return look === null ? context ?? null : screen.current?.() ??
      screenOf(look, queryClient.getQueryData(appsQuery(api).queryKey)?.find(app => app.app === look.app), [], [])
  }

  async function start(text: string, options?: MessageOptions): Promise<boolean> {
    if (starting.current) return true // a second press while the chat is being made
    starting.current = true
    setCreating(true)
    setCouldNotStart(false)
    try {
      // Capture at Send, before making the chat. A later fold, refresh or
      // queued delivery must never substitute a different item.
      const requested = !!profile && !pictureChat.current && asksForMeeting(text)
      if (requested && profile?.resume) {
        const target = `/c/${encodeURIComponent(profile.resume)}`
        transferMicTo.current = target
        navigate(target)
        return true
      }
      const meeting = hello || requested
      const onScreen = requested ? null : onScreenNow()
      const id = await (pictureChat.current ?? createChat(api, queryClient, meeting))
      // An app open on Today comes along with the first message.
      if (requested) looks.set(NEW_CHAT, null)
      else looks.move(NEW_CHAT, id)
      pictureChat.current = null
      const destination = `/c/${encodeURIComponent(id)}`
      transferMicTo.current = destination
      navigate(destination, { replace: hello })
      if (meeting) void queryClient.invalidateQueries({ queryKey: PROFILE })
      // Splash is away rendering media, or messages wait already: this one waits after them,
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
          ...replyVoice(id, options?.voiceInput === true),
          attachments: options?.attachments,
          ...pictureIntent(options),
          screen: onScreen,
          open: options?.open,
          introduction: meeting,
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
      if (profile) setCouldNotStart(true)
      void queryClient.invalidateQueries({ queryKey: threadsQuery(api).queryKey })
      throw error
    } finally {
      starting.current = false
      setCreating(false)
    }
  }

  return (
    <div className="composer-dock">
      <div className="mx-auto w-full max-w-column">
        {(initiative || scoped) && (
          <div className="mb-3 flex max-h-[24dvh] flex-wrap gap-2 overflow-y-auto">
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
        )}
        {privacy?.ended && <p role="status" className="mx-auto mb-2 w-fit rounded-full bg-paper px-3.5 py-2 text-meta text-ink">
          Private chat ended · No chat saved
        </p>}
        {creating && <WorkingLine sentence={null} />}
        {couldNotStart && <p role="alert" className="mb-2 text-center text-meta text-ink-muted">
          Couldn’t start a chat. Your message is still here. Try sending again.
        </p>}
        <Composer
          transferMicTo={transferMicTo}
          beforePrivate={privacy?.beforeStart}
          running={false}
          placeholder={messagesWait.placeholder ?? placeholder}
          chat={chatForPictures}
          onSend={start}
          onSaying={hello ? undefined : words => api.ahead(null, words, onScreenNow())}
        />
      </div>
    </div>
  )
}
