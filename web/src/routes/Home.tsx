import { useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, Navigate, useParams } from 'react-router'
import { DayIsland } from '../components/DayIsland'
import { FirstMessage } from '../components/FirstMessage'
import { RowChevronIcon } from '../components/Icons'
import { useChatGroups } from '../components/useChatGroups'
import { chatTitle, PERIOD_LABELS, type ChatPeriod } from '../core/time'
import type { Screen, ThreadSummary } from '../core/types'
import { useServices, waitingQuery } from '../services'
import { Today } from './Today'

/** The same draft, uploads and app context stay in place while browsing summaries. */
export function Home() {
  const { period } = useParams()
  const screen = useRef<(() => Screen | null) | null>(null)
  if (period && (!Object.hasOwn(PERIOD_LABELS, period) || period === 'today')) {
    return <Navigate to="/today" replace />
  }
  return (
    <>
      {period ? (
        <DayIsland screenRef={screen} receipt={null} disabled={false} change={() => {}}>
          <History key={period} period={period as ChatPeriod} />
        </DayIsland>
      ) : (
        <Today screen={screen} />
      )}
      <FirstMessage screen={screen} />
    </>
  )
}

const date = new Intl.DateTimeFormat(undefined, { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' })
const time = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' })

/** A recap uses the titles already written for the sidebar. Opening a period
 * never loads all of its transcripts or starts a model turn. */
function History({ period }: { period: ChatPeriod }) {
  const { groups, isPending, isError } = useChatGroups()
  const { api } = useServices()
  const waiting = useQuery(waitingQuery(api))
  const questions = new Map(waiting.isSuccess ? waiting.data.map(q => [q.thread_id, q.title]) : [])
  const threads = groups.find(group => group.period === period)?.threads ?? []
  const days = new Map<string, ThreadSummary[]>()
  let saved = 0
  for (const thread of threads) {
    const day = date.format(new Date(thread.last_message_at))
    if (!days.has(day)) days.set(day, [])
    days.get(day)!.push(thread)
    if (thread.memory === 'saved') saved++
  }

  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-side">
      <div className="mx-auto w-full max-w-column pt-5 pb-8 wrap-anywhere wide:pt-8">
        <h1 className="font-display text-display">{PERIOD_LABELS[period]}</h1>
        {isPending ? (
          <p role="status" className="mt-2 text-ink-muted">Opening conversations…</p>
        ) : isError ? (
          <p role="status" className="mt-2 text-ink-muted">Couldn’t refresh these conversations.</p>
        ) : threads.length === 0 ? (
          <p className="mt-2 text-ink-muted">No conversations in this period.</p>
        ) : (
          <p className="mt-2 text-message text-ink-muted">
            {threads.length} {threads.length === 1 ? 'conversation' : 'conversations'}
            {days.size > 1 && ' across ' + days.size + ' days'}
            {saved > 0 && ' · ' + saved + ' saved to memory'}
          </p>
        )}
        {[...days].map(([day, rows]) => (
          <section key={day} className="mt-8">
            <h2 className="mb-2 font-display text-title">{day}</h2>
            <ul className="divide-y divide-rule">
              {rows.map(thread => {
                const busy = thread.deleting || thread.memory === 'saving'
                const question = questions.get(thread.thread_id)
                const content = <>
                  <time dateTime={thread.last_message_at} className="w-18 shrink-0 text-row text-ink-muted tabular-nums">
                    {time.format(new Date(thread.last_message_at))}
                  </time>
                  <span className="min-w-0 flex-1 font-medium">
                    {chatTitle(thread.title)}
                    {question && <span className="mt-1 block text-row text-ink-muted">Waiting for you · {question}</span>}
                  </span>
                  {busy ? <span className="text-row text-ink-muted">{thread.deleting ? 'Deleting…' : 'Saving…'}</span>
                    : <RowChevronIcon />}
                </>
                const row = 'flex min-h-12 items-center gap-3 rounded-row py-3 pe-2 text-message'
                return (
                  <li key={thread.thread_id}>
                    {busy ? <span className={row} aria-disabled="true">{content}</span> : (
                      <Link className={row + ' hover:text-ink-muted'} to={'/c/' + encodeURIComponent(thread.thread_id)}>
                        {content}
                      </Link>
                    )}
                  </li>
                )
              })}
            </ul>
          </section>
        ))}
      </div>
    </div>
  )
}
