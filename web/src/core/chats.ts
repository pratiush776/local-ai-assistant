import type { ThreadSummary } from './types'

/** While the backend can not be reached, the list is asked for again this often. */
const UNREACHABLE_RETRY_MS = 3000
/** While a chat's name is being written or a chat is being saved, the list is read this often. */
const UNDER_WAY_MS = 2000

/**
 * How often the chats list is read again by itself: every three seconds while the last
 * read failed, every two while any chat is being named or saved to memory (web/API.md),
 * otherwise only when something asks for it.
 */
export function listRefetchInterval(failed: boolean, threads: ThreadSummary[] | undefined): number | false {
  if (failed) return UNREACHABLE_RETRY_MS
  const underWay = threads?.some((thread) => thread.naming || thread.memory === 'saving')
  return underWay ? UNDER_WAY_MS : false
}

/**
 * The chats this page asked to save to memory and then delete, for the page's life. A chat
 * that comes back in the list not saved and no longer deleting is one whose saving failed:
 * the backend kept it.
 */
export class SaveWatch {
  private readonly asked = new Set<string>()

  watch(threadId: string): void {
    this.asked.add(threadId)
  }

  /**
   * Reads a fresh list: forgets the chats that are gone (deleted) and the ones whose saving
   * failed, and returns how many failed. Only a list read after the backend's 202 may be
   * given here; an older one still shows the chat as it was before.
   */
  failures(threads: ThreadSummary[]): number {
    let failed = 0
    for (const id of this.asked) {
      const thread = threads.find((t) => t.thread_id === id)
      if (!thread) {
        this.asked.delete(id)
      } else if (thread.memory === 'pending' && !thread.deleting) {
        this.asked.delete(id)
        failed += 1
      }
    }
    return failed
  }
}
