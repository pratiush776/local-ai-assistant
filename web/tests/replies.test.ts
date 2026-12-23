import { describe, expect, it, vi } from 'vitest'
import { EMPTY_DRAFT, mergeDraft } from '../src/core/spokenInput'
import { WaitingMessages } from '../src/core/waiting'
import { createApi } from '../src/core/api'
import { speaksReply, SPOKEN_REPLIES } from '../src/core/replies'

describe("Settings' spoken replies", () => {
  it('keeps microphone input distinct from audio playback', async () => {
    const bodies: unknown[] = []
    vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
      bodies.push(JSON.parse(init.body as string))
      return new Response(null, { status: 204 })
    })
    try {
      const api = createApi('')
      await api.send('t', 'Hi', 'a', true, [], null, { voiceInput: false })
      await api.send('t', 'Hi', 'b', false, [], null, { voiceInput: true })
      expect(bodies).toEqual([
        { text: 'Hi', client_id: 'a', screen: null, speak: true, voice_input: false },
        { text: 'Hi', client_id: 'b', screen: null, voice_input: true },
      ])
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('preserves input origin through a queue refusal and the next message', async () => {
    const queue = new WaitingMessages()
    queue.add('t', 'Spoken', { voiceInput: true })
    queue.add('t', 'Typed')
    const origins: boolean[] = []
    await queue.flush(async message => {
      origins.push(message.voiceInput)
      return 'away'
    })
    await queue.flush(async message => {
      origins.push(message.voiceInput)
      return 'started'
    })
    expect(origins).toEqual([true, true, false])
  })

  it('keeps a restored recording spoken unless combined with typed words', () => {
    const spoken = { ...EMPTY_DRAFT, text: 'Friday', voiceInput: true }
    expect(mergeDraft(EMPTY_DRAFT, spoken)).toEqual(spoken)
    expect(mergeDraft({ ...EMPTY_DRAFT, text: 'On' }, spoken)).toEqual({ ...EMPTY_DRAFT, text: 'On Friday' })
    expect(mergeDraft(spoken, { ...spoken, text: 'at four' })).toEqual({ ...spoken, text: 'Friday at four' })
  })

  it('are offered as When I speak, Always, Never', () => {
    expect(SPOKEN_REPLIES).toEqual(['spoken', 'always', 'never'])
  })

  it('read a spoken message’s answer aloud, a typed one’s only under Always', () => {
    const table = SPOKEN_REPLIES.map((choice) => [
      choice,
      speaksReply(choice, true),
      speaksReply(choice, false),
    ])
    expect(table).toEqual([
      ['spoken', true, false],
      ['always', true, true],
      ['never', false, false],
    ])
  })
})
