import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { turnEnded, TURN_ENDING_MS } from '../src/core/held'

describe('the wait for a turn to end', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] })
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('is over when the turn is', async () => {
    let running = true
    const told = vi.fn()
    const result = turnEnded(() => running).then(told)
    await vi.advanceTimersByTimeAsync(1500)
    expect(told).not.toHaveBeenCalled()
    running = false
    await vi.advanceTimersByTimeAsync(100)
    await result
    expect(told).toHaveBeenCalledWith(true)
  })

  it('is given up when the turn goes on past it', async () => {
    const told = vi.fn()
    const result = turnEnded(() => true).then(told)
    await vi.advanceTimersByTimeAsync(TURN_ENDING_MS - 100)
    expect(told).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(200)
    await result
    expect(told).toHaveBeenCalledWith(false)
  })

  it('is no wait with no turn', async () => {
    await expect(turnEnded(() => false)).resolves.toBe(true)
  })
})
