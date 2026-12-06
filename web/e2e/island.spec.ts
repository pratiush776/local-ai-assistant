import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// Mail's island and the Splash character, against the stand-in backend (mock/server.mjs).
// The island is open exactly while the chat has a view, so each close is also read back
// from the stand-in. The fixture fails any test whose page asked another origin.

/** A new, empty chat, opened. Returns its id. */
async function openNewChat(page: Page): Promise<string> {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  await expect(page.getByLabel('Message Splash')).toBeVisible()
  return id
}

/** The chat's view as the stand-in has it. */
async function viewOf(page: Page, id: string): Promise<unknown> {
  const read = await page.request.get(`/v0/threads/${id}`)
  return ((await read.json()) as { view: unknown }).view
}

const island = (page: Page) => page.getByRole('region', { name: 'Mail' })

/** Mail from the Apps menu of the docked panel. */
async function openMail(page: Page) {
  await page.getByRole('button', { name: 'Apps' }).click()
  await page.getByRole('menuitem', { name: 'Mail' }).click()
  await expect(island(page)).toBeVisible()
}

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

/** The island is gone and the chat has no view; Splash is home. */
async function closed(page: Page, id: string) {
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await expect(page.locator('.splash')).not.toHaveAttribute('data-away', '')
  expect(await viewOf(page, id)).toBeNull()
}

test('Splash is no launcher: a press on it opens nothing', async ({ page }) => {
  const id = await openNewChat(page)
  await page.locator('.splash').click()
  await page.waitForTimeout(600)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  expect(await viewOf(page, id)).toBeNull()
  await expect(page.locator('.splash')).not.toHaveAttribute('role', /./)
})

test('Apps → Mail opens the island from Splash; its close button closes it', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await grown(page)
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')
  await expect(island(page).getByRole('heading', { name: 'Mail' })).toBeVisible()
  await expect(island(page)).not.toContainText('as of')
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()
  await expect(island(page)).not.toContainText('mark.davies@example.com')
  await expect(island(page).getByRole('button', { name: /billing@acme-accounting\.example/ })).toBeVisible()

  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await closed(page, id)
  await expect(page.getByLabel('Message Splash')).toBeFocused()
})

test('a press outside closes it, a press on the message box too, and so does Escape inside it', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await grown(page)
  // The empty conversation, under the island and over the message box.
  await page.mouse.click(700, 560)
  await closed(page, id)

  await openMail(page)
  await grown(page)
  await page.getByLabel('Message Splash').click()
  await closed(page, id)
  await expect(page.getByLabel('Message Splash')).toBeFocused()

  await openMail(page)
  await grown(page)
  await island(page).getByLabel('Search mail').focus()
  await page.keyboard.press('Escape')
  await closed(page, id)
  await expect(page.getByLabel('Message Splash')).toBeFocused()
})

test('a press while it grows turns it back home', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await page.mouse.click(700, 400)
  await closed(page, id)
})

test('the assistant closes it: a view event with no view', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await grown(page)
  // Typed from the keyboard, so no press lands outside the island.
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type('Please close my mail')
  await page.keyboard.press('Enter')
  await expect(page.getByText('Closed Mail.')).toBeVisible()
  await closed(page, id)
  // Closed by the assistant, Mail opens again from the Apps menu.
  await openMail(page)
  await grown(page)
})

test('Mail the assistant opens grows out of Splash, and closes', async ({ page }) => {
  // The chat is reached in the app: its first message is sent from the new-chat screen.
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type('Show me my latest email')
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  const id = decodeURIComponent(new URL(page.url()).pathname.split('/c/')[1])
  // The island moves as it opens: the view came while you were in the chat.
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations()
      .some((animation) => animation instanceof CSSTransition),
  )
  await expect(page.getByText('Here are your 5 latest emails.')).toBeVisible()
  await grown(page)
  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await closed(page, id)
})

const panel = (page: Page) => page.getByRole('navigation', { name: 'Conversations' })

test('leaving a chat for another closes its app, and coming back opens nothing', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await grown(page)
  // Left from the keyboard, so no press lands outside the island first.
  await panel(page).getByRole('link', { name: 'Travel policy changes' }).focus()
  await page.keyboard.press('Enter')
  await expect(page).not.toHaveURL(new RegExp(`/c/${id}$`))
  await expect.poll(() => viewOf(page, id)).toBeNull()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await page.goBack()
  await expect(page).toHaveURL(new RegExp(`/c/${id}$`))
  await page.waitForTimeout(600)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
})

test('starting a new chat closes the app of the chat left', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await grown(page)
  await panel(page).getByRole('button', { name: 'New chat' }).focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/$/)
  await expect.poll(() => viewOf(page, id)).toBeNull()
})

test('arriving in a chat that has a view shows the island open, with no motion', async ({ page }) => {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.request.post(`/v0/threads/${id}/view`, { data: { action: 'start' } })
  await page.goto(`/c/${id}`)
  await expect(island(page)).toBeVisible()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  const moving = await page.evaluate(() =>
    [...document.querySelectorAll('.island-wrap, .splash')]
      .flatMap((element) => element.getAnimations({ subtree: true }))
      .filter((animation) => animation instanceof CSSTransition).length,
  )
  expect(moving).toBe(0)
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')
})

test('where motion is reduced, the island fades in its place and does not travel', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  const id = await openNewChat(page)
  await openMail(page)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  const transform = await page.locator('.island').evaluate((el) => getComputedStyle(el).transform)
  expect(transform).toBe('none')
  // It fades out in its place too, and Splash is home again.
  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await closed(page, id)
})
