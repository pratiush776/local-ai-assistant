import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// These run against the stand-in backend (mock/server.mjs); its scripts are picked by the
// words in the message. Each test starts its own chat, named uniquely.

const unique = () => `${Date.now()}`

async function startChat(page: Page, message: string) {
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.fill(message)
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
}

const main = (page: Page) => page.getByRole('main')

test('a new chat: greeting, send, the look-up, the streamed answer, listed under Today', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    /^Good (morning|afternoon|evening)\.$/,
  )
  await expect(page.getByText('Ask about your mail, calendar, reminders or files.')).toBeVisible()
  const field = page.getByLabel('Message Splash')
  await expect(field).toBeFocused()
  await expect(page.getByRole('button', { name: 'Send' })).toBeDisabled()

  const id = unique()
  const message = `Calendar check ${id}: what is on Saturday?`
  await field.fill(message)
  await field.press('Enter')

  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(main(page).getByText(message, { exact: true })).toBeVisible()
  await expect(page.getByRole('status')).toHaveText('Checking your calendar…')
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()

  const answer = main(page).locator('.answer')
  await expect(answer).toContainText('Saturday is mostly open.')
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  await expect(answer).toHaveText(
    'Saturday is mostly open. You have the hike with Mark at 8:00 am at the island trailhead, and nothing else until dinner with Maya at 7:30 pm.',
  )
  await expect(answer.locator('strong')).toHaveText('8:00 am')
  await expect(page.getByRole('status')).toHaveCount(0)

  const today = page
    .getByRole('navigation', { name: 'Conversations' })
    .locator('section', { has: page.getByRole('heading', { name: 'Today', exact: true }) })
  await expect(today.getByRole('link', { name: new RegExp(`^Calendar check ${id}`) })).toHaveAttribute(
    'aria-current',
    'page',
  )
})

test('stopping a slow turn keeps what arrived, says so, and offers Try again', async ({ page }) => {
  const message = `Tell me something slow ${unique()}`
  await startChat(page, message)
  await expect(main(page).getByText('Part 1.')).toBeVisible()

  // Enter while the turn runs does not send; the line says why, for four seconds.
  const field = page.getByLabel('Message Splash')
  await field.fill('one more')
  await field.press('Enter')
  const notice = page.getByText('Still working on your last message. Stop it to send another.')
  await expect(notice).toBeVisible()
  await expect(field).toHaveValue('one more')
  await expect(notice).toBeHidden({ timeout: 6_000 })
  await field.fill('')

  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('You stopped this answer.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
  await expect(main(page).locator('.answer')).toContainText('Part 1.')

  // Try again sends the same message as a new turn; the stopped turn is no longer last.
  await page.getByRole('button', { name: 'Try again' }).click()
  const bubbles = main(page).locator('p').getByText(message, { exact: true })
  await expect(bubbles).toHaveCount(2)
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('You stopped this answer.')).toHaveCount(2)
  await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(1)
})

test('a reload during a slow turn carries the same turn on to its end, with no doubled text', async ({ page }) => {
  await startChat(page, `Reload into this slow answer ${unique()}`)
  await expect(main(page).getByText('Part 2.')).toBeVisible()
  const address = page.url()

  await page.reload()
  await expect(page).toHaveURL(address)
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  await expect(main(page).getByText('Part 8.')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()

  const text = await main(page).locator('.answer').innerText()
  for (let part = 1; part <= 8; part += 1) {
    expect(text.split(`Part ${part}.`).length - 1, `Part ${part} appears once`).toBe(1)
  }
  await expect(main(page).locator('.answer p')).toHaveCount(8)
})

test('a suggestion sends itself', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: 'Any unread mail?' }).click()
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(main(page).locator('p').getByText('Any unread mail?', { exact: true })).toBeVisible()
  await expect(main(page).locator('.answer')).toContainText('short answer from the stand-in')
})

test('an unknown chat, or an unknown address, goes back to a new chat', async ({ page }) => {
  await page.goto('/c/no-such-chat')
  await expect(page).toHaveURL(/\/$/)
  await page.goto('/somewhere/else')
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
})

test('the theme switch turns the page dark, and the choice survives a reload', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' })
  await page.goto('/')
  const html = page.locator('html')
  await expect(html).toHaveAttribute('data-theme', 'light')

  await page.getByRole('button', { name: 'Switch to dark theme' }).click()
  await expect(html).toHaveAttribute('data-theme', 'dark')
  await expect(page.locator('meta[name="theme-color"]')).toHaveAttribute('content', '#1c1b19')
  await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(28, 27, 25)')

  await page.reload()
  await expect(html).toHaveAttribute('data-theme', 'dark')
  await expect(page.getByRole('button', { name: 'Switch to light theme' })).toBeVisible()
})

test('when the backend is not there the page says so, keeps the message, and recovers', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  const line = page.getByText("Can't reach Splash on this Mac. Is it running?")
  await expect(line).toHaveCount(0)

  await page.route('**/v0/**', (route) => route.abort())
  const field = page.getByLabel('Message Splash')
  await field.fill('are you there?')
  await field.press('Enter')
  await expect(line).toBeVisible()
  await expect(field).toHaveValue('are you there?')
  await expect(page).toHaveURL(/\/$/)

  await page.unroute('**/v0/**')
  await expect(line).toHaveCount(0, { timeout: 15_000 })
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(main(page).locator('.answer')).toContainText('short answer from the stand-in')
})

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

  test('the panel hides behind the Chats button; choosing a chat closes the sheet and opens it', async ({ page }) => {
    await page.goto('/')
    await expect(page.locator('nav[aria-label="Conversations"]')).toBeHidden()

    await page.getByRole('button', { name: 'Chats' }).click()
    const sheet = page.getByRole('dialog', { name: 'Chats' })
    await expect(sheet).toBeVisible()
    const row = sheet.getByRole('link', { name: 'Travel policy changes' })
    expect((await row.boundingBox())?.height).toBeGreaterThanOrEqual(48)

    await row.click()
    await expect(sheet).toBeHidden()
    await expect(page).toHaveURL(/\/c\/[^/]+$/)
    await expect(page.getByRole('heading', { level: 1, name: 'Travel policy changes' })).toBeVisible()
    await expect(main(page).getByText('Three things changed between the old policy and the new one.')).toBeVisible()
  })
})
