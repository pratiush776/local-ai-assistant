import { createContext, useContext } from 'react'
import { clock, type Finding, type Morning, type MorningAction } from '../core/day'

export interface DayPanelState {
  label: 'Details' | 'Add to calendar'
  close: () => void
  closing?: boolean
}
export const DayControls = createContext<{
  ask: (finding: Finding, trigger?: HTMLElement) => void
  recordChatOpen?: boolean
  setBusy: (busy: boolean) => void
  offeredId?: string
  viewRequest?: { id: string; revision: number }
  dockSlot?: HTMLDivElement | null
  panelSlot?: HTMLDivElement | null
  showPanel?: () => void
  setPanel?: (panel: DayPanelState | null) => void
  panelActive?: boolean
  contextOpen?: boolean
  topic?: Finding
}>({
  ask: () => {}, setBusy: () => {},
})
export function useDayIsland() { return useContext(DayControls) }

export interface DayReceipt {
  revision: number
  message: string
  undo?: string
  undoProject?: string
}

export function receiptFor(action: MorningAction, day: Morning): DayReceipt | null {
  const revision = day.revision
  if (typeof action !== 'string') {
    if (action.action === 'project') {
      if (!action.done && !action.next_step) return { revision, message: 'Previous progress restored.' }
      return { revision, message: action.done ? 'Project marked done.' : 'Next step saved.', undoProject: action.key }
    }
    if (action.action === 'keep_update' || action.action === 'undo_update') {
      const finding = day.findings?.find(f => f.id === action.finding_id)
      if (!finding?.record || finding.version === action.version) return null
      if (action.action === 'keep_update') {
        return finding.correction?.text === action.update_text ? { revision, message: 'Update kept for this task.' } : null
      }
      return { revision, message: finding.correction ? 'Previous update restored.' : 'Original entry restored.' }
    }
    if (action.action === 'ready_at') return { revision, message: 'I checked the options with that time.' }
    if (action.action === 'handled') return { revision, message: 'Marked as handled. I’ll leave this with you.' }
    if (action.action === 'answer_gap') return { revision, message: 'Comparison updated with your score.' }
    if (action.action === 'skip_gap') return { revision, message: 'I’ll leave it there for today.' }
    if (action.action === 'dismiss_finding') {
      if (!day.findings || day.findings.some(f => f.id === action.finding_id)) return null
      return { revision, message: 'Finding dismissed.' }
    }
    if (action.action === 'edit_item') {
      const item = day.items.find(i => i.item_id === action.item_id)
      return item ? { revision, message: item.title + ' updated for ' + clock(item.start.slice(11, 16)) + '.' }
        : { revision, message: 'Schedule updated.' }
    }
    if (action.action === 'place') {
      const placed = day.ideas.find(i => i.id === action.idea_id && i.scheduled_at)
      if (!placed?.scheduled_at) return null
      return { revision, message: placed.title + ' added at ' + clock(placed.scheduled_at.slice(11, 16)) + '.', undo: placed.id }
    }
    return { revision, message: action.action === 'remove' ? 'Removed from your calendar.' : 'Marked done.' }
  }
  if (action === 'quiet') return { revision, message: 'Nudges off today.' }
  if (action === 'later') return { revision, message: 'Saved for later.' }
  return null
}

/** Only a reference and the local date can leave memory. Never persist the content of a finding or a question. */
export function promptKey(morning: Morning) {
  return (morning.continuity ? 'splash:week:shown:' : 'splash:today:shown:') + morning.at.slice(0, 10)
}
export function toastKey(morning: Morning) {
  return 'splash:today:toasts:' + morning.at.slice(0, 10)
}
function storage(key: string) {
  return key.startsWith('splash:week:shown:') ? localStorage : sessionStorage
}
export function seen(key: string) {
  try { return storage(key).getItem(key) !== null } catch { return false }
}
export function rememberPrompt(key: string) {
  try { storage(key).setItem(key, '1') } catch { /* Suppressed in memory while the page is open. */ }
}
export function resetPrompts(morning: Morning) {
  try { sessionStorage.removeItem(toastKey(morning)) } catch { /* Session storage unavailable. */ }
  try {
    if (!morning.continuity) return sessionStorage.removeItem(promptKey(morning))
    const first = Date.parse(morning.at.slice(0, 10))
    for (let i = 0; i < 7; i++) {
      localStorage.removeItem('splash:week:shown:' + new Date(first + i * 86400000).toISOString().slice(0, 10))
    }
  } catch { /* Private storage unavailable. */ }
}

export function dayPrompt(day: Morning) {
  if (day.phase !== 'offer' || !day.can_start || !day.minutes_free) return null
  return day.ideas.find(i => i.id === day.nudge && i.can_start && !i.completed && !i.scheduled_at) ?? null
}
