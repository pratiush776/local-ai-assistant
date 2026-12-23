import { useState } from 'react'
import { notedLine } from '../core/noted'
import type { Turn } from '../core/types'

/**
 * The turns whose row came while the chat was on the screen, and the newest of those rows in
 * words, for a screen reader: each is told once. Those there when the chat opened are not new.
 */
export function useNewlyNoted(turns: readonly Turn[] | undefined): { arrived: ReadonlySet<string>; said: string } {
  const [known, setKnown] = useState<ReadonlySet<string> | null>(null)
  const [news, setNews] = useState<{ arrived: ReadonlySet<string>; said: string }>({ arrived: new Set(), said: '' })
  const fresh = turns?.filter((turn) => turn.noted && !known?.has(turn.turn_id))
  if (fresh && (known === null || fresh.length > 0)) {
    setKnown(new Set([...(known ?? []), ...fresh.map((turn) => turn.turn_id)]))
    if (known !== null) {
      setNews({
        arrived: new Set([...news.arrived, ...fresh.map((turn) => turn.turn_id)]),
        said: fresh.map((turn) => notedLine(turn.noted!)).join('. '),
      })
    }
  }
  return news
}
