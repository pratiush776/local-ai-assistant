import type { Locator, Page } from '@playwright/test'
import { expect, test } from './fixtures'

// A chat's menu (save to memory, delete), its written name and its details, against the stand-in
// backend (mock/server.mjs). The fixture fails any test whose page asked another origin.

const unique = () => `${Date.now()}`

const panel = (page: Page) => page.getByRole('navigation', { name: 'Conversations' })

/** The list row whose link goes to `href`; a row's title changes when the chat is named. */
const rowByHref = (page: Page, href: string) =>
  panel(page).locator('.chat-row', { has: page.locator(`a[href="${href}"]`) })

const rowByTitle = (page: Page, title: string) =>
  panel(page).locator('.chat-row', { has: page.getByRole('link', { name: title }) })

/**
 * The row of the chat at `href` once it is named `name`, found by its text: while the chat
 * is being saved the row has no link.
 */
async function namedRow(page: Page, href: string, name: string): Promise<Locator> {
  await expect(rowByHref(page, href).getByRole('link')).toHaveText(name, { timeout: 10_000 })
  return panel(page).locator('.chat-row', { hasText: new RegExp(`^${name}$`) })
}

/** Opens a row's menu and returns it. */
async function openMenu(page: Page, row: Locator) {
  await row.getByRole('button', { name: 'Chat options' }).click()
  const menu = page.getByRole('menu')
  await expect(menu).toBeVisible()
  return menu
}

/** Starts a chat, waits for its answer to end, and returns the address of its row's link. */
async function answeredChat(page: Page, message: string): Promise<string> {
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.fill(message)
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  return new URL(page.url()).pathname
}

test.describe('in a wide window', () => {
  test.use({ viewport: { width: 1440, height: 900 } })

  test('opening chat options dismisses the Apps drawer and keeps the chat closed', async ({ page }) => {
    await page.goto('/today')
    await panel(page).getByRole('button', { name: 'Apps', exact: true }).click()
    const drawer = page.locator('.island-wrap').getByRole('menu', { name: 'Apps' })
    await expect(drawer.getByRole('menuitem', { name: 'Mail' })).toBeVisible()
    await rowByTitle(page, 'Travel policy changes').getByRole('button', { name: 'Chat options' }).click()
    await expect(drawer).toBeHidden()
    await expect(page.getByRole('menuitem', { name: 'Delete' })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByRole('menu')).toHaveCount(0)
    await expect(page).toHaveURL('/today')
  })

  test("a saved chat's menu says so, and it deletes from the menu after its warning", async ({ page }) => {
    await page.goto('/')
    const saved = rowByTitle(page, "Ideas for Maya's birthday")

    // Open it, so deleting it leaves for Today.
    await saved.getByRole('link').click()
    await expect(page.getByRole('banner').getByRole('heading', { level: 1 })).toHaveText("Ideas for Maya's birthday")

    const menu = await openMenu(page, saved)
    await expect(menu.getByRole('menuitem')).toHaveText(['Saved to memory', 'Pin chat', 'Delete'])
    await expect(menu.getByRole('menuitem', { name: 'Saved to memory' })).toHaveAttribute('aria-disabled', 'true')
    await menu.getByRole('menuitem', { name: 'Delete' }).click()
    const dialog = page.getByRole('alertdialog')
    await expect(dialog.getByRole('heading')).toHaveText('Delete this chat?')
    await expect(dialog).toContainText(
      'This removes the conversation and its attachments. Saved memories and files marked Keep will stay.',
    )
    await expect(dialog.getByRole('button')).toHaveText(['Cancel', 'Delete'])
    await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeFocused()

    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(dialog).toHaveCount(0)
    await expect(saved).toBeVisible()
    await expect(page).toHaveURL(/\/c\/[^/]+$/)

    await expect(saved.getByRole('button', { name: 'Chat options' })).toBeFocused()

    await (await openMenu(page, saved)).getByRole('menuitem', { name: 'Delete' }).click()
    await dialog.getByRole('button', { name: 'Delete', exact: true }).click()
    await expect(saved).toHaveCount(0)
    await expect(page).toHaveURL('/today')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  })

  test('a chat not in memory offers three buttons; saving first keeps the row, ebbing, until it goes', async ({ page }) => {
    const href = await answeredChat(page, `Keep this one for later ${unique()}`)
    const row = await namedRow(page, href, 'Keep this one')

    const menu = await openMenu(page, row)
    await expect(menu.getByRole('menuitem')).toHaveText(['Save to memory', 'Pin chat', 'Delete'])
    await menu.getByRole('menuitem', { name: 'Delete' }).click()
    const dialog = page.getByRole('alertdialog')
    await expect(dialog.getByRole('heading')).toHaveText('Save the latest messages to memory first?')
    await expect(dialog).toContainText(
      'Deleting without saving skips the latest messages. Previously saved memories and files marked Keep will stay.',
    )
    await expect(dialog.getByRole('button')).toHaveText([
      'Cancel',
      'Delete without saving',
      'Save to memory, then delete',
    ])

    await dialog.getByRole('button', { name: 'Save to memory, then delete' }).click()
    await expect(dialog).toHaveCount(0)
    await expect(page).toHaveURL('/today') // it was the open chat
    const options = row.getByRole('button', { name: 'Chat options' })
    await expect(options).toBeDisabled()
    await expect(options).toHaveAttribute('title', 'Saving this chat to memory')
    await expect(row).toHaveCSS('animation-name', 'ebb')
    await expect(row).toHaveCount(0, { timeout: 10_000 })
  })

  test('"Save to memory" turns into the ticked "Saved to memory", and the chat stays', async ({ page }) => {
    const href = await answeredChat(page, `Remember this one ${unique()}`)
    const row = await namedRow(page, href, 'Remember this one')
    await (await openMenu(page, row)).getByRole('menuitem', { name: 'Save to memory' }).click()

    // While it is being saved the row does not open.
    await expect(row.locator('[aria-disabled="true"]')).toHaveText('Remember this one')

    await expect(row.getByRole('link')).toBeVisible({ timeout: 10_000 })
    const menu = await openMenu(page, row)
    const saved = menu.getByRole('menuitem', { name: 'Saved to memory' })
    await expect(saved).toHaveAttribute('aria-disabled', 'true')
    await expect(saved.locator('svg')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(menu).toHaveCount(0)
    await expect(page).toHaveURL(new RegExp(`${href}$`))
  })

  test('where motion is reduced the chat menu only fades in: it does not grow', async ({ page }) => {
    const row = rowByTitle(page, 'Travel policy changes')
    const motion = (menu: Locator) =>
      menu.evaluate((el) => {
        const style = getComputedStyle(el)
        return { property: style.transitionProperty, duration: style.transitionDuration, scale: style.scale }
      })

    await page.goto('/')
    let menu = await openMenu(page, row)
    expect((await motion(menu)).duration.split(', ')).toContain('0.14s')
    await page.keyboard.press('Escape')
    await expect(menu).toHaveCount(0)

    await page.emulateMedia({ reducedMotion: 'reduce' })
    menu = await openMenu(page, row)
    expect(await motion(menu)).toEqual({ property: 'opacity', duration: '0.14s', scale: 'none' })
  })

  test("a new chat's title becomes its written name, in the list and in the top bar", async ({ page }) => {
    const id = unique()
    const href = await answeredChat(page, `${id} picnic plans for Sunday`)
    const name = `${id} picnic plans`
    await expect(rowByHref(page, href).getByRole('link')).toHaveText(name, { timeout: 10_000 })
    await expect(page.getByRole('banner').getByRole('heading', { level: 1 })).toHaveText(name)
  })

  test("chat details: the ring's share, the panel with the context line, and the share grows", async ({ page }) => {
    await answeredChat(page, `How full is this chat ${unique()}`)
    const ring = page.getByRole('banner').getByRole('button', { name: 'Chat details' })
    await expect(ring).toHaveText(/^\d+%$/)
    const first = Number.parseInt(await ring.innerText(), 10)

    await ring.click()
    const details = page.getByRole('dialog', { name: 'Chat details' })
    await expect(details).toContainText(/Context[\d,]+ of 20,480 tokens/)
    await expect(details).toContainText('How much of this chat Splash reads for each answer.')
    await expect(details).toContainText('Your messages1')
    await expect(details).toContainText('MemoryNot yet')
    await expect(details).toContainText('Started')
    await expect(details).not.toContainText('Summarised')
    await page.keyboard.press('Escape')
    await expect(details).toHaveCount(0)
    await expect(ring).toBeFocused()

    const field = page.getByLabel('Message Splash')
    await field.fill('and a second message to fill it a little more')
    await field.press('Enter')
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
    await expect
      .poll(async () => Number.parseInt(await ring.innerText(), 10))
      .toBeGreaterThan(first)
  })
})

test.describe('on a 320 touch screen', () => {
  test.use({ viewport: { width: 320, height: 700 }, hasTouch: true, isMobile: true })

  test('nothing scrolls sideways with the delete dialog open', async ({ page }) => {
    await page.goto('/')
    await page.getByRole('button', { name: 'Chats' }).click()
    const sheet = page.getByRole('dialog', { name: 'Chats' })
    const row = sheet.locator('.chat-row', { has: page.getByRole('link', { name: "Saturday's hike" }) })
    await row.getByRole('button', { name: 'Chat options' }).click()
    await page.getByRole('menuitem', { name: 'Delete' }).click()
    const dialog = page.getByRole('alertdialog')
    await expect(dialog.getByRole('heading')).toHaveText('Save the latest messages to memory first?')

    const sideways = await page.evaluate(() => {
      const found: string[] = []
      const root = document.documentElement
      if (root.scrollWidth > root.clientWidth) found.push(`the page: ${root.scrollWidth} > ${root.clientWidth}`)
      for (const el of document.querySelectorAll<HTMLElement>('body *')) {
        const overflow = getComputedStyle(el).overflowX
        if (overflow !== 'auto' && overflow !== 'scroll') continue
        if (el.scrollWidth > el.clientWidth) found.push(`${el.tagName.toLowerCase()}: ${el.scrollWidth} > ${el.clientWidth}`)
      }
      return found
    })
    expect(sideways).toEqual([])
    const box = (await dialog.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(320)

    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(row).toBeVisible()
  })
})

test('a paused memory save offers a retry and clears the label after saving', async ({ page }) => {
  const title = 'Travel policy changes'
  await page.route('**/v0/threads', async (route) => {
    const response = await route.fetch()
    const body = await response.json()
    for (const chat of body.threads) {
      if (chat.title === title && chat.memory === 'pending') chat.memory_paused = true
    }
    await route.fulfill({ response, json: body })
  })
  await page.goto('/')
  const row = panel(page).locator('.chat-row').filter({ hasText: title })
  const menu = await openMenu(page, row)
  const retry = menu.getByRole('menuitem', { name: /Retry memory save/ })
  await expect(retry).toContainText('Auto-retry paused')
  await retry.click()
  await expect(row.getByRole('button', { name: 'Chat options' })).toBeDisabled()
  await expect(row.getByRole('link')).toBeVisible({ timeout: 10_000 })
  const saved = await openMenu(page, row)
  await expect(saved.getByRole('menuitem')).toHaveText(['Saved to memory', 'Pin chat', 'Delete'])
})
