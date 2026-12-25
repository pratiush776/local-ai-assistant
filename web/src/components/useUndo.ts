import { useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import type { UndoPress } from '../core/undo'
import { undoChange, useServices } from '../services'

/** What Undo on a chat's receipts does, and how each one pressed stands. */
export interface Undoing {
  pressOf: (requestId: string) => UndoPress | undefined
  undo: (requestId: string) => void
}

/** The presses on Undo in the chat `threadId`, kept until it is left. */
export function useUndo(threadId: string): Undoing {
  const { api, live, looks } = useServices()
  const client = useQueryClient()
  const [presses, setPresses] = useState<ReadonlyMap<string, UndoPress>>(new Map())
  const under = useRef(new Set<string>())

  async function undo(requestId: string) {
    if (under.current.has(requestId)) return
    under.current.add(requestId)
    const stands = (press: UndoPress) => setPresses((all) => new Map(all).set(requestId, press))
    stands({ undo: 'done', line: null })
    stands(await undoChange(client, api, live, looks, threadId, requestId))
    under.current.delete(requestId)
  }

  return { pressOf: (requestId) => presses.get(requestId), undo: (requestId) => void undo(requestId) }
}
