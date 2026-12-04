import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// A chat's memory mark, its delete, its written name and its details, against the stand-in
// backend (mock/server.mjs). The fixture fails any test whose page asked another origin.

const unique = () => `${Date.now()}`

const panel = (page: Page) => page.getByRole('navigation', { name: 'Conversations' })

/** The list row whose link goes to `href`; a row's title changes when the chat is named. */
const rowByHref = (page: Page, href: string) =>
  panel(page).locator('.chat-row', { has: page.locator(`a[href="${href}"]`) })

const rowByTitle = (page: Page, title: string) =>
  panel(page).locator('.chat-row', { has: page.getByRole('link', { name: title }) })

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

  test('each row shows its memory mark, and a saved chat deletes after its warning', async ({ page }) => {
    await page.goto('/')
    const saved = rowByTitle(page, "Ideas for Maya's birthday")
    const pending = rowByTitle(page, "Saturday's hike")
    await expect(saved.getByRole('img', { name: 'Saved to memory' })).toHaveAttribute('title', 'Saved to memory')
    await expect(pending.getByRole('img', { name: 'Not in memory yet' })).toBeVisible()

    // Open it, so deleting it leaves for the new-chat screen.
    await saved.getByRole('link').click()
    await expect(page.getByRole('banner').getByRole('heading', { level: 1 })).toHaveText("Ideas for Maya's birthday")

    await saved.getByRole('button', { name: 'Delete chat' }).click()
    const dialog = page.getByRole('alertdialog')
    await expect(dialog.getByRole('heading')).toHaveText('Delete this chat?')
    await expect(dialog).toContainText(
      'The conversation is removed. What Splash learned from it stays in memory.',
    )
    await expect(dialog.getByRole('button')).toHaveText(['Cancel', 'Delete'])
    await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeFocused()

    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(dialog).toHaveCount(0)
    await expect(saved).toBeVisible()
    await expect(page).toHaveURL(/\/c\/[^/]+$/)

    await saved.getByRole('button', { name: 'Delete chat' }).click()
    await dialog.getByRole('button', { name: 'Delete', exact: true }).click()
    await expect(saved).toHaveCount(0)
    await expect(page).toHaveURL(/\/$/)
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  })

  test('a chat not in memory offers three buttons; saving first keeps the row muted until it goes', async ({ page }) => {
    const href = await answeredChat(page, `Keep this one for later ${unique()}`)
    const row = rowByHref(page, href)
    await expect(row.getByRole('img', { name: 'Not in memory yet' })).toBeVisible()

    await row.getByRole('button', { name: 'Delete chat' }).click()
    const dialog = page.getByRole('alertdialog')
    await expect(dialog.getByRole('heading')).toHaveText("This chat isn't in memory yet")
    await expect(dialog).toContainText(
      "Splash hasn't saved anything from this chat to memory. If you delete it now, nothing from it will be remembered.",
    )
    await expect(dialog.getByRole('button')).toHaveText([
      'Cancel',
      'Delete without saving',
      'Save to memory, then delete',
    ])

    await dialog.getByRole('button', { name: 'Save to memory, then delete' }).click()
    await expect(dialog).toHaveCount(0)
    await expect(page).toHaveURL(/\/$/) // it was the open chat
    await expect(row.getByRole('img', { name: 'Saving to memory' })).toBeVisible()
    await expect(row.getByRole('button', { name: 'Saving this chat to memory' })).toBeDisabled()
    await expect(row).toHaveCSS('color', 'rgb(95, 92, 87)') // `ink-muted`, light
    await expect(row).toHaveCount(0, { timeout: 10_000 })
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
    await expect(details).toContainText(/Context[\d,]+ of 16,384 tokens/)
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
    await row.getByRole('button', { name: 'Delete chat' }).click()
    const dialog = page.getByRole('alertdialog')
    await expect(dialog.getByRole('heading')).toHaveText("This chat isn't in memory yet")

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
