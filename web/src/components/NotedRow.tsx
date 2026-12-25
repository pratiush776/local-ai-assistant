import { useState, type MouseEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { notedLine } from '../core/noted'
import type { Noted } from '../core/types'
import { threadQuery, useServices } from '../services'
import { handFocusTo } from '../theme/panel'
import { MESSAGE_FIELD_ID } from './Composer'
import { UndoControl } from './UndoControl'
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
        <UndoControl line={line} onUndo={(event) => void undo(event)} />
      </div>
      {failed && <p role="alert" className="pb-2">Couldn’t undo that. Try again.</p>}
    </div>
  )
}
