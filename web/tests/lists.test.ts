import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  ASKING_SHOWN_MS,
  askingLine,
  askingSaid,
  atCeiling,
  ceilingLine,
  LIST_CEILING,
  listKey,
  loadedLine,
  rowWindow,
  WINDOW_PAUSE_MS,
  WindowReports,
  type WindowReportsOptions,
} from '../src/core/lists'
import type { RowWindow, View } from '../src/core/types'

describe('a new list on its way', () => {
  it('shows nothing of the wait for its first 150 ms', () => {
    expect(ASKING_SHOWN_MS).toBe(150)
  })

  it('says "Loading…" for a tab, naming it to a screen reader, and "Searching…" for a search', () => {
    expect(askingLine({ run: 1, tab: 'unread' })).toBe('Loading…')
    expect(askingSaid({ run: 1, tab: 'unread' }, 'Unread')).toBe('Loading Unread')
    expect(askingLine({ run: 1, tab: null })).toBe('Searching…')
    expect(askingSaid({ run: 1, tab: null }, undefined)).toBe('Searching…')
  })

  it('is another list for another app, tab or search; the same for more rows, a change or an email open', () => {
    const view = {
      app: 'mail',
      version: 3,
      title: 'Latest',
      filter: { tab: 'all', search: null },
    } as unknown as View
    const same = { ...view, version: 4, open: { n: 1 } } as unknown as View
    expect(listKey(same)).toBe(listKey(view))
    expect(listKey({ ...view, title: 'Unread', filter: { tab: 'unread', search: null } } as View)).not.toBe(listKey(view))
    expect(listKey({ ...view, filter: { tab: null, search: 'amazon' } } as View)).not.toBe(listKey(view))
    expect(listKey({ ...view, app: 'reminders' } as View)).not.toBe(listKey(view))
  })

  it('names the view of an app the page does not know, which may have no filter, by its app and title', () => {
    const notes = { app: 'notes', version: 3, title: 'Recent', tabs: [], rows: [] } as unknown as View
    expect(listKey({ ...notes, version: 4 } as View)).toBe(listKey(notes))
    expect(listKey({ ...notes, title: 'Pinned' } as View)).not.toBe(listKey(notes))
  })
})

describe('a long list', () => {
  it('stops at 200 rows, and says so in one line; Mail says how to find the rest', () => {
    expect(LIST_CEILING).toBe(200)
    expect(atCeiling(200, false)).toBe(true)
    expect(atCeiling(200, true)).toBe(false)
    expect(atCeiling(150, false)).toBe(false)
    expect(ceilingLine('mail')).toBe("That's the first 200. Search to find older ones.")
    expect(ceilingLine('reminders')).toBe("That's the first 200.")
    expect(ceilingLine('calendar')).toBe("That's the first 200.")
  })

  it("says how many of the app's rows a batch brought", () => {
    expect(loadedLine('mail', 25)).toBe('25 more emails loaded')
    expect(loadedLine('reminders', 1)).toBe('1 more reminder loaded')
    expect(loadedLine('calendar', 20)).toBe('20 more events loaded')
  })

  it('is on the screen from its first to its last row shown, and nowhere when none is', () => {
    expect(rowWindow([28, 26, 34, 30])).toEqual({ first: 26, last: 34 })
    expect(rowWindow([7])).toEqual({ first: 7, last: 7 })
    expect(rowWindow([])).toBeNull()
  })
})

describe('the report of the rows on the screen', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  /** A reporter that may report, has settled, and whose reports the backend takes. */
  function reporter(changes: Partial<WindowReportsOptions> = {}) {
    const send = vi.fn<(version: number, rows: RowWindow) => Promise<boolean>>(async () => true)
    const reports = new WindowReports({
      pause: WINDOW_PAUSE_MS,
      ready: () => true,
      settled: async () => {},
      send,
      ...changes,
    })
    return { reports, send }
  }

  it('goes out once the list has been still for 300ms: a burst of scrolling sends only where it stopped', async () => {
    const { reports, send } = reporter()
    reports.seen(3, { first: 1, last: 8 })
    await vi.advanceTimersByTimeAsync(100)
    reports.seen(3, { first: 4, last: 12 })
    await vi.advanceTimersByTimeAsync(200)
    reports.seen(3, { first: 9, last: 17 })
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS - 1)
    expect(send).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(send.mock.calls).toEqual([[3, { first: 9, last: 17 }]])
  })

  it('sends nothing again for the same rows of the same view; the same rows of a newer view go out', async () => {
    const { reports, send } = reporter()
    reports.seen(3, { first: 1, last: 8 })
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS)
    reports.seen(3, { first: 1, last: 8 })
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS)
    expect(send).toHaveBeenCalledTimes(1)
    // A scroll away and back before the pause ends is no change.
    reports.seen(3, { first: 2, last: 9 })
    reports.seen(3, { first: 1, last: 8 })
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS)
    expect(send).toHaveBeenCalledTimes(1)
    reports.seen(4, { first: 1, last: 8 })
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS)
    expect(send.mock.calls).toEqual([
      [3, { first: 1, last: 8 }],
      [4, { first: 1, last: 8 }],
    ])
  })

  it('is held while the list may not be reported (closed, an email open, moving), and goes out once it may', async () => {
    let ready = false
    const { reports, send } = reporter({ ready: () => ready })
    reports.seen(3, { first: 1, last: 8 })
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS * 3)
    expect(send).not.toHaveBeenCalled()
    ready = true
    reports.poke()
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS)
    expect(send.mock.calls).toEqual([[3, { first: 1, last: 8 }]])
  })

  it('waits for the island and a batch to settle; a change while they do waits its own pause', async () => {
    let settle = () => {}
    const settled = vi.fn(() => new Promise<void>((resolve) => (settle = resolve)))
    const { reports, send } = reporter({ settled })
    reports.seen(3, { first: 1, last: 8 })
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS)
    expect(settled).toHaveBeenCalledTimes(1)
    reports.seen(3, { first: 26, last: 34 })
    settle()
    await vi.advanceTimersByTimeAsync(0)
    expect(send).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS)
    settle()
    await vi.advanceTimersByTimeAsync(0)
    expect(send.mock.calls).toEqual([[3, { first: 26, last: 34 }]])
  })

  it('goes out at once on a flush (a message is being sent), and only once', async () => {
    const { reports, send } = reporter()
    reports.seen(3, { first: 26, last: 34 })
    await reports.flush()
    expect(send.mock.calls).toEqual([[3, { first: 26, last: 34 }]])
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS)
    await reports.flush()
    expect(send).toHaveBeenCalledTimes(1)
  })

  it('sends nothing on a flush while the list may not be reported, or once it is gone', async () => {
    let ready = false
    const { reports, send } = reporter({ ready: () => ready })
    reports.seen(3, { first: 26, last: 34 })
    await reports.flush()
    ready = true
    reports.seen(3, null)
    await reports.flush()
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS)
    expect(send).not.toHaveBeenCalled()
  })

  it('drops a report that failed, quietly: a flush still resolves, and the next change tries again', async () => {
    const send = vi
      .fn<(version: number, rows: RowWindow) => Promise<boolean>>()
      .mockRejectedValueOnce(new TypeError('offline'))
      .mockResolvedValueOnce(false)
      .mockResolvedValue(true)
    const { reports } = reporter({ send })
    reports.seen(3, { first: 1, last: 8 })
    await expect(reports.flush()).resolves.toBeUndefined()
    reports.seen(3, { first: 1, last: 8 })
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS)
    reports.seen(3, { first: 1, last: 8 })
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS)
    expect(send).toHaveBeenCalledTimes(3)
  })

  it('drops the report that waits once stopped (the island closed or gone)', async () => {
    const { reports, send } = reporter()
    reports.seen(3, { first: 1, last: 8 })
    reports.stop()
    await vi.advanceTimersByTimeAsync(WINDOW_PAUSE_MS)
    await reports.flush()
    expect(send).not.toHaveBeenCalled()
  })
})
