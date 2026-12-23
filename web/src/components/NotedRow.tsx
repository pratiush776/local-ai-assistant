import { useState, type MouseEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { notedLine } from '../core/noted'
import type { Noted } from '../core/types'
import { threadQuery, useServices } from '../services'
import { handFocusTo } from '../theme/panel'
import { MESSAGE_FIELD_ID } from './Composer'
import { refreshOwner } from './useNotes'

/**
 * What a message changed in the notes about the person, one quiet row under its answer, with
 * Undo. Pressed, the row leaves at once; when it could not be undone it comes back and says so.
 */
export function NotedRow({ threadId, turnId, noted, arriving }: {
  threadId: string
  turnId: string
  noted: Noted
  /** It came while the chat was on the screen: it fades in. */
  arriving: boolean
}) {
  const { api } = useServices()
  const client = useQueryClient()
  // What Undo was pressed on: out of sight until the chat, read again, says otherwise.
  const [undone, setUndone] = useState<Noted | null>(null)
  const [failed, setFailed] = useState(false)
  if (undone === noted) return null
  const line = notedLine(noted)

  async function undo(event: MouseEvent<HTMLButtonElement>) {
    // The button goes with its row: the focus moves to the turn's next control.
    const copy = event.currentTarget.closest('.turn')?.querySelector<HTMLElement>('.copy-answer button')
    if (copy) copy.focus({ preventScroll: true })
    else handFocusTo(MESSAGE_FIELD_ID)
    setUndone(noted)
    setFailed(false)
    try {
      await api.unnote(threadId, turnId)
    } catch {
      setUndone(null)
      setFailed(true)
      return
    }
    void client.invalidateQueries({ queryKey: threadQuery(api, threadId).queryKey })
    void refreshOwner(client)
  }

  return (
    <div
      className={`reply-control text-meta text-ink-muted ${arriving ? 'transition-opacity duration-(--motion-base) ease-out starting:opacity-0' : ''}`}
    >
      <div className="flex min-w-0 items-center">
        <p className="flex min-h-11 min-w-0 items-center py-1">
          <span className="min-w-0 text-pretty wrap-anywhere">{line}</span>
        </p>
        <button
          type="button"
          aria-label={`Undo: ${line}`}
          onClick={(event) => void undo(event)}
          className="relative flex min-h-11 min-w-11 shrink-0 cursor-pointer items-center justify-center rounded-full px-3 font-medium text-ink after:absolute after:inset-x-0 after:top-1/2 after:h-13 after:-translate-y-1/2 pointer-fine:hover:bg-tint"
        >
          Undo
        </button>
      </div>
      {failed && <p role="alert" className="pb-2">Couldn’t undo that. Try again.</p>}
    </div>
  )
}
