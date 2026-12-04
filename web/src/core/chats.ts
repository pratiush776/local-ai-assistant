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

/** What the page asked for after a save to memory: keep the chat, or delete it. */
export type SaveAfter = 'keep' | 'delete'

/**
 * The chats this page asked to save to memory, for the page's life. A chat that comes back
 * in the list not saved and not being deleted is one whose saving failed (or was refused):
 * the backend kept it as it was.
 */
export class SaveWatch {
  private readonly asked = new Map<string, SaveAfter>()

  watch(threadId: string, after: SaveAfter): void {
    this.asked.set(threadId, after)
  }

  /**
   * Reads a fresh list: forgets the chats that are gone (deleted), the kept ones that are
   * saved, and the ones whose saving failed, and returns what was asked for each that
   * failed. Only a list read after the backend's answer may be given here; an older one
   * still shows the chat as it was before.
   */
  failures(threads: ThreadSummary[]): SaveAfter[] {
    const failed: SaveAfter[] = []
    for (const [id, after] of this.asked) {
      const thread = threads.find((t) => t.thread_id === id)
      if (!thread || (after === 'keep' && thread.memory === 'saved')) {
        this.asked.delete(id)
      } else if (thread.memory === 'pending' && !thread.deleting) {
        this.asked.delete(id)
        failed.push(after)
      }
    }
    return failed
  }
}
