import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { groupThreads } from '../core/time'
import { threadsQuery, useServices } from '../services'

/** Chat timestamps follow the device clock, including during a demo with a staged calendar. */
export function useChatGroups() {
  const { api } = useServices()
  const { data = [], isPending, isError } = useQuery(threadsQuery(api))
  const [today, setToday] = useState(() => new Date())

  // Regroup at local midnight even if the thread list is unchanged. Recheck after sleep.
  useEffect(() => {
    const refresh = () => setToday(new Date())
    const tomorrow = new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1)
    const timer = window.setTimeout(refresh, tomorrow.getTime() - Date.now())
    window.addEventListener('focus', refresh)
    return () => {
      clearTimeout(timer)
      window.removeEventListener('focus', refresh)
    }
  }, [today])

  return { groups: groupThreads(data, today), isPending, isError }
}
