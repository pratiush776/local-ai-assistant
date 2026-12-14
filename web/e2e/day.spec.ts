import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

const island = (page: Page, name: string) => page.getByRole('region', { name })

/** Waits for the island's morph to end, open. (Splash's eyes on it blink all the time.) */
async function grown(page: Page) {
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations({ subtree: true })
      .every((animation) => !(animation instanceof CSSTransition) || animation.playState !== 'running'),
  )
}

/** A part of the day, by its heading (the list of chats beside it has a "Today" of its own). */
const part = (page: Page, name: string) =>
  page
    .getByRole('main')
    .locator('section')
    .filter({ has: page.getByRole('heading', { level: 2, name, exact: true }) })

// The stand-in starts with one event today (the dentist) and three reminders due: one of
// yesterday and two of today; no question waits.
test('the new-chat screen is the day: today’s events and the reminders due, under a line that names the day; a row opens its app in the island', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good (morning|afternoon|evening)\.$/)
  await expect(page.getByText(/^\w+day, \w+ \d+\. Here's your day\.$/)).toBeVisible()
  await expect(part(page, 'Today').getByRole('button')).toHaveText([/3:30–4:15 PM\s*Dentist · Dr\. Lee's office/])
  await expect(part(page, 'Reminders due').getByRole('button')).toHaveText([
    'Return the library book · yesterday',
    'Call the dentist · today',
    'Submit the receipt · today',
  ])
  await expect(page.getByRole('heading', { name: 'Waiting for your yes' })).toHaveCount(0)
  await expect(page.locator('.amber, [class*="bg-amber"]')).toHaveCount(0)

  await part(page, 'Reminders due').getByRole('button', { name: /Call the dentist/ }).click()
  await grown(page)
  await expect(island(page, 'Reminders').getByText('Call the dentist', { exact: true })).toBeVisible()
  await expect(page).toHaveURL(/\/$/)
  // Stepped out of the way with the greeting while the app is open.
  await expect(part(page, 'Today').locator('xpath=ancestor::*[@inert]')).toHaveCount(1)

  await island(page, 'Reminders').getByRole('button', { name: 'Close Reminders' }).click()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await part(page, 'Today').getByRole('button', { name: /Dentist/ }).click()
  await grown(page)
  await expect(island(page, 'Calendar').getByText('Dentist', { exact: true })).toBeVisible()
})

test('a question waiting in a chat is a row of the day that opens that chat', async ({ page }) => {
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.fill('remind me to call the plumber tomorrow')
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  const chat = page.url()
  await expect(page.getByRole('main').getByRole('button', { name: 'Add reminder' })).toBeVisible() // the question card

  await page.goto('/')
  const waiting = part(page, 'Waiting for your yes').getByRole('button')
  await expect(waiting).toHaveCount(1)
  await waiting.click()
  await expect(page).toHaveURL(chat)
})

test('the day stacks in one column and nothing scrolls sideways at a phone and at half a screen', async ({ page }) => {
  for (const width of [390, 720]) {
    await page.setViewportSize({ width, height: 844 })
    await page.goto('/')
    await expect(part(page, 'Today')).toBeVisible()
    const today = (await part(page, 'Today').boundingBox())!
    const due = (await part(page, 'Reminders due').boundingBox())!
    expect(due.y, `at ${width}`).toBeGreaterThan(today.y + today.height - 1)
    const sideways = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth)
    expect(sideways, `at ${width}`).toBe(false)
  }
})
