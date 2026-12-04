import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams } from 'react-router'
import { Answer } from '../components/Answer'
import { Composer, type ComposerHandle } from '../components/Composer'
import { UserMessage } from '../components/UserMessage'
import { ApiError } from '../core/api'
import { replacedIds, shownParts, waitingDecision } from '../core/decisions'
import { endingFor } from '../core/endings'
import type { LiveEntry } from '../core/live'
import { momentOf } from '../core/turn'
import type { Part } from '../core/types'
import { statusQuery, threadQuery, useLatestThread, useLiveTurn, useServices } from '../services'

const WAKING = 'Waking up. The first message takes a few seconds.'

/** Within this distance of the bottom, the reader is following the newest text. */
const FOLLOW_SLACK_PX = 48

/** `/c/:threadId`: one chat. */
export function Conversation() {
  const { threadId = '' } = useParams()
  return <ConversationView key={threadId} threadId={threadId} />
}

/** Answers a question of the turn it sits in: that turn, and how many turns come before it. */
type AnswerCard = (
  turn: { user: string; parts: Part[] },
  base: number,
  requestId: string,
  answer: 'yes' | 'no',
) => void

function ConversationView({ threadId }: { threadId: string }) {
  const { api, live } = useServices()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { data: thread, error } = useQuery(threadQuery(api, threadId))
  const { latest } = useLatestThread(threadId)
  const entry = useLiveTurn(threadId)
  const scroller = useRef<HTMLDivElement>(null)
  const column = useRef<HTMLDivElement>(null)
  const composer = useRef<ComposerHandle>(null)
  const following = useRef(true)
  // The question last answered by a press here: the focus stays at its place, through the
  // redraws of its turn, until a message is sent.
  const [pressed, setPressed] = useState<string | null>(null)


  useEffect(() => {
    if (error instanceof ApiError && error.status === 404) navigate('/', { replace: true })
  }, [error, navigate])

  // A turn already running when the chat opens (a reload, another tab) is joined: from
  // its recorded parts up to its last answered question, then its events from the first.
  useEffect(() => {
    if (!thread?.running || live.get(threadId)) return
    const last = thread.turns.at(-1)
    live.join(threadId, last ?? { user: '', parts: [] }, Math.max(thread.turns.length - 1, 0))
  }, [thread, threadId, live])

  // New text scrolls into view unless the reader has scrolled up.
  const loaded = thread !== undefined
  useEffect(() => {
    const box = scroller.current
    const content = column.current
    if (!box || !content) return
    const follow = () => {
      if (following.current) box.scrollTop = box.scrollHeight
    }
    const observer = new ResizeObserver(follow)
    observer.observe(content)
    follow()
    return () => observer.disconnect()
  }, [loaded])

  if (!thread) return null

  const recorded = entry ? thread.turns.slice(0, entry.base) : thread.turns
  const running = entry ? !entry.turn.ended : thread.running
  // Being saved to memory (or deleted, from another window): the backend refuses a message
  // until that ends.
  const saving = latest?.memory === 'saving' || latest?.deleting === true

  // Each turn's parts as drawn: a question left behind by a message reads as left, one a
  // later question corrects as replaced. The last turn drawn is the live one, if any.
  const replaced = replacedIds([
    ...recorded.map((turn) => turn.parts),
    ...(entry ? [entry.turn.parts] : []),
  ])
  const drawn = recorded.map((turn, index) =>
    shownParts(turn.parts, !entry && index === recorded.length - 1, replaced),
  )
  const liveParts = entry ? shownParts(entry.turn.parts, true, replaced) : []
  const asking = waitingDecision(entry ? liveParts : (drawn.at(-1) ?? [])) !== undefined

  async function send(text: string): Promise<boolean> {
    following.current = true
    setPressed(null)
    const result = await live.send(threadId, text, thread?.turns.length ?? 0)
    if (result === 'missing') navigate('/', { replace: true })
    if (result === 'busy') {
      // Another turn runs here: reading the chat again joins it.
      void queryClient.invalidateQueries({ queryKey: threadQuery(api, threadId).queryKey })
    }
    return result !== 'busy'
  }

  const answer: AnswerCard = (turn, base, requestId, choice) => {
    following.current = true
    setPressed(requestId)
    void live.answer(threadId, requestId, choice, base, turn).then((result) => {
      if (result === 'missing') navigate('/', { replace: true })
      if (result === 'busy') {
        // A turn runs here: the card stays as it was, the line under the field says so, and
        // reading the chat again joins that turn.
        composer.current?.showBusy()
        void queryClient.invalidateQueries({ queryKey: threadQuery(api, threadId).queryKey })
      }
    })
  }

  return (
    <>
      <div
        ref={scroller}
        onScroll={(event) => {
          const box = event.currentTarget
          following.current =
            box.scrollHeight - box.scrollTop - box.clientHeight < FOLLOW_SLACK_PX
        }}
        // `relative`: the labels for screen readers inside are placed out of the flow; held
        // here, they scroll with the conversation instead of making the page itself taller.
        className="fade-top relative min-h-0 flex-1 overflow-y-auto px-side"
      >
        <div
          ref={column}
          className="mx-auto flex w-full max-w-column flex-col gap-5 pt-4 pb-2 wide:gap-5.5 wide:py-6"
        >
          {recorded.map((turn, index) => {
            const last = !entry && index === recorded.length - 1
            return (
              <TurnView key={turn.turn_id}>
                <UserMessage text={turn.user} />
                <Answer
                  parts={drawn[index]}
                  ending={endingFor(turn.stopped)}
                  onRetry={last && !running ? () => void send(turn.user) : undefined}
                  finished
                  onAnswer={
                    last ? (requestId, choice) => answer(turn, index, requestId, choice) : undefined
                  }
                  pressed={pressed}
                />
              </TurnView>
            )
          })}
          {entry && (
            <LiveTurnView
              key={entry.key}
              entry={entry}
              parts={liveParts}
              onRetry={() => void send(entry.turn.user)}
              onAnswer={(requestId, choice) => answer(entry.turn, entry.base, requestId, choice)}
              pressed={pressed}
            />
          )}
        </div>
      </div>

      <div className="mt-2 mb-4 px-side wide:mb-3">
        <div className="mx-auto w-full max-w-column">
          <Composer
            ref={composer}
            running={running}
            saving={saving}
            placeholder={asking ? 'Or say what to change' : undefined}
            onSend={send}
            onStop={() => void live.stop(threadId)}
          />
        </div>
      </div>
    </>
  )
}

/** One turn: your message and its answer. Hovering it, or focus inside it, shows its copy button. */
function TurnView({ children }: { children: ReactNode }) {
  return <div className="turn flex flex-col gap-5 wide:gap-5.5">{children}</div>
}

function LiveTurnView({
  entry,
  parts,
  onRetry,
  onAnswer,
  pressed,
}: {
  entry: LiveEntry
  /** The live turn's parts as drawn. */
  parts: Part[]
  onRetry: () => void
  onAnswer: (requestId: string, answer: 'yes' | 'no') => void
  pressed: string | null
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
      <UserMessage text={entry.turn.user} arriving={entry.seeded === 0} />
      <Answer
        parts={parts}
        live
        working={working}
        ending={entry.turn.ended ? endingFor(entry.turn.stopped) : null}
        onRetry={onRetry}
        finished={entry.turn.ended}
        arrivedFrom={entry.seeded}
        answering={entry.answered}
        onAnswer={onAnswer}
        pressed={pressed}
      />
    </TurnView>
  )
}
