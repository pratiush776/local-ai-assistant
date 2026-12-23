import { useEffect, useState, useSyncExternalStore } from 'react'
import { keepId, NOTES_WAIT_MS } from '../core/meeting'
import { useServices, type Paper } from '../services'

/**
 * What the first meeting asks at its end, as a card that waits: the id of the question, or
 * null while there is none to answer. At first it waits for Splash to finish speaking, and
 * for the notes of that answer, though no longer than `NOTES_WAIT_MS`. Once it has been up
 * the person knows it, and may answer it whatever was said since: it is gone only while an
 * answer runs (`answering`). With other lines it is another question.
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

  const asks = paper !== null && paper.choosing && paper.question !== null && paper.lines.length > 0 && !answering
  const id = asks ? keepId(paper.lines) : null
  const [known, setKnown] = useState<string | null>(null)
  if (id !== null && id !== known && !speaking && (!notes || late)) setKnown(id)
  return id === known ? id : null
}
