import { useEffect, useState, useSyncExternalStore } from 'react'
import { keepId, NOTES_WAIT_MS } from '../core/meeting'
import { useServices, type Paper } from '../services'

/**
 * What the first meeting asks at its end, as a card that waits: the id of the question, or
 * null while there is none to answer. It waits for Splash to finish speaking, and for the
 * notes of that answer, though no longer than `NOTES_WAIT_MS`. From then on it waits until
 * an answer runs (`answering`), and is another question once the lines are others.
 */
export function useKeepQuestion(paper: Paper | null, answering: boolean): string | null {
  const { voice } = useServices()
  const speaking = useSyncExternalStore(voice.subscribe, () => voice.current().speaking)
  const notes = paper?.writing === true && !answering
  const [late, setLate] = useState(false)
  if (late && !notes) setLate(false)
  useEffect(() => {
    if (!notes || late || speaking) return
    const timer = setTimeout(() => setLate(true), NOTES_WAIT_MS)
    return () => clearTimeout(timer)
  }, [notes, late, speaking])

  const asks = paper !== null && paper.choosing && paper.question !== null && paper.lines.length > 0 &&
    !answering && (!notes || late)
  const id = asks ? keepId(paper.lines) : null
  const [up, setUp] = useState<string | null>(null)
  if (id === null ? up !== null : up !== id && !speaking) setUp(id)
  return id !== null && up === id ? id : null
}
