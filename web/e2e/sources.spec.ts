import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// The sources of an answer, against the stand-in backend (mock/server.mjs): its "hike"
// answer marks Mark's email and Garden plan.md with the model's tags [S7] and [S12], which the
// page shows as 1 and 2, in the text and on the tags under the answer, after a web page it
// read and did not cite; its "ferry" answer cites none of the two pages it read.

async function startChat(page: Page, message: string) {
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.fill(message)
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
}

const main = (page: Page) => page.getByRole('main')

const ask = (page: Page) => startChat(page, `What's the plan for the hike and the garden? ${Date.now()}`)

/** The island open, done growing (as island.spec.ts waits for it). */
async function grown(page: Page) {
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations({ subtree: true })
      .every((animation) => !(animation instanceof CSSTransition) || animation.playState !== 'running'),
  )
}

test('an answer with sources: markers hidden while it is written, then numbered, tags under it, the same after a reload', async ({ page }) => {
  await ask(page)
  const answer = main(page).locator('.answer')
  await expect(answer).toContainText('Mark suggests meeting')
  await expect(answer).not.toContainText('[S7]')
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })

  for (const reloaded of [false, true]) {
    if (reloaded) await page.reload()
    await expect(answer).not.toContainText('[')
    await expect(answer.locator('.source-mark')).toHaveText(['1', '2'])
    const tags = main(page).getByRole('list', { name: 'Sources' })
    // the cited ones numbered, then the page it read and did not cite, with no number
    await expect(tags.getByRole('listitem')).toHaveText(["1Mark's email", '2Garden plan.md', 'trails.example.org'])
    await expect(tags.getByRole('link', { name: 'Read: trails.example.org' })).toHaveAttribute('href', 'https://trails.example.org/island')
    // Each tag is a whole 2.75rem target, at the page's own size of a rem.
    const rem = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize))
    for (const tag of [...(await tags.getByRole('button').all()), ...(await tags.getByRole('link').all())]) {
      expect((await tag.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(2.75 * rem - 0.5)
    }
  }
})

test('an answer that cites none of what it read: its tags under a "Read" label, unnumbered, no marks', async ({ page }) => {
  await startChat(page, `When is the first ferry to the island? ${Date.now()}`)
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  for (const reloaded of [false, true]) {
    if (reloaded) await page.reload()
    await expect(main(page).locator('.answer .source-mark')).toHaveCount(0)
    const tags = main(page).getByRole('list', { name: 'Read' })
    await expect(tags.getByRole('listitem')).toHaveText(['ferries.example.com', 'harbor.example.org'])
    await expect(main(page).getByRole('list', { name: 'Sources' })).toHaveCount(0)
  }
})

test('a tag opens its item in the island; closing it gives the focus back to the tag', async ({ page }) => {
  await ask(page)
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  const tags = main(page).getByRole('list', { name: 'Sources' })

  const email = tags.getByRole('button', { name: "Source 1: Mark's email" })
  await email.focus()
  await page.keyboard.press('Enter')
  await grown(page)
  const mail = page.getByRole('region', { name: 'Mail' })
  await expect(mail.getByRole('button', { name: 'Switch app, current: Mail' })).toBeFocused()
  await expect(mail.getByText('Re: Hiking trip Saturday').first()).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await expect(email).toBeFocused()

  await tags.getByRole('button', { name: 'Source 2: Garden plan.md' }).click()
  await grown(page)
  await expect(page.getByRole('region', { name: 'Knowledge' }).getByText('Garden plan').first()).toBeVisible()
})

test('the copied answer has no markers', async ({ page }) => {
  // What Copy writes is kept on the page, not read back from the system clipboard.
  await page.addInitScript(() => {
    const copied: string[] = []
    Object.assign(window, { copied })
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: async (text: string) => void copied.push(text) },
    })
  })
  await ask(page)
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  await page.getByRole('button', { name: 'Copy answer' }).click()
  const [copied] = await page.evaluate(() => (window as unknown as { copied: string[] }).copied)
  expect(copied).toContain('at the island trailhead. Back by lunch')
  expect(copied).not.toMatch(/\[S\d/)
})
