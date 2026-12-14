import type { ReactNode } from 'react'
import { dayLine, dueDay, hasDay, moreLine, type Day, type DayPart } from '../core/day'
import { carriesDay, chatTitle } from '../core/time'
import type { WaitingQuestion } from '../core/types'

/** A row of the day: a 2.75rem target whose text keeps the column's left edge, its press shown on paper. */
const ROW =
  'col-span-2 -mx-3 grid min-h-11 cursor-pointer grid-cols-subgrid items-baseline gap-x-4 rounded-row px-3 py-2.5 text-left text-row leading-[1.45] pointer-fine:hover:bg-paper'

/**
 * The person's day under the greeting, made by code from their own items, on the page
 * itself with no cards: the line under the greeting, then **Today** (today's events, each
 * its time and title, and where when it says), **Reminders due** (each with its day:
 * "today", "yesterday", "Dec 9") and **Waiting for your yes** (each question with its
 * chat's name). A part with no rows is left out, and with none at all nothing is drawn. A
 * part shows at most five rows, then "and N more". A row of Today or Reminders due, and
 * its "and N more", opens that app in the screen's island (`onOpen`); a question opens its
 * chat (`onChat`), where it is answered. Today and Reminders due sit side by side in a wide
 * window, one under the other in a narrow one.
 */
export function DayView({
  day,
  now,
  onOpen,
  onChat,
}: {
  day: Day
  now: Date
  onOpen: (app: 'calendar' | 'reminders') => void
  onChat: (question: WaitingQuestion) => void
}) {
  if (!hasDay(day)) return null
  const { events, reminders, waiting } = day
  return (
    <div className="flex flex-col gap-7">
      {/* Close under the greeting, as its own line. */}
      <p className="-mt-3.5 text-body text-ink-muted">{dayLine(now)}</p>
      {(events.rows.length > 0 || reminders.rows.length > 0) && (
        <div className="grid grid-cols-1 gap-x-10 gap-y-7 wide:grid-cols-2">
          {events.rows.length > 0 && (
            <DayPartView title="Today" part={events} onMore={() => onOpen('calendar')}>
              {events.rows.map((event) => (
                <li key={event.ref.id} className="col-span-2 grid grid-cols-subgrid">
                  <button type="button" onClick={() => onOpen('calendar')} className={`${ROW} text-ink`}>
                    {/* Its times before it; an event that ends on another day has its days
                        too, too long for the column: they go under it. */}
                    {carriesDay(event.when) ? (
                      <span className="col-span-2 min-w-0 break-words">
                        {event.title}
                        {event.where && <span className="text-ink-muted"> · {event.where}</span>}
                        <span className="block text-meta text-ink-muted">{event.when}</span>
                      </span>
                    ) : (
                      <>
                        <span className="text-meta whitespace-nowrap text-ink-muted tabular-nums">{event.when}</span>
                        <span className="min-w-0 break-words">
                          {event.title}
                          {event.where && <span className="text-ink-muted"> · {event.where}</span>}
                        </span>
                      </>
                    )}
                  </button>
                </li>
              ))}
            </DayPartView>
          )}
          {reminders.rows.length > 0 && (
            <DayPartView title="Reminders due" part={reminders} onMore={() => onOpen('reminders')}>
              {reminders.rows.map((reminder) => {
                const due = dueDay(reminder.date, now)
                return (
                  <li key={reminder.ref.id} className="col-span-2 grid grid-cols-subgrid">
                    <button type="button" onClick={() => onOpen('reminders')} className={`${ROW} text-ink`}>
                      <span className="col-span-2 min-w-0 break-words">
                        {reminder.text}
                        {due && <span className="text-ink-muted"> · {due}</span>}
                      </span>
                    </button>
                  </li>
                )
              })}
            </DayPartView>
          )}
        </div>
      )}
      {waiting.rows.length > 0 && (
        <DayPartView title="Waiting for your yes" part={waiting} onMore={null}>
          {waiting.rows.map((question) => (
            <li key={`${question.thread_id}:${question.request_id}`} className="col-span-2 grid grid-cols-subgrid">
              <button type="button" onClick={() => onChat(question)} className={`${ROW} text-ink`}>
                <span className="col-span-2 min-w-0 break-words">
                  {question.title || 'A question'}
                  <span className="text-ink-muted"> · {chatTitle(question.thread_title)}</span>
                </span>
              </button>
            </li>
          ))}
        </DayPartView>
      )}
    </div>
  )
}

/**
 * One part of the day: its heading over a hairline, its rows, and "and N more" when it
 * holds more: a row that opens its app (`onMore`), or plain words where there is none.
 */
function DayPartView({
  title,
  part,
  onMore,
  children,
}: {
  title: string
  part: DayPart<unknown>
  onMore: (() => void) | null
  children: ReactNode
}) {
  return (
    <section className="flex min-w-0 flex-col border-t border-rule pt-3">
      <h2 className="pb-1 text-label text-ink-muted">{title}</h2>
      {/* One grid for the rows, so the times of Today line up whatever their length. */}
      <ul className="grid grid-cols-[auto_minmax(0,1fr)]">
        {children}
        {part.more > 0 && (
          <li className="col-span-2 grid grid-cols-subgrid">
            {onMore ? (
              <button type="button" onClick={onMore} className={`${ROW} text-ink-muted`}>
                <span className="col-span-2">{moreLine(part)}</span>
              </button>
            ) : (
              <span className="col-span-2 py-2.5 text-row text-ink-muted">{moreLine(part)}</span>
            )}
          </li>
        )}
      </ul>
    </section>
  )
}
