import type { Page, Request } from '@playwright/test'
import { beatSeen, expect, test, VOICE_ON, VOICE_READY, voiceOn, watchBeat } from './fixtures'

// Settings' spoken replies, applied to a message held to talk, and the microphone opened
// before the press by a pointer over it, against the stand-in backend with voice on and its
// words stood in for. Chromium's stand-in microphone (a tone) is allowed for the page; that
// needs a browser of its own, hence this file.

test.use({
  viewport: { width: 1440, height: 900 },
  permissions: ['microphone'],
  launchOptions: {
    args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
  },
})

const isMessage = (request: Request) =>
  request.method() === 'POST' && /\/v0\/threads\/[^/]+\/messages$/.test(request.url())

test('a spoken message asks for its answer to be spoken, except under Never', async ({ page }) => {
  await voiceOn(page)
  await page.route('**/v0/voice/transcribe', (route) =>
    route.fulfill({ json: { text: `A spoken one ${Date.now()}`, ms: 5 } }),
  )
  const settings = page.getByRole('dialog', { name: 'Settings' })
  const voice = settings.getByRole('region', { name: 'Voice' })
  try {
    for (const [choice, speak] of [
      ['When I speak', true],
      ['Always', true],
      ['Never', undefined],
    ] as const) {
      await page.goto('/')
      await page
        .getByRole('navigation', { name: 'Conversations' })
        .getByRole('button', { name: 'Settings' })
        .click()
      await settings.getByRole('button', { name: 'Voice', exact: true }).click()
      await expect(voice.getByText('Allowed')).toBeVisible()
      await voice.getByRole('button', { name: /^Spoken replies / }).click()
      await page
        .getByRole('menu', { name: 'Spoken replies' })
        .getByRole('menuitemradio', { name: choice })
        .click()
      await expect(voice.getByRole('button', { name: /^Spoken replies / })).toHaveAccessibleName(
        `Spoken replies ${choice}`,
      )
      await page.keyboard.press('Escape')
      await expect(settings).toHaveCount(0)

      const sent = page.waitForRequest(isMessage)
      await page.getByRole('button', { name: 'Hold to talk' }).focus()
      await page.keyboard.down(' ')
      await expect(page.getByRole('button', { name: 'Listening' })).toBeVisible()
      await page.waitForTimeout(600) // held past the shortest hold
      await page.keyboard.up(' ')
      expect((await sent).postDataJSON().speak, choice).toBe(speak)
      await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
    }
  } finally {
    await page.request.put('/v0/settings', { data: { spoken_replies: 'spoken' } })
  }
})

test('a pointer over the microphone opens it before the press, so the clip starts at once', async ({
  page,
}) => {
  await voiceOn(page)
  await page.route('**/v0/voice/transcribe', (route) =>
    route.fulfill({ json: { text: `A warm one ${Date.now()}`, ms: 5 } }),
  )
  const records: Record<string, unknown>[] = []
  await page.route('**/v0/voice/timings', async (route) => {
    records.push(route.request().postDataJSON())
    await route.fulfill({ status: 204 })
  })
  // Each microphone the page opens is kept where the test can see whether it is on.
  await page.addInitScript(() => {
    const opened: MediaStream[] = []
    Object.assign(window, { openedMicrophones: opened })
    const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      const stream = await open(constraints)
      opened.push(stream)
      return stream
    }
  })
  const microphones = () =>
    page.evaluate(() =>
      (window as unknown as { openedMicrophones: MediaStream[] }).openedMicrophones.map(
        (stream) => stream.getTracks()[0].readyState,
      ),
    )
  await page.goto('/')
  const microphone = page.getByRole('button', { name: 'Hold to talk' })
  await expect(microphone).toBeVisible()

  // A pointer passing over it opens it; leaving closes it.
  await microphone.hover()
  await expect.poll(microphones).toEqual(['live'])
  await page.mouse.move(0, 0)
  await expect.poll(microphones).toEqual(['ended'])

  // Nothing on the page was pressed yet: the hover is the first thing done to it.
  await microphone.hover()
  await expect.poll(microphones).toEqual(['ended', 'live'])
  await page.waitForTimeout(500) // the pre-roll fills, where the audio runs before a press
  await page.mouse.down()
  await expect(page.getByRole('button', { name: 'Listening' })).toBeVisible()
  await page.waitForTimeout(600) // held past the shortest hold
  await page.mouse.up()

  await expect.poll(() => records.length, { timeout: 15_000 }).toBe(1)
  const record = records[0]
  test.info().annotations.push({ type: 'record', description: JSON.stringify(record) })
  expect(record).toMatchObject({ warm: true, noise_suppression: false })
  expect(record.press_to_capture_ms as number).toBeLessThan(100)
  expect(record.preroll_ms as number).toBeGreaterThanOrEqual(0)
  expect(record.preroll_ms as number).toBeLessThanOrEqual(200)
  expect(await microphones()).toHaveLength(2) // the press opened none of its own
})

test('a spoken message never carries the pictures in the tray: they stay for the next typed one', async ({
  page,
}) => {
  await voiceOn(page)
  await page.route('**/v0/voice/transcribe', (route) =>
    route.fulfill({ json: { text: `A spoken one ${Date.now()}`, ms: 5 } }),
  )
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.fill(`A chat for pictures ${Date.now()}`)
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  // The chat's own message box, once its answer is in (the new-chat screen's may still be
  // on its way out as the address changes).
  await expect(page.getByRole('main').getByText('Here is a short answer')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })

  // A one-pixel PNG.
  const pixel = Buffer.from(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC',
    'base64',
  )
  // Dropped onto the message box.
  await page
    .locator('form')
    .filter({ has: page.getByLabel('Message Splash') })
    .evaluate((element, bytes) => {
      const data = new DataTransfer()
      data.items.add(new File([new Uint8Array(bytes)], 'pixel.png', { type: 'image/png' }))
      element.dispatchEvent(new DragEvent('drop', { dataTransfer: data, bubbles: true, cancelable: true }))
    }, [...pixel])
  const tray = page.getByRole('list', { name: 'Attached pictures' })
  await expect(tray.getByRole('listitem')).toHaveCount(1)
  await expect(tray.locator('[aria-busy="true"]')).toHaveCount(0)

  const sent = page.waitForRequest(isMessage)
  await page.getByRole('button', { name: 'Hold to talk' }).focus()
  await page.keyboard.down(' ')
  await expect(page.getByRole('button', { name: 'Listening' })).toBeVisible()
  await page.waitForTimeout(600) // held past the shortest hold
  await page.keyboard.up(' ')
  expect((await sent).postDataJSON().attachments).toBeUndefined()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  await expect(tray.getByRole('listitem')).toHaveCount(1)

  const typed = page.waitForRequest(isMessage)
  await field.fill('And the picture')
  await field.press('Enter')
  expect((await typed).postDataJSON().attachments).toHaveLength(1)
  await expect(tray).toHaveCount(0)
})

/** `/v0/voice` and `/v0/features` of a backend whose voice is where `at()` says. */
async function voiceSwitchable(page: Page, at: () => 'ready' | 'off' | 'away') {
  await page.route('**/v0/voice', (route) =>
    route.fulfill({
      json: at() === 'ready' ? VOICE_ON : { ...VOICE_ON, listen: false, speak: false, state: at() },
    }),
  )
  await page.route('**/v0/features', (route) =>
    route.fulfill({
      json: { ...VOICE_READY, voice: { installed: true, on: at() !== 'off', state: at() } },
    }),
  )
}

test('hands-free ends, its microphone closed, when voice is switched off', async ({ page }) => {
  let state: 'ready' | 'off' = 'ready'
  await voiceSwitchable(page, () => state)
  await page.route('**/v0/features/voice', (route) => {
    state = route.request().postDataJSON().on ? 'ready' : 'off'
    return route.fulfill({
      json: { ...VOICE_READY, voice: { installed: true, on: state === 'ready', state } },
    })
  })
  // Each microphone the page opens is kept where the test can see whether it is on.
  await page.addInitScript(() => {
    const opened: MediaStream[] = []
    Object.assign(window, { openedMicrophones: opened })
    const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      const stream = await open(constraints)
      opened.push(stream)
      return stream
    }
  })
  const live = () =>
    page.evaluate(
      () =>
        (window as unknown as { openedMicrophones: MediaStream[] }).openedMicrophones.filter(
          (stream) => stream.getTracks()[0].readyState === 'live',
        ).length,
    )
  await page.goto('/')
  await page.getByRole('button', { name: 'Hold to talk' }).click()
  await expect(page.getByRole('button', { name: 'Hands-free is on. Click to turn it off' })).toBeVisible()
  await expect(page.getByText('Hands-free is on: just talk.', { exact: false })).toBeVisible()
  await expect.poll(live).toBeGreaterThan(0)

  await page.getByRole('navigation', { name: 'Conversations' }).getByRole('button', { name: 'Settings' }).click()
  const settings = page.getByRole('dialog', { name: 'Settings' })
  const toggle = settings.getByRole('switch', { name: 'Voice chat', exact: true })
  await settings.getByRole('button', { name: 'Voice', exact: true }).click()
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  await page.keyboard.press('Escape')

  await expect(page.getByRole('button', { name: /^Hands-free|^Hold to talk/ })).toHaveCount(0)
  await expect(page.getByText('Hands-free is on', { exact: false })).toHaveCount(0)
  await expect.poll(live).toBe(0)
})

test('a clip refused because voice is off is no error: the microphone goes', async ({ page }) => {
  let state: 'ready' | 'away' = 'ready'
  await voiceSwitchable(page, () => state)
  await page.route('**/v0/voice/transcribe', (route) => {
    state = 'away'
    return route.fulfill({ status: 409, json: { error: 'voice_off' } })
  })
  await page.goto('/')
  await page.getByRole('button', { name: 'Hold to talk' }).focus()
  await page.keyboard.down(' ')
  await expect(page.getByRole('button', { name: 'Listening' })).toBeVisible()
  await page.waitForTimeout(600) // held past the shortest hold
  await page.keyboard.up(' ')
  await expect(page.getByRole('button', { name: /^Hold to talk|^Listening/ })).toHaveCount(0)
  // Read at once before a notice could clear. Today announces notifications separately.
  expect(await page.locator('.composer-dock [aria-live="polite"]').allTextContents()).toEqual([''])
})

test.describe("a spoken response's beat", () => {
  const LINE = 'Here are your 5 latest emails.'
  /** The stand-in's: the step's show comes this long after the message (`FIRST_SIGN_MS` + `LOOKUP_MS`). */
  const SHOW_MS = 800 + 1200
  /** The page's longest wait for the sound (`SYNC_BOUND_MS`). */
  const BOUND_MS = 1200

  /**
   * Types `message` in a chat already open, with spoken replies "Always", so its answer is
   * read aloud; the page's time as it is sent. (Sent from the new-chat screen against the
   * dev server, its speech stream was seen to be let go of at once, its cause not looked into.)
   */
  async function sendSpoken(page: Page, message: string): Promise<number> {
    await voiceOn(page)
    await watchBeat(page, LINE)
    await page.request.put('/v0/settings', { data: { spoken_replies: 'always' } })
    const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
    await page.goto(`/c/${id}`)
    // the page knows the backend speaks, and that answers are read aloud
    await expect(page.getByRole('button', { name: 'Hold to talk' })).toBeVisible()
    await page.getByRole('navigation', { name: 'Conversations' }).getByRole('button', { name: 'Settings' }).click()
    const voice = page.getByRole('dialog', { name: 'Settings' }).getByRole('region', { name: 'Voice' })
    await page.getByRole('dialog', { name: 'Settings' }).getByRole('button', { name: 'Voice', exact: true }).click()
    await expect(voice.getByRole('button', { name: /^Spoken replies / })).toHaveAccessibleName('Spoken replies Always')
    await page.keyboard.press('Escape')
    const field = page.getByLabel('Message Splash')
    await field.fill(message)
    const asked = page.waitForRequest(isMessage)
    const sent = await page.evaluate(() => performance.now())
    await field.press('Enter')
    expect((await asked).postDataJSON().speak, 'the answer is read aloud').toBe(true)
    return sent
  }

  test('the island opens, the line is drawn and its sound starts in the same frame when the sound is ready in time', async ({
    page,
  }) => {
    await sendSpoken(page, `Show me my latest email ${Date.now()}`)
    await expect(page.getByRole('main').locator('.answer')).toHaveText(LINE)
    await expect.poll(async () => (await beatSeen(page)).sounds.length).toBeGreaterThan(0)
    const { island, line, sounds } = await beatSeen(page)
    expect(island, 'the island opened').not.toBeNull()
    expect(line!.frame - island!.frame, 'frames between the island and the line').toBe(0)
    expect(Math.abs(sounds[0].frame - island!.frame), 'frames between the island and the sound').toBeLessThanOrEqual(1)
  })

  test('the island and the line wait for the sound at most the bound, then go without it', async ({ page }) => {
    // The turn goes on to open the Clock, so its end comes long after the bound and the
    // line's late sound (`VOICE_LATE_MS` after it), and lets go of nothing before them.
    const sent = await sendSpoken(page, `My inbox, then the clock, late voice ${Date.now()}`)
    await expect.poll(async () => (await beatSeen(page)).sounds.length, { timeout: 10_000 }).toBeGreaterThan(0)
    const { island, line, sounds } = await beatSeen(page)
    expect(island, 'the island opened').not.toBeNull()
    expect(line!.frame - island!.frame, 'frames between the island and the line').toBe(0)
    expect(island!.at - sent, 'held for the sound').toBeGreaterThan(SHOW_MS + BOUND_MS - 300)
    expect(island!.at - sent, 'let go at the bound').toBeLessThan(SHOW_MS + BOUND_MS + 600)
    expect(sounds[0].at - island!.at, 'not waiting for the late sound').toBeGreaterThan(800)
  })
})
