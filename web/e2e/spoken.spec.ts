import type { Request } from '@playwright/test'
import { expect, test } from './fixtures'

// Settings' spoken replies, applied to a message held to talk, against the stand-in backend
// with voice on and its words stood in for. Chromium's stand-in microphone (a tone) is
// allowed for the page; that needs a browser of its own, hence this file.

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
  await page.route('**/v0/voice', (route) =>
    route.fulfill({ json: { listen: true, speak: true, sample_rate: 24000 } }),
  )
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
      await voice.getByRole('radio', { name: choice }).click()
      await expect(voice.getByRole('radio', { name: choice })).toHaveAttribute(
        'aria-checked',
        'true',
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
