import type { Page } from '@playwright/test'
import type { ThreadSummary } from '../src/core/types'
import { expect, test } from './fixtures'

/** Give real, reopenable stand-in chats distinct calendar dates in any time zone. */
async function history(page: Page) {
  const response = await page.request.get('/v0/threads')
  const { threads } = await response.json() as { threads: ThreadSummary[] }
  const dates = [0, 0, 1, 1, 7, 20]
  for (const [index, thread] of threads.entries()) {
    const when = new Date()
    when.setHours(12 - index, 0, 0, 0)
    when.setDate(when.getDate() - dates[index])
    thread.last_message_at = when.toISOString()
  }
  await page.route('**/v0/threads', route => route.request().method() === 'GET'
    ? route.fulfill({ json: { threads } }) : route.continue())
  return threads
}

test('Today stays open and older groups toggle in place across reloads and layouts', async ({ page }) => {
  const rows = await history(page)
  await page.addInitScript(() => localStorage.setItem('splash-chats-today', 'closed'))
  await page.goto('/history/yesterday')
  const nav = page.getByRole('navigation', { name: 'Conversations' })
  const today = nav.getByRole('link', { name: 'Today', exact: true })
  const todayChat = nav.getByRole('link', { name: rows[0].title })
  const olderChat = nav.getByRole('link', { name: rows[2].title })
  await expect(page).toHaveURL('/today')
  await expect(today).not.toHaveAttribute('aria-current')
  await expect(today).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  await expect(today).toHaveCSS('box-shadow', 'none')
  await expect(today).toHaveCSS('border-top-width', '0px')
  const groups = await nav.locator('section > div').evaluateAll(lists => lists.map(list => ({
    inset: parseFloat(getComputedStyle(list).marginInlineStart),
    line: getComputedStyle(list, '::before').content,
    border: getComputedStyle(list).borderInlineStartWidth,
  })))
  expect(groups.length).toBeGreaterThanOrEqual(4)
  for (const group of groups) {
    expect(group.inset).toBeGreaterThan(0)
    expect(group.line).toBe('none')
    expect(group.border).toBe('0px')
  }
  await expect(todayChat).toBeVisible()
  await expect(nav.getByText('New chat')).toHaveCount(0)
  await expect(nav.getByRole('button', { name: /^(Expand|Collapse) Today$/ })).toHaveCount(0)
  for (const name of ['Yesterday', 'Last week', 'Earlier']) {
    await expect(nav.getByRole('link', { name, exact: true })).toHaveCount(0)
    await expect(nav.getByRole('button', { name: 'Collapse ' + name })).toHaveAttribute('aria-expanded', 'true')
  }
  const field = page.getByLabel('Message Splash')
  await field.fill('Still writing')
  await page.getByRole('tab', { name: 'Schedule' }).click()
  await today.click()
  await expect(page.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true')
  await expect(field).toHaveValue('Still writing')
  await nav.getByRole('button', { name: 'Collapse Yesterday' }).click()
  await expect(olderChat).toBeHidden()
  await expect(page).toHaveURL('/today')
  await expect(field).toHaveValue('Still writing')
  await page.reload()
  await expect(todayChat).toBeVisible()
  await expect(nav.getByRole('button', { name: 'Expand Yesterday' })).toBeVisible()
  await expect(nav.getByRole('button', { name: 'Collapse Last week' })).toBeVisible()

  await page.setViewportSize({ width: 375, height: 812 })
  const openSheet = page.getByRole('button', { name: 'Chats', exact: true })
  const sheet = page.getByRole('dialog', { name: 'Chats' })
  await openSheet.click()
  await nav.getByRole('button', { name: 'Expand Yesterday' }).click()
  await expect(sheet).toBeVisible()
  await olderChat.click()
  await expect(sheet).toBeHidden()
  await expect(page).toHaveURL('/c/' + rows[2].thread_id)
  await expect(page.getByRole('main').locator('.answer').first()).toBeVisible()
  await openSheet.click()
  await expect(olderChat).toHaveAttribute('aria-current', 'page')
  await nav.getByRole('button', { name: 'Collapse Last week' }).click()
  await expect(sheet).toBeVisible()
  await expect(page).toHaveURL('/c/' + rows[2].thread_id)
  await today.locator('svg').last().click()
  await expect(sheet).toBeHidden()
  await expect(page).toHaveURL('/today')
  await expect(page.getByRole('tab', { name: 'Overview' })).toBeVisible()
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(todayChat).toBeVisible()
  await expect(nav.getByRole('button', { name: 'Collapse Yesterday' })).toBeVisible()
  await expect(nav.getByRole('button', { name: 'Expand Last week' })).toBeVisible()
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
