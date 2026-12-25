import { describe, expect, it } from 'vitest'
import {
  ASKING_SHOWN_MS,
  askingLine,
  askingSaid,
  atCeiling,
  ceilingLine,
  LIST_CEILING,
  loadedLine,
} from '../src/core/lists'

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

  const batch = (kind: string, count: number) => Array.from({ length: count }, (_, n) => ({ ref: { kind, id: `${kind}-${n}` } }))

  it("says how many of the app's rows a batch brought; Calendar's events and reminders each", () => {
    expect(loadedLine('mail', batch('mail', 25))).toBe('25 more emails loaded')
    expect(loadedLine('reminders', batch('reminder', 1))).toBe('1 more reminder loaded')
    expect(loadedLine('calendar', batch('event', 20))).toBe('20 more events loaded')
    expect(loadedLine('calendar', batch('reminder', 1))).toBe('1 more reminder loaded')
    expect(loadedLine('calendar', [...batch('reminder', 5), ...batch('event', 20)])).toBe(
      '20 more events and 5 more reminders loaded',
    )
  })
})
