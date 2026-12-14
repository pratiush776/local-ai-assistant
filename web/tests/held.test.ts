import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { sendAfterAnswer, TURN_ENDING_MS } from '../src/core/held'
import { startTurn, type LiveTurn } from '../src/core/turn'

const BUSY = { kind: 'refused', reason: 'busy' } as const

/** A turn that runs with a step's line standing as its answer. */
const answered: LiveTurn = { ...startTurn('What are my reminders today?'), early: { at: 0, gap: '' } }

describe('a change by hand while a turn runs', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] })
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('is held while the turn stands on its early line, and sent once when the turn ends', async () => {
    let turn: LiveTurn | undefined = answered
    const send = vi.fn(async () => 'made')
    const result = sendAfterAnswer(() => turn, send, BUSY)
    await vi.advanceTimersByTimeAsync(1500)
    expect(send).not.toHaveBeenCalled()
    // The text the turn ends on takes the early line's place: still held, the turn runs.
    turn = { ...answered, early: null }
    await vi.advanceTimersByTimeAsync(500)
    expect(send).not.toHaveBeenCalled()
    turn = { ...answered, early: null, ended: true }
    await vi.advanceTimersByTimeAsync(100)
    await expect(result).resolves.toBe('made')
    expect(send).toHaveBeenCalledOnce()
  })

  it('is sent once when the turn is dropped as it ends', async () => {
    let turn: LiveTurn | undefined = answered
    const send = vi.fn(async () => 'made')
    const result = sendAfterAnswer(() => turn, send, BUSY)
    turn = undefined
    await vi.advanceTimersByTimeAsync(100)
    await expect(result).resolves.toBe('made')
    expect(send).toHaveBeenCalledOnce()
  })

  it('is refused busy, never sent, when the turn goes on past the wait', async () => {
    const send = vi.fn(async () => 'made')
    const result = sendAfterAnswer(() => answered, send, BUSY)
    await vi.advanceTimersByTimeAsync(TURN_ENDING_MS - 100)
    expect(send).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(200)
    await expect(result).resolves.toBe(BUSY)
    expect(send).not.toHaveBeenCalled()
  })

  it('is sent at once while the turn is plainly still answering (no early line), for the backend to refuse', async () => {
    const send = vi.fn(async () => BUSY)
    await expect(sendAfterAnswer(() => startTurn('Write me something slow'), send, null)).resolves.toBe(BUSY)
    expect(send).toHaveBeenCalledOnce()
  })

  it('is sent at once with no turn, or one that has ended', async () => {
    const send = vi.fn(async () => 'made')
    await expect(sendAfterAnswer(() => undefined, send, BUSY)).resolves.toBe('made')
    await expect(sendAfterAnswer(() => ({ ...answered, ended: true }), send, BUSY)).resolves.toBe('made')
    expect(send).toHaveBeenCalledTimes(2)
  })
})
