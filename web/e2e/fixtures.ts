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

/**
 * A new chat with an email in view, as the backend has it: every change asked for in it is
 * asked about first. Returns its id.
 */
export async function emailInView(page: Page): Promise<string> {
  const { thread_id: id } = (await (await page.request.post('/v0/threads')).json()) as { thread_id: string }
  const read = await page.request.post(`/v0/threads/${id}/messages`, {
    data: { text: 'Show me my latest email', client_id: `email-${id}` },
  })
  expect(read.ok(), 'an email was read in the chat').toBe(true)
  return id
}

/** A new chat with an email in view, opened. Returns its id. */
export async function openChatWithEmail(page: Page): Promise<string> {
  const id = await emailInView(page)
  await page.goto(`/c/${id}`)
  await expect(page.locator('main').getByText('Here are your 5 latest emails.')).toBeVisible()
  await expect(page.getByLabel('Message Splash')).toBeVisible()
  return id
}

/** When something landed: the animation frame it landed in, counted from the page's start, and the time (ms). */
export interface Landed {
  frame: number
  at: number
}

/** When a response's island opened, its line was drawn, and each piece of its sound was started. */
export interface BeatSeen {
  island: Landed | null
  line: Landed | null
  sounds: Landed[]
}

/**
 * Watches, from the page's start, for a response's beat: the frame the island first opens
 * in (`.island-wrap` is added), the frame the answer first reads `line`, and the frame each
 * piece of sound is started in (`AudioBufferSourceNode.start`). Read with `beatSeen`.
 */
export async function watchBeat(page: Page, line: string) {
  await page.addInitScript((line) => {
    const seen = { frame: 0, island: null as Landed | null, line: null as Landed | null, sounds: [] as Landed[] }
    Object.assign(window, { beatSeen: seen })
    const landed = () => ({ frame: seen.frame, at: performance.now() })
    const tick = () => {
      seen.frame += 1
      requestAnimationFrame(tick)
    }
    requestAnimationFrame(tick)
    new MutationObserver(() => {
      if (seen.island === null && document.querySelector('.island-wrap')) seen.island = landed()
      const answers = [...document.querySelectorAll('main .answer')]
      if (seen.line === null && answers.some((answer) => answer.textContent?.includes(line))) seen.line = landed()
    }).observe(document, { subtree: true, childList: true, characterData: true })
    const start = AudioBufferSourceNode.prototype.start
    AudioBufferSourceNode.prototype.start = function (...args: Parameters<AudioBufferSourceNode['start']>) {
      seen.sounds.push(landed())
      return start.apply(this, args)
    }
  }, line)
}

export const beatSeen = (page: Page): Promise<BeatSeen> =>
  page.evaluate(() => (window as unknown as { beatSeen: BeatSeen }).beatSeen)
