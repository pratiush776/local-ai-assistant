import { useId, useSyncExternalStore } from 'react'
import { useServices } from '../services'
import type { Job } from '../core/types'
import { MESSAGE_FIELD_ID } from './Composer'
import { CloseIcon } from './Icons'

/** A waiting message's one line: its text, or its pictures when it has none. */
function lineOf(text: string, pictures: number): string {
  if (text.trim() !== '') return text
  return pictures === 1 ? '1 picture' : `${pictures} pictures`
}

/**
 * The messages of this chat sent while Splash is away rendering media, above the message
 * box: a paper box with a hairline edge, a heading, and one row per message, its text on one
 * line, with an × that takes it out of the line (the focus then goes to the next ×, or to
 * the message field when none is left). Nothing is drawn while none waits.
 */
export function WaitingStack({ threadId, kind }: { threadId: string; kind?: Job['kind'] }) {
  const { waiting } = useServices()
  const headId = useId()
  const all = useSyncExternalStore(waiting.subscribe, waiting.all)
  const mine = all.filter((message) => message.threadId === threadId)
  if (mine.length === 0) return null
  const when = kind ? `when the ${kind} is done` : 'when Splash is ready'
  const heading = mine.length === 1 ? `Sent ${when}` : `${mine.length} messages, sent ${when}`

  function remove(key: number, index: number) {
    waiting.remove(key)
    const buttons = document.querySelectorAll<HTMLButtonElement>(`[data-waiting="${headId}"] button`)
    const next = buttons[index + 1] ?? buttons[index - 1]
    if (next) next.focus()
    else document.getElementById(MESSAGE_FIELD_ID)?.focus()
  }

  return (
    <section
      aria-labelledby={headId}
      data-waiting={headId}
      className="mb-3 flex max-h-[25dvh] flex-col overflow-y-auto rounded-card border border-rule bg-paper py-1 pr-1 pl-4"
    >
      <h2 id={headId} className="pt-2 text-meta text-ink-muted">
        {heading}
      </h2>
      <ul className="flex flex-col">
        {mine.map((message, index) => {
          const line = lineOf(message.text, message.attachments.length)
          return (
            <li
              key={message.key}
              className="flex min-h-11 items-center gap-1 transition-opacity duration-(--motion-fast) ease-out starting:opacity-0"
            >
              <p className="min-w-0 flex-1 truncate text-row font-normal text-ink">{line}</p>
              <button
                type="button"
                aria-label={`Remove: ${line}`}
                onClick={() => remove(message.key, index)}
                className="grid size-11 shrink-0 cursor-pointer place-items-center rounded-full text-ink-muted"
              >
                <CloseIcon />
              </button>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
