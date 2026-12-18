import { rememberAppearance } from './desktop'
import type { ChatPeriod } from '../core/time'

type OlderPeriod = Exclude<ChatPeriod, 'today'>

// The dock and sheet may be mounted at the same time. Remember only the choice for a
// relative period, so a new day or an empty group doesn't reset it or store chat data.
const key = (period: OlderPeriod) => `splash-chats-${period}`
const changes = new Set<() => void>()
const temporary = new Map<OlderPeriod, boolean>()

export function groupExpanded(period: OlderPeriod): boolean {
  const choice = temporary.get(period)
  if (choice !== undefined) return choice
  try {
    return localStorage.getItem(key(period)) !== 'closed'
  } catch {
    return true
  }
}

export function chooseExpanded(period: OlderPeriod, expanded: boolean) {
  try {
    localStorage.setItem(key(period), expanded ? 'open' : 'closed')
    temporary.delete(period)
  } catch {
    // Blocked storage still allows a choice for this page.
    temporary.set(period, expanded)
  }
  rememberAppearance(key(period), expanded ? 'open' : 'closed')
  for (const notify of changes) notify()
}

export function subscribeGroups(notify: () => void) {
  changes.add(notify)
  window.addEventListener('storage', notify)
  return () => {
    changes.delete(notify)
    window.removeEventListener('storage', notify)
  }
}
