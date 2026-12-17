import type { ChatPeriod } from '../core/time'

// The dock and sheet may be mounted at the same time. Remember only the choice for a
// relative period, so a new day or an empty group doesn't reset it or store chat data.
const key = (period: ChatPeriod) => `splash-chats-${period}`
const changes = new Set<() => void>()
const temporary = new Map<ChatPeriod, boolean>()

export function groupExpanded(period: ChatPeriod): boolean {
  const choice = temporary.get(period)
  if (choice !== undefined) return choice
  try {
    return localStorage.getItem(key(period)) !== 'closed'
  } catch {
    return true
  }
}

export function chooseExpanded(period: ChatPeriod, expanded: boolean) {
  try {
    localStorage.setItem(key(period), expanded ? 'open' : 'closed')
    temporary.delete(period)
  } catch {
    // Blocked storage still allows a choice for this page.
    temporary.set(period, expanded)
  }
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
