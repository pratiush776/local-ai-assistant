import { describe, expect, it } from 'vitest'
import { notedLine } from '../src/core/noted'
import type { Noted } from '../src/core/types'

const line = (changed: Partial<Noted>) => notedLine({ lines: [], open: [], out: 0, settled: 0, ...changed })

describe('what a message changed in the notes, in one line', () => {
  it('names the notes it gave, and only counts those it took out', () => {
    expect(line({ lines: ['Wants to move into design', 'Scared of starting over'] }))
      .toBe('Noted: Wants to move into design · Scared of starting over')
    expect(line({ lines: ['Got the job as an illustrator'], out: 1 }))
      .toBe('Noted: Got the job as an illustrator · an older note taken out')
    expect(line({ lines: ['Got the job as an illustrator'], out: 2 }))
      .toBe('Noted: Got the job as an illustrator · 2 older notes taken out')
    for (const out of [1, 2]) expect(line({ out })).toBe('Taken out of your notes')
  })

  it('names what it left open, and only counts what is no longer open', () => {
    expect(line({ open: ['Redo the CV', 'Decide about the car'] })).toBe('Still open: Redo the CV · Decide about the car')
    expect(line({ settled: 1 })).toBe('One thing no longer open')
    expect(line({ settled: 2 })).toBe('2 things no longer open')
  })

  it('keeps one order when a message did several', () => {
    expect(line({ lines: ['Got a new desk'], open: ['Redo the CV'], out: 2, settled: 1 }))
      .toBe('Noted: Got a new desk · Still open: Redo the CV · 2 older notes taken out · one thing no longer open')
    expect(line({ out: 1, settled: 2 })).toBe('Taken out of your notes · 2 things no longer open')
    expect(line({ open: ['Redo the CV'], out: 1 })).toBe('Still open: Redo the CV · an older note taken out')
  })
})
