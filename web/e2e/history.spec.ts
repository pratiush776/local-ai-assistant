import type { Page } from '@playwright/test'
import type { ThreadSummary } from '../src/core/types'
import { expect, test } from './fixtures'

/** Give real, reopenable stand-in chats distinct calendar dates in any time zone. */
async function history(page: Page) {
  const response = await page.request.get('/v0/threads')
  const { threads } = await response.json() as { threads: ThreadSummary[] }
  const dates = [0, 0, 1, 1, 8, 20]
  for (const [index, thread] of threads.entries()) {
    const when = new Date()
    when.setHours(12 - index, 0, 0, 0)
    when.setDate(when.getDate() - dates[index])
    thread.last_message_at = when.toISOString()
  }
  await page.route('**/v0/threads', route => route.request().method() === 'GET'
    ? route.fulfill({ json: { threads } }) : route.continue())
  await page.route('**/v0/waiting', route => route.fulfill({ json: {
    waiting: [{ thread_id: threads[2].thread_id, title: 'Review a draft?', refs: [] }],
  } }))
  return threads
}

test('summary links and independent disclosure choices survive a reload and a change of layout', async ({ page }) => {
  const rows = await history(page)
  await page.goto('/')
  const nav = page.getByRole('navigation', { name: 'Conversations' })
  const main = page.getByRole('main')
  await expect(page).toHaveURL('/today')
  await expect(nav.getByText('New chat')).toHaveCount(0)
  for (const name of ['Today', 'Yesterday', 'Last week', 'Earlier']) {
    await expect(nav.getByRole('button', { name: 'Collapse ' + name })).toHaveAttribute('aria-expanded', 'true')
  }
  await nav.getByRole('button', { name: 'Collapse Yesterday' }).click()
  await expect(nav.getByRole('link', { name: rows[2].title })).toBeHidden()
  await page.getByLabel('Message Splash').fill('Still writing')
  await nav.getByRole('link', { name: 'Yesterday' }).click()
  await expect(main.getByRole('heading', { level: 1 })).toHaveText('Yesterday')
  await expect(main).toContainText('2 conversations')
  await expect(main).toContainText('Waiting for you · Review a draft?')
  await expect(main.getByRole('link')).toHaveCount(2)
  await expect(page.getByLabel('Message Splash')).toHaveValue('Still writing')
  await nav.getByRole('button', { name: 'Collapse Today' }).click()
  await page.reload()
  await expect(nav.getByRole('button', { name: 'Expand Today' })).toBeVisible()
  await expect(nav.getByRole('button', { name: 'Expand Yesterday' })).toBeVisible()
  await expect(nav.getByRole('button', { name: 'Collapse Last week' })).toBeVisible()
  await main.getByRole('link', { name: new RegExp(rows[2].title) }).click()
  await expect(page).toHaveURL('/c/' + rows[2].thread_id)
  await expect(main.locator('.answer').first()).toBeVisible()
  await page.setViewportSize({ width: 375, height: 812 })
  await page.getByRole('button', { name: 'Chats', exact: true }).click()
  await nav.getByRole('button', { name: 'Expand Yesterday' }).click()
  await expect(nav.getByRole('link', { name: rows[2].title })).toHaveAttribute('aria-current', 'page')
  await nav.getByRole('link', { name: 'Last week' }).click()
  await expect(page.getByRole('dialog', { name: 'Chats' })).toBeHidden()
  await expect(main.getByRole('heading', { level: 1 })).toHaveText('Last week')
  await expect(main).toContainText('1 conversation')
  await page.getByRole('banner').getByRole('link', { name: 'Today' }).click()
  await expect(page.getByRole('tab', { name: 'Overview' })).toBeVisible()
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(nav.getByRole('button', { name: 'Expand Today' })).toBeVisible()
  await expect(nav.getByRole('button', { name: 'Collapse Yesterday' })).toBeVisible()
})

test('Today starts another thread without changing the first, including from an open day card', async ({ page }) => {
  const nav = page.getByRole('navigation', { name: 'Conversations' })
  const field = page.getByLabel('Message Splash')
  const posts: string[] = []
  page.on('request', request => {
    if (request.method() === 'POST' && request.url().endsWith('/v0/threads')) posts.push(request.url())
  })
  await page.goto('/today')
  await page.getByRole('button', { name: /Up next/ }).click()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-grown', '')
  await field.fill('First ordinary message')
  expect(posts).toHaveLength(0)
  await field.press('Enter')
  await expect(page.locator('.answer')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
  const first = new URL(page.url()).pathname
  await nav.getByRole('link', { name: 'Today' }).click()
  await expect(field).toHaveValue('')
  await expect(page.getByRole('button', { name: /Up next/ })).toBeVisible()
  await field.fill('Another ordinary message')
  await field.press('Enter')
  await expect(page.locator('.answer')).toBeVisible()
  await expect(page).not.toHaveURL(first)
  expect(posts).toHaveLength(2)
  const today = nav.locator('section').filter({ has: page.getByRole('heading', { name: 'Today' }) })
  await today.locator('a[href="' + first + '"]').click()
  await expect(page.getByRole('main')).toContainText('First ordinary message')
  await expect(page.getByRole('main')).not.toContainText('Another ordinary message')
})

test('a short window can scroll the whole brief without moving Splash or the composer', async ({ page }) => {
  await page.setViewportSize({ width: 812, height: 340 })
  await page.goto('/today')
  const card = page.getByRole('button', { name: /Up next/ })
  await expect(card).toBeVisible()
  const face = page.locator('.splash')
  const field = page.getByLabel('Message Splash')
  const top = await face.boundingBox()
  const bottom = await field.boundingBox()
  await card.scrollIntoViewIfNeeded()
  await expect(card).toBeInViewport()
  expect(await face.boundingBox()).toEqual(top)
  expect(await field.boundingBox()).toEqual(bottom)
  expect(await page.evaluate(() => document.documentElement.scrollHeight)).toBe(340)
})
