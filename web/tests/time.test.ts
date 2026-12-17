import { describe, expect, it } from 'vitest'
import { chatTitle, greeting, groupThreads } from '../src/core/time'
import type { ThreadSummary } from '../src/core/types'

// Dates are built from local parts, so these hold in any time zone the tests run in.
const at = (day: number, hour: number, minute = 0) => new Date(2026, 11, day, hour, minute)

describe('greeting', () => {
  it.each([
    [0, 0, 'Good evening.'],
    [4, 59, 'Good evening.'],
    [5, 0, 'Good morning.'],
    [11, 59, 'Good morning.'],
    [12, 0, 'Good afternoon.'],
    [17, 59, 'Good afternoon.'],
    [18, 0, 'Good evening.'],
    [23, 59, 'Good evening.'],
  ])('at %i:%i says "%s"', (hour, minute, expected) => {
    expect(greeting(at(3, hour, minute))).toBe(expected)
  })
})

function chat(id: string, when: Date, title = id): ThreadSummary {
  return {
    thread_id: id,
    title,
    last_message_at: when.toISOString(),
    running: false,
    naming: false,
    memory: 'none',
    deleting: false,
  }
}

describe('groupThreads', () => {
  const now = at(10, 9, 30) // 10 December, 9:30 in the morning

  it('separates yesterday and splits weeks at local Monday midnight', () => {
    const groups = groupThreads(
      [
        chat('later-today', at(10, 23, 59)),
        chat('today-midnight', at(10, 0, 0)),
        chat('yesterday-last-minute', at(9, 23, 59)),
        chat('this-monday', at(7, 0)),
        chat('last-sunday', at(6, 23, 59)),
        chat('last-monday', at(0, 0)),
        chat('sunday-before', at(-1, 23, 59)),
        chat('long-ago', new Date(2025, 0, 1)),
      ],
      now,
    )
    expect(groups.map((g) => [g.label, g.threads.map((t) => t.thread_id)])).toEqual([
      ['Today', ['later-today', 'today-midnight']],
      ['Yesterday', ['yesterday-last-minute']],
      ['This week', ['this-monday']],
      ['Last week', ['last-sunday', 'last-monday']],
      ['Earlier', ['sunday-before', 'long-ago']],
    ])
  })

  it('keeps the order it was given inside a group (newest first from the backend)', () => {
    const groups = groupThreads([chat('b', at(10, 8)), chat('a', at(10, 9))], now)
    expect(groups[0].threads.map((t) => t.thread_id)).toEqual(['b', 'a'])
  })

  it('keeps Today as home even when empty and skips other empty groups', () => {
    expect(groupThreads([chat('old', at(-2, 12))], now).map((g) => g.label)).toEqual(['Today', 'Earlier'])
    expect(groupThreads([], now)).toEqual([{ period: 'today', label: 'Today', threads: [] }])
  })

  it('moves Sunday into Yesterday and never duplicates it in Last week on Monday', () => {
    const threads = [chat('sunday', at(6, 10)), chat('saturday', at(5, 11))]
    expect(groupThreads(threads, at(6, 23, 59)).map((g) => g.period)).toEqual(['today', 'yesterday'])
    expect(groupThreads(threads, at(7, 0)).map((g) => [g.period, g.threads.length])).toEqual([
      ['today', 0], ['yesterday', 1], ['last-week', 1],
    ])
  })

  it('reads the UTC time in the device time zone', () => {
    // 00:30 local on the 10th is still "Today" however far from UTC the device is.
    const justAfterMidnight = at(10, 0, 30)
    expect(groupThreads([chat('x', justAfterMidnight)], now)[0].threads).toHaveLength(1)
  })
})

describe('chatTitle', () => {
  it('names a chat with an empty title "Untitled chat"', () => {
    expect(chatTitle('')).toBe('Untitled chat')
    expect(chatTitle("Saturday's hike")).toBe("Saturday's hike")
  })

  it('names a chat the backend has not named yet after the message being answered', () => {
    expect(chatTitle('', "What's on my calendar today?")).toBe("What's on my calendar today?")
    // the backend's own rule: the first 60 characters, trimmed
    const long = 'Summarise what changed between the old travel policy and the new one for me'
    expect(chatTitle('', long)).toBe('Summarise what changed between the old travel policy and the')
    expect(chatTitle('', long)).toHaveLength(60)
    // the backend's name wins once it is there
    expect(chatTitle("Saturday's hike", 'something else')).toBe("Saturday's hike")
    expect(chatTitle('', '   ')).toBe('Untitled chat')
  })
})
