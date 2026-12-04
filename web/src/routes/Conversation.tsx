import { useEffect, useRef, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams } from 'react-router'
import { Answer } from '../components/Answer'
import { Composer } from '../components/Composer'
import { UserMessage } from '../components/UserMessage'
import { ApiError } from '../core/api'
import { endingFor } from '../core/endings'
import type { LiveEntry } from '../core/live'
import { momentOf } from '../core/turn'
import { statusQuery, threadQuery, useLatestThread, useLiveTurn, useServices } from '../services'

const WAKING = 'Waking up. The first message takes a few seconds.'

/** Within this distance of the bottom, the reader is following the newest text. */
const FOLLOW_SLACK_PX = 48

/** `/c/:threadId`: one chat. */
export function Conversation() {
  const { threadId = '' } = useParams()
  return <ConversationView key={threadId} threadId={threadId} />
}

function ConversationView({ threadId }: { threadId: string }) {
  const { api, live } = useServices()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { data: thread, error } = useQuery(threadQuery(api, threadId))
  const { latest } = useLatestThread(threadId)
  const entry = useLiveTurn(threadId)
  const scroller = useRef<HTMLDivElement>(null)
  const column = useRef<HTMLDivElement>(null)
  const following = useRef(true)


  useEffect(() => {
    if (error instanceof ApiError && error.status === 404) navigate('/', { replace: true })
  }, [error, navigate])

  // A turn already running when the chat opens (a reload, another tab) is joined from
  // its first event and drawn live.
  useEffect(() => {
    if (!thread?.running || live.get(threadId)) return
    const last = thread.turns.at(-1)
    live.join(threadId, last?.user ?? '', Math.max(thread.turns.length - 1, 0))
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

  async function send(text: string): Promise<boolean> {
    following.current = true
    const result = await live.send(threadId, text, thread?.turns.length ?? 0)
    if (result === 'missing') navigate('/', { replace: true })
    if (result === 'busy') {
      // Another turn runs here: reading the chat again joins it.
      void queryClient.invalidateQueries({ queryKey: threadQuery(api, threadId).queryKey })
    }
    return result !== 'busy'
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
                  text={turn.answer}
                  ending={endingFor(turn.stopped)}
                  onRetry={last && !running ? () => void send(turn.user) : undefined}
                  finished
                />
              </TurnView>
            )
          })}
          {entry && (
            <LiveTurnView key={entry.key} entry={entry} onRetry={() => void send(entry.turn.user)} />
          )}
        </div>
      </div>

      <div className="mt-2 mb-4 px-side wide:mb-3">
        <div className="mx-auto w-full max-w-column">
          <Composer
            running={running}
            saving={saving}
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

function LiveTurnView({ entry, onRetry }: { entry: LiveEntry; onRetry: () => void }) {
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
    moment.kind === 'working'
      ? moment.label
      : waiting
        ? status?.model === 'waking'
          ? WAKING
          : null
        : undefined

  return (
    <TurnView>
      {/* The live turn's message rises in; recorded ones are drawn at once. */}
      <UserMessage text={entry.turn.user} arriving />
      <Answer
        text={entry.turn.text}
        live
        working={working}
        ending={entry.turn.ended ? endingFor(entry.turn.stopped) : null}
        onRetry={onRetry}
        finished={entry.turn.ended}
      />
    </TurnView>
  )
}
