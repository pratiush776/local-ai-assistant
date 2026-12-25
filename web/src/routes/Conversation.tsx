import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams } from 'react-router'
import { AboutYou } from '../components/AboutYou'
import { Answer } from '../components/Answer'
import { PictureActions } from '../components/pictureActions'
import { PrivateTools } from '../components/PrivateChat'
import { DrawerIsland } from '../components/AppsMenu'
import { DRAWER, useDrawer } from '../components/useDrawer'
import { ChatApp } from '../components/ChatApp'
import {
  Composer,
  MESSAGE_FIELD_ID,
  type ComposerHandle,
  type MessageOptions,
  type WaitingCard,
} from '../components/Composer'
import { Markdown } from '../components/Markdown'
import { NotedRow } from '../components/NotedRow'
import { useArrivedChanges } from '../components/useArrivedChanges'
import { answerOver } from '../components/useMeeting'
import { useNewlyNoted } from '../components/useNewlyNoted'
import { useUndo, type Undoing } from '../components/useUndo'
import { Island } from '../components/Island'
import { TRANSCRIPT } from '../components/islandDismiss'
import { type OpenedSource, SourcePanel } from '../components/SourcePanel'
import type { OpenSource } from '../components/sourcesContext'
import { Splash } from '../components/Splash'
import { UserMessage } from '../components/UserMessage'
import { WaitingStack } from '../components/WaitingStack'
import { ApiError } from '../core/api'
import { APP_SWITCHER_ID, appName, fitsContent } from '../core/apps'
import { replacedIds, shownParts, waitingDecision } from '../core/decisions'
import { endingFor } from '../core/endings'
import { handsFree } from '../core/handsfree'
import type { LiveEntry, Recorded } from '../core/live'
import { type Look, lookOfShow } from '../core/looks'
import { displayNumbers, sourceLabel } from '../core/sources'
import { momentOf } from '../core/turn'
import { pictureIntent } from '../core/pictures'
import type { Part, Screen, ShownList, Source } from '../core/types'
import {
  featuresQuery,
  refusedAsAway,
  settingsQuery,
  statusQuery,
  threadQuery,
  useLatestThread,
  useLiveTurn,
  useLook,
  useMessagesWait,
  useReplyVoice,
  useServices,
  useShell,
  voiceQuery,
} from '../services'
import { useIsland } from '../theme/island'
import { handFocusTo, isWide, subscribeWide } from '../theme/panel'

const WAKING = 'Waking up. The first message takes a few seconds.'

/** Within this distance of the bottom, the reader is following the newest text. */
const FOLLOW_SLACK_PX = 48

/** `/c/:threadId`: one chat. */
export function Conversation() {
  const { threadId = '' } = useParams()
  return <ConversationView key={threadId} threadId={threadId} />
}

/**
 * Answers a question of the turn it sits in: that turn, and how many turns come before it.
 * `spoken`: whether it was said or typed; without it, a button of the card was pressed.
 */
type AnswerCard = (
  turn: Recorded,
  base: number,
  requestId: string,
  answer: 'yes' | 'no',
  spoken?: boolean,
) => void

export function ConversationView({ threadId }: { threadId: string }) {
  const { api, live, looks, voice, waiting, privateSession } = useServices()
  const { data: features } = useQuery(featuresQuery(api))
  const replyVoice = useReplyVoice()
  const messagesWait = useMessagesWait()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { data: thread, error, refetch, isFetching } = useQuery(threadQuery(api, threadId))
  const missing = error instanceof ApiError && error.status === 404
  const newlyNoted = useNewlyNoted(thread?.turns)
  const { latest } = useLatestThread(threadId)
  const entry = useLiveTurn(threadId)
  const arrivedChanges = useArrivedChanges(entry)
  const scroller = useRef<HTMLDivElement>(null)
  const column = useRef<HTMLDivElement>(null)
  const composer = useRef<ComposerHandle>(null)
  const following = useRef(true)
  // The change whose card was answered, or whose Undo was pressed, last here: the focus
  // stays at its place, through the redraws of its turn, until a message is sent.
  const [pressed, setPressed] = useState<string | null>(null)
  const { pressOf, undo } = useUndo(threadId)
  const undoing: Undoing = {
    pressOf,
    undo: (requestId) => {
      setPressed(requestId)
      undo(requestId)
    },
  }
  // The source whose panel is open, with the turn whose answer it is a source of (its index).
  const [opened, setOpened] = useState<(OpenedSource & { turn: number }) | null>(null)
  const wide = useSyncExternalStore(subscribeWide, isWide)
  const { sourceSlot, onPaper, paper, opening, setOpening } = useShell()

  // The chat's island, as this page keeps it: open exactly while an app is open in it, so
  // another app takes the place of one open in it, through the pill. Coming back to the
  // chat it looks as it did when you left. Closing, it still shows the app it had until it
  // is home. Arriving, it is drawn as it is, without the morph.
  const look = useLook(threadId)
  const drawer = useDrawer()
  const splash = useRef<HTMLElement>(null)
  // What is on the screen, for a message (ChatApp); `null` while no app is drawn.
  const screen = useRef<(() => Screen | null) | null>(null)
  const { phase, shown, folded, unfolding, island } = useIsland(look ?? (drawer.open ? DRAWER : null), splash)

  // Open pressed on a turn's line, or in a source's panel: once the island is open on what
  // it opened, the focus is on the app's name there, so a screen reader says the island and
  // its app once; closing the island from its button or Escape gives the focus back to the
  // control pressed (`shownFrom`; for a source's panel, the tag or marker that opened it).
  const shownFrom = useRef<HTMLElement | null>(null)
  const focusShown = useRef(false)
  useEffect(() => {
    if (phase === 'open' && focusShown.current) {
      focusShown.current = false
      handFocusTo(APP_SWITCHER_ID)
    }
    if (phase === 'closed') shownFrom.current = null
  }, [phase, shown])

  // The chat on the screen: a `show` for it, arriving live, is drawn in its island.
  useEffect(() => {
    looks.enter(threadId)
    return () => looks.leave(threadId)
  }, [looks, threadId])

  useEffect(() => {
    if (missing) navigate('/today', { replace: true })
  }, [missing, navigate])

  // A spoken answer plays only while its chat is on screen: leaving the chat stops it.
  useEffect(() => {
    voice.enter(threadId)
    return () => voice.leave(threadId, true)
  }, [voice, threadId])

  // The first meeting, just begun: by typing the field takes the focus; by voice the first
  // line is spoken and the microphone listens, once voice has loaded.
  const loaded = thread !== undefined
  const begun = opening?.threadId === threadId && loaded ? opening.by : null
  const { data: ability } = useQuery({ ...voiceQuery(api), enabled: !privateSession })
  const { data: settings } = useQuery({ ...settingsQuery(api), enabled: !privateSession })
  const listens = ability?.listen === true
  const voiceLoads = begun === 'talk' && ability?.state === 'loading'
  const says = ability?.speak === true && settings !== undefined && settings.spoken_replies !== 'never'
  const settled = ability !== undefined && settings !== undefined
  const started = useRef<typeof opening>(null)
  useEffect(() => {
    if (begun === null || started.current === opening || (begun === 'talk' && (voiceLoads || !settled))) return
    started.current = opening
    setOpening(null)
    if (begun === 'type') document.getElementById(MESSAGE_FIELD_ID)?.focus()
    else if (listens) {
      // The message box of the screen before turns the microphone off as it goes, just after
      // this: only then is it turned on here.
      queueMicrotask(async () => {
        if (handsFree.current() === 'off') await composer.current?.talk()
        if (says) voice.speakHello(threadId)
      })
    }
  }, [begun, opening, voiceLoads, settled, listens, says, setOpening, voice, threadId])

  const answering = entry ? !entry.turn.ended || entry.goesOn !== null : thread?.running === true

  // The first meeting's goodbye taken back takes the end back: the meeting is read again.
  const takenBack = entry !== undefined && entry.goesOn !== null && entry.turn.stopped === 'taken_back'
  useEffect(() => {
    if (takenBack) answerOver(queryClient, threadId)
  }, [takenBack, queryClient, threadId])

  // After the goodbye: `said` until nobody speaks any more. Then the microphone goes off, and
  // in a narrow window the paper comes `up` over the message box, until it is closed. All of
  // it is `past` once the person says more: the microphone is theirs.
  const [goodbye, setGoodbye] = useState<'none' | 'said' | 'up' | 'past'>('none')
  const over = paper?.over === true
  const next = !over ? 'none'
    : answering ? 'past'
    : goodbye === 'none' ? 'said'
    : goodbye === 'up' && (wide || paper.sheet) ? 'past'
    : goodbye
  if (next !== goodbye) setGoodbye(next)
  const paperUp = next === 'up'
  useLayoutEffect(() => {
    const box = scroller.current
    if (paperUp && box && following.current) box.scrollTop = box.scrollHeight
  }, [paperUp])

  // A turn already running when the chat opens (a reload, another tab) is joined: from
  // its recorded parts up to its last answered question, then its events from the first.
  useEffect(() => {
    if (!thread?.running || live.get(threadId)) return
    const last = thread.turns.at(-1)
    live.join(
      threadId,
      last ?? { user: '', user_attachments: [], parts: [], jobs: [], steps: [] },
      Math.max(thread.turns.length - 1, 0),
    )
  }, [thread, threadId, live])

  // New text scrolls into view unless the reader has scrolled up: then what they read stays
  // where it is when something above it grows (a row of what was noted, a picture). Most
  // browsers see to that themselves; the Mac app's does not.
  useEffect(() => {
    const box = scroller.current
    const content = column.current
    if (!box || !content) return
    const anchored = CSS.supports('overflow-anchor', 'auto')
    /** The first turn in sight, and how far it is from the top of the box. */
    let held: { turn: Element; at: number } | undefined
    const from = (turn: Element) => turn.getBoundingClientRect().top - box.getBoundingClientRect().top
    const hold = () => {
      const top = box.getBoundingClientRect().top
      const turn = [...content.children].find((each) => each.getBoundingClientRect().bottom > top)
      held = turn && { turn, at: from(turn) }
    }
    const follow = () => {
      if (following.current) box.scrollTop = box.scrollHeight
      else if (held?.turn.isConnected) box.scrollTop += from(held.turn) - held.at
      if (!anchored) hold()
    }
    const observer = new ResizeObserver(follow)
    observer.observe(content)
    if (!anchored) box.addEventListener('scroll', hold, { passive: true })
    follow()
    return () => {
      observer.disconnect()
      box.removeEventListener('scroll', hold)
    }
  }, [loaded])

  if (missing) return null

  // Only retry reading this chat. When a refresh fails, keep the transcript and
  // composer mounted so the message being written survives.
  const readError = error && (
    <div className="flex flex-wrap items-center justify-center gap-x-3.5 px-side text-meta text-ink-muted">
      <span role="status">{thread ? "Couldn't refresh this chat." : "Couldn't open this chat."}</span>
      <button
        type="button"
        disabled={isFetching}
        onClick={() => void refetch()}
        className="min-h-11 cursor-pointer font-semibold text-ink underline underline-offset-[0.1875rem] disabled:cursor-wait"
      >
        {isFetching ? 'Trying again…' : 'Try again'}
      </button>
    </div>
  )
  if (!thread) {
    return (
      <div className="flex flex-1 items-center justify-center">
        <Splash ref={splash} away={false} working={false} fieldId={MESSAGE_FIELD_ID} privateChat={!!privateSession} />
        {readError ?? <p role="status" className="text-meta text-ink-muted">Opening chat…</p>}
      </div>
    )
  }

  const recorded = entry ? thread.turns.slice(0, entry.base) : thread.turns
  // While the person goes on with their message, nothing of its answer is drawn, and none is on its way.
  const goesOn = !!entry && entry.goesOn !== null
  const running = entry ? !entry.turn.ended && !goesOn : thread.running
  // Being saved to memory (or deleted, from another window): the backend refuses a message
  // until that ends.
  const saving = latest?.memory === 'saving' || latest?.deleting === true

  // Each turn's parts as drawn: a question left behind by a message reads as left, one a
  // later question corrects as replaced. The last turn drawn is the live one, if any.
  const replaced = replacedIds([
    ...recorded.map((turn) => turn.parts),
    ...(entry && !goesOn ? [entry.turn.parts] : []),
  ])
  const drawn = recorded.map((turn, index) =>
    shownParts(turn.parts, !entry && index === recorded.length - 1, replaced),
  )
  const liveParts = entry && !goesOn ? shownParts(entry.turn.parts, true, replaced) : []
  const asked = waitingDecision(entry ? liveParts : (drawn.at(-1) ?? []))
  const asking = asked !== undefined

  function retry(turn: Recorded) {
    void send(turn.user, {
      attachments: turn.user_attachments,
      voiceInput: turn.voice_input === true,
      pasted: turn.pasted,
      ...pictureIntent(turn),
    }, 'resume')
  }

  /** What a message says is on the screen as it is sent: the app open and its rows in sight. */
  const onScreenNow = () => looks.get(threadId) === null ? null : (screen.current?.() ?? null)

  async function send(text: string, options?: MessageOptions, mode?: 'resume'): Promise<boolean> {
    following.current = true
    setPressed(null)
    const onScreen = onScreenNow()
    // Splash is away rendering media, or messages wait already: this one waits after them.
    if (messagesWait.waits) {
      waiting.add(threadId, text, { ...options, screen: onScreen })
      return true
    }
    const result = await live.send(threadId, text, thread?.turns.length ?? 0, {
      ...replyVoice(threadId, options?.voiceInput === true, mode),
      attachments: options?.attachments,
      pasted: options?.pasted,
      ...pictureIntent(options),
      screen: onScreen,
      open: options?.open,
    })
    if (result === 'away') {
      waiting.add(threadId, text, { ...options, screen: onScreen })
      refusedAsAway(queryClient, api, waiting)
      return true
    }
    if (result === 'missing') navigate('/today', { replace: true })
    if (result === 'busy') {
      // Another turn runs here: reading the chat again joins it.
      void queryClient.invalidateQueries({ queryKey: threadQuery(api, threadId).queryKey })
    }
    return result !== 'busy'
  }

  /** A control of a turn pressed (`opener`): `look` opens in this chat's island. */
  const openLook = (look: Look, opener: HTMLElement) => {
    shownFrom.current = opener
    focusShown.current = true
    looks.set(threadId, look)
  }

  /** Open pressed on a turn's line: the list or the item the assistant showed opens in this chat's island. */
  const showList = (show: ShownList, opener: HTMLElement) => openLook(lookOfShow(show), opener)

  /**
   * A tag or a marker of the answer of the turn at `turn` pressed: its source's panel opens,
   * in place of any other; pressed again while it is open, the panel closes.
   */
  const sourceOf =
    (turn: number, sources: readonly Source[]) =>
    (source: Source, opener: HTMLElement) => {
      if (opened?.turn === turn && opened.source.n === source.n) {
        setOpened(null)
        return
      }
      setOpened({ turn, source, label: sourceLabel(source, displayNumbers(sources).get(source.n)), opener })
    }
  /** The model's number of the source whose panel is open, for the answer of the turn at `turn`. */
  const pressedAt = (turn: number) => (opened?.turn === turn ? opened.source.n : null)

  const answer: AnswerCard = (turn, base, requestId, choice, spoken) => {
    following.current = true
    setPressed(spoken === undefined ? requestId : null)
    // A decision continues the original turn, even after navigating away or reloading. In
    // words, it is answered as they were given: aloud when they were said.
    const continuation = replyVoice(threadId, spoken ?? turn.voice_input === true, 'resume')
    void live.answer(threadId, requestId, choice, base, turn, continuation).then((result) => {
      if (result === 'missing') navigate('/today', { replace: true })
      // Splash is away making a video: the card stays as it was, to be answered once it is back.
      if (result === 'away') refusedAsAway(queryClient, api, waiting)
      if (result === 'busy') {
        // A turn runs here: the card stays as it was, the line under the field says so, and
        // reading the chat again joins that turn.
        composer.current?.showBusy()
        void queryClient.invalidateQueries({ queryKey: threadQuery(api, threadId).queryKey })
      }
    })
  }

  const askedIn = entry ? entry.turn : recorded.at(-1)
  const card: WaitingCard | undefined = asked && askedIn ? {
    decision: asked,
    answer: (choice, spoken) =>
      answer(askedIn, entry ? entry.base : recorded.length - 1, asked.request_id, choice, spoken),
    again: () => voice.askAgain(threadId, asked.request_id),
  } : undefined

  function endTalk() {
    handsFree.stop()
    setGoodbye(wide || paper?.sheet ? 'past' : 'up')
  }

  return (
    <>
      <Splash ref={splash} away={phase !== 'closed'} working={running} fieldId={MESSAGE_FIELD_ID} privateChat={!!privateSession} />
      {readError}
      <p aria-live="polite" className="sr-only">{onPaper ? '' : newlyNoted.said}</p>
      <div aria-live="polite" className="sr-only"><span key={arrivedChanges.id}>{arrivedChanges.said}</span></div>
      <div
        ref={scroller}
        onScroll={(event) => {
          const box = event.currentTarget
          following.current =
            box.scrollHeight - box.scrollTop - box.clientHeight < FOLLOW_SLACK_PX
        }}
        // `relative`: the labels for screen readers inside are placed out of the flow; held
        // here, they scroll with the conversation instead of making the page itself taller.
        className="fade-top relative flex min-h-0 flex-1 flex-col overflow-y-auto px-side"
      >
        {/* The newest reply stays just above the composer. */}
        {privateSession && !entry && !recorded.length && (
          <div className="mx-auto mt-auto flex w-full max-w-sm flex-col items-center gap-2.5 px-2 py-5 text-center">
            <h1 className="font-display text-panel-title text-ink">What’s on your mind?</h1>
            <p className="text-message font-medium text-ink">No chat history or new memories</p>
            <p className="text-meta text-ink-muted">Private chat ends when you leave or after 30 minutes of inactivity.</p>
            <p className="text-meta text-ink-muted">Downloads and actions you approve can leave records outside this chat.</p>
          </div>
        )}
        <div
          ref={column}
          className="mx-auto mt-auto flex w-full max-w-column flex-col gap-turn pt-4 pb-5 wide:pt-6"
        >
          <PictureActions value={{
            home: splash,
            turns: thread?.turns ?? [],
            edit: attachment => composer.current?.choosePicture(attachment, 'edit'),
            animate: features?.video?.installed
              ? attachment => composer.current?.choosePicture(attachment, 'animate')
              : undefined,
          }}>
          {thread.hello && (
            <div className="reply flex max-w-measure flex-col gap-beat">
              <Markdown text={thread.hello} />
            </div>
          )}
          {recorded.map((turn, index) => {
            const last = !entry && index === recorded.length - 1
            return (
              <TurnView key={turn.turn_id}>
                <UserMessage threadId={threadId} text={turn.user} attachments={turn.user_attachments} recorded />
                <Answer
                  threadId={threadId}
                  attachments={turn.reply_attachments}
                  parts={drawn[index]}
                  jobs={turn.jobs}
                  steps={turn.steps}
                  sources={turn.sources}
                  ending={endingFor(turn.stopped, turn.ending)}
                  onRetry={last && !running ? () => retry(turn) : undefined}
                  finished
                  onAnswer={
                    last ? (requestId, choice) => answer(turn, index, requestId, choice) : undefined
                  }
                  pressed={pressed}
                  undoing={undoing}
                  onShow={privateSession ? undefined : showList}
                  pressedSource={pressedAt(index)}
                  onSource={sourceOf(index, turn.sources)}
                  noted={!onPaper && turn.noted && (
                    <NotedRow
                      threadId={threadId}
                      turnId={turn.turn_id}
                      noted={turn.noted}
                      arriving={newlyNoted.arrived.has(turn.turn_id)}
                    />
                  )}
                />
              </TurnView>
            )
          })}
          {entry && (
            <LiveTurnView
              key={entry.place}
              threadId={threadId}
              entry={entry}
              parts={liveParts}
              onRetry={() => retry(entry.turn)}
              onAnswer={(requestId, choice) => answer(entry.turn, entry.base, requestId, choice)}
              pressed={pressed}
              undoing={undoing}
              onShow={privateSession ? undefined : showList}
              pressedSource={pressedAt(entry.base)}
              onSource={sourceOf(entry.base, entry.turn.sources)}
            />
          )}
          </PictureActions>
        </div>
      </div>

      <div className="composer-dock">
        <div className="mx-auto w-full max-w-column">
          {paperUp && paper && <AboutYou paper={paper} as="card" onClose={() => setGoodbye('past')} />}
          <WaitingStack threadId={threadId} kind={messagesWait.kind} />
          {privateSession && <PrivateTools session={privateSession} running={running} />}
          <Composer
            ref={composer}
            card={card}
            privateShortcuts={!!privateSession && !asking && recorded.length > 0 && !messagesWait.waits}
            running={running}
            saving={saving}
            placeholder={messagesWait.placeholder ?? (asking ? 'Or say what to change' : privateSession ? 'Message privately' : undefined)}
            chat={() => Promise.resolve(threadId)}
            onSend={send}
            onStop={() => void live.stop(threadId)}
            loading={voiceLoads}
            onTyping={begun === null ? undefined : () => setOpening(null)}
            onSaying={privateSession ? undefined
              : words => api.ahead(threadId, words, onScreenNow())}
            onQuiet={goodbye === 'said' && !asking ? endTalk : undefined}
          />
        </div>
      </div>

      <SourcePanel
        opened={opened}
        wide={wide}
        slot={sourceSlot}
        onClose={() => setOpened(null)}
        onOpenLook={privateSession ? undefined : openLook}
      />

      {phase !== 'closed' && shown !== null && (
        <Island
          ref={island}
          phase={phase}
          unfolding={unfolding}
          folded={folded}
          drawer={shown.app === 'drawer' || (drawer.open && phase === 'open')}
          label={shown.app === 'drawer' ? 'Apps' : appName(shown.app)}
          fits={fitsContent(shown.app)}
          asked={asked?.request_id}
          chat={scroller}
        >
          {shown.app === 'drawer' ? <DrawerIsland island={island} phase={phase} /> : <ChatApp
            place={threadId}
            threadId={threadId}
            look={shown}
            island={island}
            phase={phase}
            screenRef={screen}
            opener={shownFrom}
          />}
        </Island>
      )}
    </>
  )
}

/**
 * One turn: your message and its answer. Hovering it, or focus inside it, shows its copy
 * button. A press on it keeps an open island open (`TRANSCRIPT`).
 */
function TurnView({ children }: { children: ReactNode }) {
  return (
    <div className="turn flex flex-col gap-reply" {...{ [TRANSCRIPT]: '' }}>
      {children}
    </div>
  )
}

function LiveTurnView({
  threadId,
  entry,
  parts,
  onRetry,
  onAnswer,
  pressed,
  undoing,
  onShow,
  pressedSource,
  onSource,
}: {
  threadId: string
  entry: LiveEntry
  /** The live turn's parts as drawn. */
  parts: Part[]
  onRetry: () => void
  onAnswer: (requestId: string, answer: 'yes' | 'no') => void
  pressed: string | null
  undoing: Undoing
  onShow?: (show: ShownList, opener: HTMLElement) => void
  pressedSource: number | null
  onSource: OpenSource
}) {
  const { api } = useServices()
  const moment = momentOf(entry.turn)
  const waiting = moment.kind === 'waiting'
  // Asked only while nothing has come back; dropped with this turn, so the next turn
  // never shows an old answer.
  const { data: status } = useQuery({
    ...statusQuery(api),
    enabled: waiting,
    refetchInterval: waiting ? 1500 : false,
    gcTime: 0,
  })

  const working =
    moment.kind === 'working' || moment.kind === 'doing'
      ? moment.label
      : waiting
        ? status?.model === 'waking'
          ? WAKING
          : null
        : undefined

  return (
    <TurnView>
      {/* A message just sent rises in; one read back with the chat (a join, an answer) is
          drawn at once. */}
      <UserMessage
        threadId={threadId}
        text={entry.goesOn ?? entry.turn.user}
        attachments={entry.turn.user_attachments}
        arriving={entry.seeded === 0}
      />
      {entry.goesOn === null && <Answer
        threadId={threadId}
        attachments={[]}
        parts={parts}
        jobs={entry.turn.jobs}
        jobsArrivedFrom={entry.seededJobs}
        steps={entry.turn.steps}
        sources={entry.turn.sources}
        live
        working={working}
        ending={entry.turn.ended ? endingFor(entry.turn.stopped, entry.turn.ending) : null}
        onRetry={onRetry}
        finished={entry.turn.ended}
        arrivedFrom={entry.seeded}
        answering={entry.answered}
        onAnswer={onAnswer}
        pressed={pressed}
        undoing={undoing}
        onShow={onShow}
        pressedSource={pressedSource}
        onSource={onSource}
      />}
    </TurnView>
  )
}
