import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { Composer } from '../components/Composer'
import { greeting } from '../core/time'
import type { Thread } from '../core/types'
import { threadQuery, threadsQuery, useServices } from '../services'

const SUGGESTIONS = [
  "What's on my calendar today?",
  'Any unread mail?',
  "What's due this week?",
]

/**
 * `/`: the greeting, the composer and three suggestions, centred together. The greeting, its
 * line, the composer's outer edge and the first suggestion share one left edge.
 */
export function NewChat() {
  const { api, live } = useServices()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const starting = useRef(false)
  const [hello] = useState(() => greeting(new Date())) // by the hour the screen opened

  // Speed: while you type, the backend reads what every new chat begins with. If it can
  // not be told, the first word is only slower.
  useEffect(() => {
    api.prepare().catch(() => {})
  }, [api])

  async function start(text: string): Promise<boolean> {
    if (starting.current) return true // a second press while the chat is being made
    starting.current = true
    try {
      const id = await api.createThread()
      // The fresh chat as the backend has it, drawn at once until the chat is read.
      const empty: Thread = {
        thread_id: id,
        title: '',
        turns: [],
        running: false,
        naming: false,
        memory: 'none',
        deleting: false,
        created_at: new Date().toISOString(),
        stats: { context_tokens: null, window_tokens: 0, turns: 0, summaries: 0 },
        view: null,
      }
      queryClient.setQueryData(threadQuery(api, id).queryKey, empty)
      navigate(`/c/${encodeURIComponent(id)}`)
      // A fresh chat can be neither busy nor missing, so the result needs no handling here.
      void live.send(id, text, 0)
      return true
    } catch (error) {
      // The chat could not be made. Asking for the chats again is how the page finds out,
      // and says, that the backend is not there (Shell).
      void queryClient.invalidateQueries({ queryKey: threadsQuery(api).queryKey })
      throw error
    } finally {
      starting.current = false
    }
  }

  return (
    <div className="flex flex-1 flex-col justify-center overflow-y-auto px-side pt-6 pb-24">
      <div className="mx-auto flex w-full max-w-column flex-col gap-7">
        <div className="flex flex-col gap-2.5">
          <h1 className="font-display text-display">{hello}</h1>
          <p className="text-[1.0625rem] leading-normal text-ink-muted">
            Ask about your mail, calendar, reminders or files.
          </p>
        </div>

        <Composer running={false} onSend={start} />

        <div className="flex flex-wrap gap-2">
          {SUGGESTIONS.map((suggestion) => (
            <button
              key={suggestion}
              type="button"
              onClick={() => void start(suggestion).catch(() => {})}
              className="min-h-11 cursor-pointer rounded-full border border-rule px-4.5 text-[0.9375rem] font-medium text-ink"
            >
              {suggestion}
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}
