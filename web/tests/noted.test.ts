import { describe, expect, it } from 'vitest'
import { notedLine } from '../src/core/noted'

describe('what a message changed in the notes, in one line', () => {
  it('names the notes it gave, and only counts those it took out', () => {
    expect(notedLine({ lines: ['Wants to move into design', 'Scared of starting over'], out: 0 }))
      .toBe('Noted: Wants to move into design · Scared of starting over')
    expect(notedLine({ lines: ['Got the job as an illustrator'], out: 1 }))
      .toBe('Noted: Got the job as an illustrator · an older note taken out')
    expect(notedLine({ lines: ['Got the job as an illustrator'], out: 2 }))
      .toBe('Noted: Got the job as an illustrator · 2 older notes taken out')
    for (const out of [1, 2]) expect(notedLine({ lines: [], out })).toBe('Taken out of your notes')
  })
})
