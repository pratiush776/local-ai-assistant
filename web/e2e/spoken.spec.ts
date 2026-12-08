import type { Request } from '@playwright/test'
import { expect, test, VOICE_ON } from './fixtures'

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
  await page.route('**/v0/voice', (route) => route.fulfill({ json: VOICE_ON }))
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
  await page.route('**/v0/voice', (route) => route.fulfill({ json: VOICE_ON }))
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
  await page.route('**/v0/voice', (route) => route.fulfill({ json: VOICE_ON }))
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
  await page.locator('input[type="file"]').setInputFiles({ name: 'pixel.png', mimeType: 'image/png', buffer: pixel })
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
