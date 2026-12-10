import { test as base, expect, type Page } from '@playwright/test'

/**
 * Every test starts on the stand-in as it starts (`POST /__reset`, passed on by the dev
 * server): its mail, reminders, chats, questions and Gmail sign-in are one store for every
 * chat, so a test never sees what the one before it changed. And every test fails if the
 * page asked anything of another origin: the page loads nothing from a third party (fonts
 * are bundled, the calls go to its own origin).
 */
export const test = base.extend<{ fresh: void; sameOrigin: void }>({
  fresh: [
    async ({ request }, use) => {
      const reset = await request.post('/__reset')
      expect(reset.status(), 'the stand-in was reset').toBe(204)
      await use()
    },
    { auto: true },
  ],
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
 * `/v0/voice` of a backend that can listen and speak, voice switched on and ready, as the
 * voice build answers: its voices, styles and paces are those the stand-in's settings take
 * (mock/server.mjs).
 */
export const VOICE_ON = {
  listen: true,
  speak: true,
  state: 'ready',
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

/** `/v0/features` of a backend whose voice is installed, switched on and ready; pictures on. */
export const VOICE_READY = {
  voice: { installed: true, on: true, state: 'ready' },
  pictures: { installed: true, on: true },
}

/**
 * Stands in a backend with voice switched on and ready: `/v0/voice` answers `ability`
 * (`VOICE_ON` unless given), and `/v0/features` says voice is ready.
 */
export async function voiceOn(page: Page, ability: object = VOICE_ON) {
  await page.route('**/v0/voice', (route) => route.fulfill({ json: ability }))
  await page.route('**/v0/features', (route) => route.fulfill({ json: VOICE_READY }))
}
