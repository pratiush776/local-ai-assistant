import { createContext, useContext, useLayoutEffect, type RefObject } from 'react'
import type { Activity, Finding, Morning, MorningItem } from '../core/day'
import type { CalendarInsight } from '../core/dayBrief'
import type { TodayScreen } from '../core/types'
import { useDayIsland } from './dayNotices'

type Entry = MorningItem | Finding | Activity | CalendarInsight

export const SetTodayScreen = createContext<(screen: TodayScreen | null) => void>(() => {})

/**
 * How a list on Today begins a chat with a message of its own; it rejects when the chat
 * could not be made. Set by the message box (`FirstMessage`), whose way to start it is.
 */
export type BeginsChat = (message: string) => Promise<void>
export const BeginChat = createContext<RefObject<BeginsChat | null>>({ current: null })

function target(day: Morning, entry: Entry): Pick<TodayScreen, 'kind' | 'indices'> {
  if ('windows' in entry) return { kind: 'opening', indices: [] }
  if ('gap' in entry) return { kind: entry.kind, indices: [day.items.indexOf(entry.from), day.items.indexOf(entry.to)] }
  if ('version' in entry) return { kind: 'finding', indices: [day.findings?.indexOf(entry) ?? -1] }
  if ('start' in entry) return { kind: 'item', indices: [day.items.indexOf(entry)] }
  return { kind: 'idea', indices: [day.ideas.indexOf(entry)] }
}

// A covered panel stays mounted. Only the foreground item can be sent.
// Use primitive dependencies because calendar insights are derived each render.
export function useTodayScreen(day: Morning, entry?: Entry | null) {
  const publish = useContext(SetTodayScreen)
  const { contextOpen, topic } = useDayIsland()
  const current = contextOpen && (topic ?? entry)
  const selection = current ? target(day, current) : undefined
  const view = day.view_id
  const kind = selection?.kind
  const [first, second] = selection?.indices ?? []
  useLayoutEffect(() => {
    if (!view || !kind) return
    const indices = [first, second].filter(n => n != null)
    if (indices.some(n => n < 0)) return
    publish({ app: 'today', view, kind, indices })
    return () => publish(null)
  }, [publish, view, kind, first, second])
}

export const dayPlaceholder = {
  item: 'Ask about this schedule item…',
  finding: 'Ask about this brief item…',
  idea: 'Ask about this activity…',
  opening: 'Ask about your open time…',
  transfer: 'Ask about the time between stops…',
  overlap: 'Ask about this conflict…',
}
