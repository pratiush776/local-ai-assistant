import type { Page } from '@playwright/test'
import { test, expect } from './fixtures'

async function personalMac(page: Page) {
  await page.addInitScript(() => Object.assign(window, { splashDesktop: true }))
  const writes: unknown[] = []
  let profile = { name: '', onboarded: false }
  await page.route('**/v0/profile', route => {
    const request = route.request()
    if (request.method() === 'PUT') {
      const body = request.postDataJSON()
      writes.push(body)
      profile = { name: body.name, onboarded: true }
    }
    return route.fulfill({ json: profile })
  })
  await page.route('**/v0/day?offset=0&overview=true', async route => {
    const json = await (await route.fetch()).json()
    json.morning.name = profile.name
    json.morning.live = true
    Object.assign(json.morning, { items: [], ideas: [], findings: [], suggested_id: null })
    return route.fulfill({ json })
  })
  return writes
}

test('desktop welcome waits for consent, persists once and supports changing or clearing a greeting', async ({ page }) => {
  const writes = await personalMac(page)
  const seen = new Set<string>()
  page.on('request', r => {
    const path = new URL(r.url()).pathname
    if (path.startsWith('/v0/')) seen.add(path)
  })
  await page.goto('/today')
  const name = page.getByLabel('What should I call you?')
  const prepare = page.getByRole('switch', { name: 'Prepare my day' })
  await expect(prepare).not.toBeChecked()
  await expect(name).toHaveValue('')
  await expect(name).toHaveAttribute('maxlength', '40')
  await expect(page.getByLabel('Message Splash')).toHaveCount(0)
  await name.fill(' Kai ')
  await prepare.click()
  await expect(prepare).toBeChecked()
  expect([...seen]).toEqual(['/v0/profile'])
  expect(writes).toEqual([])
  await page.getByRole('button', { name: 'Open Today' }).click()
  const heading = (name: string) => page.getByRole('heading', { name, exact: true })
  await expect(heading('Good morning, Kai.')).toBeVisible()
  expect(writes).toEqual([{ name: 'Kai', prepare: true }])
  await page.reload()
  await expect(heading('Good morning, Kai.')).toBeVisible()
  await expect(heading('Welcome to Splash')).toHaveCount(0)
  const edit = page.getByLabel('Preferred name')
  for (const [before, after] of [['Kai', 'Luz'], ['Luz', '']]) {
    await page.getByRole('button', { name: 'Settings', exact: true }).click()
    await expect(edit).toHaveValue(before)
    await edit.fill(after)
    await edit.press('Enter')
    await expect.poll(() => writes.at(-1)).toEqual({ name: after })
    await page.keyboard.press('Escape')
    await expect(heading(after ? 'Good morning, Luz.' : 'Good morning.')).toBeVisible()
  }
  expect(writes).toHaveLength(3)
})

test('empty name is valid, consent defaults off, and the welcome fits a compact Mac window', async ({ page }, info) => {
  const writes = await personalMac(page)
  await page.goto('/today')
  const start = page.getByRole('button', { name: 'Open Today' })
  await expect(start).toBeVisible()
  await page.evaluate(() => document.fonts.ready)
  for (const [width, height] of [[1320, 864], [420, 488]]) {
    await page.setViewportSize({ width, height })
    await page.emulateMedia({ colorScheme: width > 420 ? 'light' : 'dark' })
    await expect(start).toBeInViewport()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: info.outputPath('welcome-' + width + '.png') })
  }
  await start.click()
  await expect(page.getByRole('heading', { name: 'Good morning.' })).toBeVisible()
  expect(writes).toEqual([{ name: '', prepare: false }])
  await page.getByRole('button', { name: 'Plan your day' }).click()
  await expect(page.getByRole('button', { name: 'Tomorrow', exact: true })).toBeVisible()
})

test('failed profile reads and saves can be retried without losing the entered name', async ({ page }) => {
  const writes = await personalMac(page)
  await page.route('**/v0/profile', route => route.fulfill({ status: 503 }), { times: 1 })
  await page.goto('/today')
  await page.getByRole('button', { name: 'Try again' }).click()
  const name = page.getByLabel('What should I call you?')
  await name.fill('Lee')
  await page.route('**/v0/profile', route => route.fulfill({ status: 503 }), { times: 1 })
  await name.press('Enter')
  await expect(page.getByRole('alert')).toContainText('Couldn’t save')
  await expect(name).toHaveValue('Lee')
  await expect(page.getByLabel('Message Splash')).toHaveCount(0)
  await name.press('Enter')
  await expect(page.getByRole('heading', { name: 'Good morning, Lee.' })).toBeVisible()
  expect(writes).toEqual([{ name: 'Lee', prepare: false }])
})

test('ordinary pages skip onboarding and its Settings control', async ({ page }) => {
  let reads = 0
  page.on('request', request => { if (request.url().endsWith('/v0/profile')) reads++ })
  await page.goto('/today')
  await page.getByRole('button', { name: 'Settings', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Settings' })).toBeVisible()
  await expect(page.getByLabel('Preferred name')).toHaveCount(0)
  expect(reads).toBe(0)
})
