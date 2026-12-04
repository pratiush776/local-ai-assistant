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

  it('puts today, the six days before it, and the rest in their groups', () => {
    const groups = groupThreads(
      [
        chat('later-today', at(10, 23, 59)),
        chat('today-midnight', at(10, 0, 0)),
        chat('yesterday-last-minute', at(9, 23, 59)),
        chat('six-days-before', at(4, 0, 0)),
        chat('seven-days-before', at(3, 23, 59)),
        chat('long-ago', new Date(2025, 0, 1)),
      ],
      now,
    )
    expect(groups.map((g) => [g.label, g.threads.map((t) => t.thread_id)])).toEqual([
      ['Today', ['later-today', 'today-midnight']],
      ['This week', ['yesterday-last-minute', 'six-days-before']],
      ['Earlier', ['seven-days-before', 'long-ago']],
    ])
  })

  it('keeps the order it was given inside a group (newest first from the backend)', () => {
    const groups = groupThreads([chat('b', at(10, 8)), chat('a', at(10, 9))], now)
    expect(groups[0].threads.map((t) => t.thread_id)).toEqual(['b', 'a'])
  })

  it('leaves out empty groups', () => {
    expect(groupThreads([chat('old', at(1, 12))], now).map((g) => g.label)).toEqual(['Earlier'])
    expect(groupThreads([], now)).toEqual([])
  })

  it('reads the UTC time in the device time zone', () => {
    // 00:30 local on the 10th is still "Today" however far from UTC the device is.
    const justAfterMidnight = at(10, 0, 30)
    expect(groupThreads([chat('x', justAfterMidnight)], now)[0].label).toBe('Today')
  })
})

describe('chatTitle', () => {
  it('names a chat with an empty title "New chat"', () => {
    expect(chatTitle('')).toBe('New chat')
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
    expect(chatTitle('', '   ')).toBe('New chat')
  })
})
