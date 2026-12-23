import { describe, expect, it, vi } from 'vitest'
import type { Api } from '../src/core/api'
import { ListenStream, SpeechResampler, type ListenResult, type Patience } from '../src/core/capture'

describe('the microphone resampler', () => {
  it.each([16000, 24000, 44100, 48000, 96000])('maintains sample time across arbitrary %i Hz device quanta', rate => {
    const src = new SpeechResampler(rate)
    const signal = Float32Array.from({ length: rate * 3 }, (_, i) => 0.6 * Math.sin(i * 2 * Math.PI * 325 / rate))
    const result: number[] = []
    for (let i = 0; i < signal.length; i += 701) {
      result.push(...src.convert(signal.subarray(i, i + 701)))
    }
    expect(Math.abs(result.length - 48000)).toBeLessThanOrEqual(1)
    const crossings = result.slice(0, -1).filter((sample, i) => sample < 0 && result[i+1] >= 0)
    expect(Math.abs(crossings.length - 975)).toBeLessThanOrEqual(3)
  })

  it('filters ultrasonic input before it can alias into speech frequencies', () => {
    const src = new SpeechResampler(48000)
    const ultrasonic = Float32Array.from({ length: 4800 }, (_, i) => Math.sin(i * 2 * Math.PI * 22000 / 48000))
    expect(src.convert(ultrasonic).slice(100).every(sample => Math.abs(sample) < 100)).toBe(true)
  })
})

describe('ordered local voice packets', () => {
  const idle: ListenResult = { hearing: false, pending: false, partial: '', certain: '', reopened: false, candidate: false, final: null }
  const final = { text: 'Friday', error: null, ms: 23 }
  const closed = async () => {}
  const mic = () => new Float32Array(1024).fill(0.45)

  it('aborts the only outstanding packet and suppresses an out-of-date completion', async () => {
    let late!: (value: ListenResult) => void
    const api = {
      listen: vi.fn((_id: string, _seq: number, _mode: string, _bytes: ArrayBuffer, _finish: boolean, _signal: AbortSignal) =>
        new Promise<ListenResult>(resolve => { late = resolve })),
      closeListen: vi.fn(closed),
    }
    const result = vi.fn()
    const fail = vi.fn()
    const wire = new ListenStream(api, 'handsfree', 16000, result, fail)
    wire.feed(mic())
    wire.feed(mic())
    wire.close()
    wire.close()
    late({ ...idle, final })
    await Promise.resolve()
    expect(api.listen).toHaveBeenCalledOnce()
    expect(api.listen.mock.calls[0][5].aborted).toBe(true)
    expect(api.closeListen).toHaveBeenCalledOnce()
    expect(result).not.toHaveBeenCalled()
    expect(fail).not.toHaveBeenCalled()
  })

  it('flushes the short tail exactly once and polls pending work without sending new audio', async () => {
    const api = {
      listen: vi.fn(async (_id: string, seq: number, _mode: string, _bytes: ArrayBuffer, _finish: boolean) =>
        ({ ...idle, final: seq === 2 ? final : null, pending: seq === 1 })),
      closeListen: closed,
    }
    const result = vi.fn()
    const wire = new ListenStream(api, 'hold', 16000, result, vi.fn())
    wire.feed(mic())
    wire.feed(new Float32Array(127).fill(0.5))
    wire.finish()
    await vi.waitFor(() => expect(result).toHaveBeenCalledWith(expect.objectContaining({ final })))
    expect(api.listen.mock.calls.map(([, seq, , data, finish]) => [seq, data.byteLength, finish])).toEqual([
      [0, 2048, false], [1, 254, true], [2, 0, false],
    ])
    wire.close()
  })

  it('tells with each packet how a pause ends the turn, and once that the turn before goes on', async () => {
    const api = {
      listen: vi.fn(async (..._args: Parameters<Api['listen']>) => idle),
      closeListen: closed,
    }
    let patience: Patience = 'closed'
    const wire = new ListenStream(api, 'handsfree', 16000, vi.fn(), vi.fn(), () => patience)
    for (const next of ['open', 'open', 'closed'] as const) {
      patience = next
      if (api.listen.mock.calls.length === 1) wire.reopen()
      wire.feed(mic())
      await Promise.resolve()
      await Promise.resolve()
    }
    expect(api.listen.mock.calls.map(call => call[6])).toEqual([
      { patience: 'open', reopen: false }, { patience: 'open', reopen: true }, { patience: 'closed', reopen: false },
    ])
    wire.close()
  })

  it('closes a stalled stream without silently submitting a truncated thought', () => {
    const api = {
      listen: () => new Promise<ListenResult>(() => {}),
      closeListen: vi.fn(closed),
    }
    const fail = vi.fn()
    const result = vi.fn()
    const wire = new ListenStream(api, 'handsfree', 16000, result, fail)
    for (let i = 0; i < 100; i++) wire.feed(mic())
    expect(fail).toHaveBeenCalledOnce()
    expect(api.closeListen).toHaveBeenCalledOnce()
    expect(result).not.toHaveBeenCalled()
  })
})
