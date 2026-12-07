import { test as base, expect } from '@playwright/test'

/**
 * Every test fails if the page asked anything of another origin: the page loads nothing
 * from a third party (fonts are bundled, the calls go to its own origin).
 */
export const test = base.extend<{ sameOrigin: void }>({
  sameOrigin: [
    async ({ page, baseURL }, use) => {
      const origin = new URL(baseURL ?? '').origin
      const foreign: string[] = []
      page.on('request', (request) => {
        const url = new URL(request.url())
        if (url.protocol === 'data:' || url.protocol === 'blob:') return
        if (url.origin !== origin) foreign.push(request.url())
      })
      await use()
      expect(foreign, 'requests that left the page origin').toEqual([])
    },
    { auto: true },
  ],
})

export { expect }

/**
 * `/v0/voice` of a backend that can listen and speak, as the voice build answers: its
 * voices, styles and paces are those the stand-in's settings take (mock/server.mjs).
 */
export const VOICE_ON = {
  listen: true,
  speak: true,
  sample_rate: 24000,
  voices: ['nina', 'leo', 'ava', 'max', 'iris', 'theo', 'mira', 'owen'].map((name) => ({
    name,
    label: name.charAt(0).toUpperCase() + name.slice(1),
  })),
  styles: [
    'warm',
    'cheerful',
    'calm',
    'whispering',
    'serious',
    'gentle',
    'playful',
    'confident',
    'curious',
    'sleepy',
    'excited',
    'sad',
  ],
  paces: ['slow', 'fast'],
}

/** The stand-in's settings as it starts, put back by each test that changes them. */
export const SETTINGS_AT_START = {
  spoken_replies: 'spoken',
  voice: 'nina',
  voice_style: 'warm',
  voice_pace: null,
}
