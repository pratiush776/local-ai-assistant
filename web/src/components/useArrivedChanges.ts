import { useState } from 'react'
import { receiptOf, receiptText } from '../core/decisions'
import type { LiveEntry } from '../core/live'

/**
 * The newest changes made at once in the live turn, in words for a screen reader: each is told
 * once, as it arrives, and outlives the live turn's drawing. `id` is another for each telling.
 */
export function useArrivedChanges(entry: LiveEntry | undefined): { id: string; said: string } {
  const [told, setTold] = useState<ReadonlySet<string>>(new Set())
  const [news, setNews] = useState({ id: '', said: '' })
  const fresh = (entry?.turn.parts.slice(entry.seeded) ?? []).flatMap((part) => {
    if (part.type !== 'change' || told.has(part.change.request_id)) return []
    const receipt = receiptOf(part.change, part.outcome)
    return receipt ? [{ id: part.change.request_id, said: receiptText(receipt) }] : []
  })
  if (fresh.length > 0) {
    setTold(new Set([...told, ...fresh.map(({ id }) => id)]))
    setNews({ id: fresh[0].id, said: fresh.map(({ said }) => said).join('. ') })
  }
  return news
}
