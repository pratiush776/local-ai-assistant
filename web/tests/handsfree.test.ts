import { describe, expect, it } from 'vitest'
import { Endpointer, LEAD_MS, SILENCE_MS, TAIL_MS } from '../src/core/handsfree'

const RATE = 16000
const BLOCK = 128

/** `ms` of sound at `level` (a square wave, so its loudness is `level`), in the tap's blocks. */
function blocks(ms: number, level: number): Float32Array[] {
  const count = Math.round((ms / 1000) * RATE / BLOCK)
  return Array.from({ length: count }, () => Float32Array.from({ length: BLOCK }, (_, i) => (i % 2 ? level : -level)))
}

/** Feeds the blocks; the clips that came out, in ms. */
function run(endpointer: Endpointer, sound: Float32Array[]): number[] {
  const clips: number[] = []
  for (const block of sound) {
    const clip = endpointer.feed(block)
    if (clip) clips.push((clip.length / RATE) * 1000)
  }
  return clips
}

describe('the hands-free endpointer', () => {
  it('ends a message at the pause after it, keeping a little before and after', () => {
    const endpointer = new Endpointer(RATE)
    const clips = run(endpointer, [...blocks(1000, 0.001), ...blocks(1200, 0.2), ...blocks(SILENCE_MS + 200, 0.001)])
    expect(clips).toHaveLength(1)
    expect(clips[0]).toBeGreaterThan(1200 + LEAD_MS - 50)
    expect(clips[0]).toBeLessThan(1200 + LEAD_MS + TAIL_MS + 120)
    expect(endpointer.hearing).toBe(false)
  })

  it('does not end a message at a pause shorter than the silence it waits for', () => {
    const endpointer = new Endpointer(RATE)
    const sound = [...blocks(500, 0.001), ...blocks(600, 0.2), ...blocks(SILENCE_MS - 300, 0.001), ...blocks(600, 0.2)]
    expect(run(endpointer, sound)).toHaveLength(0)
    expect(endpointer.hearing).toBe(true)
    expect(run(endpointer, blocks(SILENCE_MS + 100, 0.001))).toHaveLength(1)
  })

  it('takes a click or a tap for noise, not a message', () => {
    const endpointer = new Endpointer(RATE)
    expect(run(endpointer, [...blocks(500, 0.001), ...blocks(30, 0.5), ...blocks(SILENCE_MS + 300, 0.001)])).toHaveLength(0)
    expect(run(endpointer, [...blocks(120, 0.5), ...blocks(SILENCE_MS + 300, 0.001)])).toHaveLength(0)
    expect(endpointer.hearing).toBe(false)
  })

  it('learns the room: a steady hum is not speech, and speech over it still is', () => {
    const endpointer = new Endpointer(RATE)
    expect(run(endpointer, blocks(6000, 0.008))).toHaveLength(0)
    expect(endpointer.hearing).toBe(false)
    expect(run(endpointer, [...blocks(900, 0.2), ...blocks(SILENCE_MS + 200, 0.008)])).toHaveLength(1)
  })

  it('starts afresh after a reset', () => {
    const endpointer = new Endpointer(RATE)
    run(endpointer, [...blocks(300, 0.001), ...blocks(700, 0.2)])
    expect(endpointer.hearing).toBe(true)
    endpointer.reset()
    expect(endpointer.hearing).toBe(false)
    expect(run(endpointer, blocks(SILENCE_MS + 200, 0.001))).toHaveLength(0)
  })
})
