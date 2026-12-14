import { join } from 'node:path'
import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// Knowledge's spaces in the island: the Spaces tab, a space made in place, opened, a memory
// filed into it from its own page and taken out again from the space's, the space archived,
// brought back and deleted, what was filed in it staying in Knowledge. Against the stand-in
// (mock/server.mjs), which starts each test with three spaces: Health (Dr. Okoye, two
// memories and 10K plan.pdf), Moving house (one memory) and Old flat (archived). Then the
// screenshots for the PM, under test-results/shots/.

const HEIGHT = 900
const DENTIST = 'Your dentist is Dr. Okoye at Harbor Dental.'

const app = (page: Page) => page.getByRole('region', { name: 'Knowledge' })
const heading = (page: Page) => page.locator('#item-heading')
const rows = (page: Page) => page.locator('.island-scroll [data-row]')
const tab = (page: Page, name: string) =>
  app(page).getByRole('group', { name: 'Lists' }).getByRole('button', { name, exact: true })
const row = (page: Page, title: string) => app(page).locator('[data-row] > button').filter({ hasText: title })
const button = (page: Page, name: string) => app(page).getByRole('button', { name, exact: true })
/** The quiet lines written into the chat on the screen. */
const quiet = (page: Page, line: string) => page.locator('main').getByText(line, { exact: true })

/** A new chat with one answered turn, opened: the quiet lines are written under it. */
async function openChat(page: Page) {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type('What are my reminders today?')
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText('You have 3 reminders today.')).toBeVisible()
}

/** Waits for the fonts and for every fade and morph to end. */
async function still(page: Page) {
  await page.evaluate(async () => {
    await document.fonts.ready
    const moving = document
      .getAnimations()
      .filter((animation) => animation.effect?.getComputedTiming().iterations !== Infinity)
    await Promise.all(moving.map((animation) => animation.finished.catch(() => {})))
  })
}

/** Waits for the island to fit what it holds: its height set from its content, its easing ended. */
async function fitted(page: Page) {
  await page.waitForFunction(() => {
    const island = document.querySelector<HTMLElement>('.island')
    const content = document.querySelector<HTMLElement>('.island-content')
    return !!island && !!content && island.style.getPropertyValue('--island-h') === `${content.offsetHeight}px`
  })
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))))
  await still(page)
}

/** Knowledge from the Apps menu, on its Spaces tab. */
async function openSpaces(page: Page) {
  const sheet = page.getByRole('button', { name: 'Chats', exact: true })
  if (await sheet.isVisible()) {
    await sheet.click()
    await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: 'Apps' }).click()
  } else {
    await page.getByRole('button', { name: 'Apps' }).click()
  }
  await page.getByRole('menuitem', { name: 'Knowledge' }).click()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await tab(page, 'Spaces').click()
  await expect(rows(page)).toHaveCount(3)
}

test('a space made, opened, a memory filed into it and taken out, archived, brought back and deleted', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: HEIGHT })
  await openChat(page)
  await openSpaces(page)
  await expect(rows(page).locator('> button')).toContainText(['Health', 'Moving house', 'Old flat'])
  await expect(row(page, 'Old flat')).toContainText('Archived · 1 thing')

  // Made in place: Escape first leaves the island open and the form closed.
  await button(page, 'New space').click()
  const name = app(page).getByLabel('Name', { exact: true })
  await expect(name).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(name).toHaveCount(0)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await expect(button(page, 'New space')).toBeFocused()
  await button(page, 'New space').click()
  await name.fill('health')
  await page.keyboard.press('Enter')
  await expect(app(page).getByText("There's already a space with that name.")).toBeVisible()
  await expect(name).toBeFocused()
  await name.fill('Running')
  await app(page).getByLabel("What it's for").fill('Training for the 10K')
  await page.keyboard.press('Enter')
  await expect(name).toHaveCount(0)
  await expect(quiet(page, 'You made the space Running.')).toBeVisible()
  await expect(rows(page)).toHaveCount(4)
  await expect(rows(page).first()).toContainText('Running')
  await expect(rows(page).first()).toContainText('Nothing filed · Training for the 10K')
  await expect(rows(page).first().locator('button')).toBeFocused()

  // A search of the tab reads the spaces alone, the tab staying chosen; cleared, all of them
  // are back, and so they are when the tab is pressed in the middle of one.
  const search = app(page).getByLabel('Search spaces')
  await search.fill('alder')
  await expect(rows(page)).toHaveCount(1)
  await expect(rows(page).first()).toContainText('Moving house')
  await expect(tab(page, 'Spaces')).toHaveAttribute('aria-pressed', 'true')
  await search.fill('')
  await expect(rows(page)).toHaveCount(4)
  await expect(search).toBeFocused()
  await search.fill('okoye')
  await expect(app(page).getByText('Nothing matches.')).toBeVisible()
  await tab(page, 'Spaces').click()
  await expect(rows(page)).toHaveCount(4)

  // Opened: its name, what it is for, nothing in it yet.
  await rows(page).first().locator('button').click()
  await expect(heading(page)).toHaveText('Running')
  await expect(heading(page)).toBeFocused()
  await expect(page.locator('#knowledge-back')).toContainText('Spaces')
  await expect(app(page).getByText('Training for the 10K')).toBeVisible()
  await expect(app(page).getByText('Nothing is filed here yet.')).toBeVisible()

  // A memory filed from its own page.
  await page.locator('#knowledge-back').click()
  await tab(page, 'Memories').click()
  await row(page, DENTIST).click()
  await expect(heading(page)).toHaveText(DENTIST)
  await expect(app(page).getByRole('heading', { name: 'Spaces' })).toBeVisible() // it is in Health
  await button(page, 'Add to a space').click()
  const toggle = button(page, 'Running')
  await expect(button(page, 'Health')).toHaveAttribute('aria-pressed', 'true')
  await expect(toggle).toBeFocused()
  await expect(toggle).toHaveAttribute('aria-pressed', 'false')
  await expect(button(page, 'Old flat')).toHaveCount(0) // archived: it takes no filing
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-pressed', 'true')
  await expect(quiet(page, 'You added a memory to Running.')).toBeVisible()
  await expect(app(page).locator('#knowledge-link-space-space-4')).toBeVisible() // its Spaces section
  await page.keyboard.press('Escape')
  await expect(button(page, 'Add to a space')).toBeFocused()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  // Seen in the space, by its link; taken out from there.
  await app(page).locator('#knowledge-link-space-space-4').click()
  await expect(heading(page)).toHaveText('Running')
  await expect(app(page).getByRole('heading', { name: 'Memories' })).toBeVisible()
  await expect(app(page).locator('#knowledge-link-memory-memory-1')).toContainText(DENTIST)
  await app(page).getByRole('button', { name: 'Take this memory out of Running' }).click()
  await expect(quiet(page, 'You took a memory out of Running.')).toBeVisible()
  await expect(app(page).getByText('Nothing is filed here yet.')).toBeVisible()

  // Archived and brought back.
  await button(page, 'Archive').click()
  await expect(quiet(page, 'You archived Running.')).toBeVisible()
  await expect(app(page).getByText('Archived', { exact: true })).toBeVisible()
  await button(page, 'Bring back').click()
  await expect(quiet(page, 'You brought Running back.')).toBeVisible()
  await expect(button(page, 'Archive')).toBeVisible()

  // Deleted, asked in place first; Escape keeps it.
  await button(page, 'Delete').click()
  await expect(button(page, 'Delete')).toBeFocused()
  await expect(app(page).getByRole('group', { name: "Delete this space? What's filed in it stays in Knowledge." })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(app(page).getByRole('group', { name: /Delete this space/ })).toHaveCount(0)
  await button(page, 'Delete').click()
  await button(page, 'Delete').click()
  await expect(quiet(page, 'You deleted the space Running.')).toBeVisible()
  // Back to the memory it was opened from, which stays.
  await expect(heading(page)).toHaveText(DENTIST)
  await expect(app(page).locator('#knowledge-link-space-space-4')).toHaveCount(0)
})

test('screenshots: the Spaces tab, Health opened, the form open, a memory adding to a space', async ({ page }) => {
  test.setTimeout(120_000)
  const shots = join(test.info().project.outputDir, 'shots')
  const shoot = async (name: string, width = 1280, scheme: 'light' | 'dark' = 'light') => {
    await page.emulateMedia({ colorScheme: scheme })
    await page.setViewportSize({ width, height: HEIGHT })
    await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
    await fitted(page)
    // Nothing in the page or the island scrolls sideways (but a narrow island's tabs).
    const sideways = await page.evaluate(() =>
      [document.documentElement, ...document.querySelectorAll('.island-scroll, .island-content')]
        .filter((element) => element.scrollWidth > element.clientWidth + 1)
        .map((element) => element.className),
    )
    expect(sideways, `${name} at ${width}`).toEqual([])
    await page.screenshot({ path: join(shots, `spaces-${name}-${width}-${scheme}.png`) })
  }
  await page.setViewportSize({ width: 1280, height: HEIGHT })
  await openChat(page)
  await openSpaces(page)
  await shoot('tab')
  await button(page, 'New space').click()
  await shoot('form')
  await page.keyboard.press('Escape')
  await row(page, 'Health').click()
  await expect(heading(page)).toHaveText('Health')
  await shoot('health')
  await shoot('health', 390)
  await shoot('health', 1280, 'dark')
  await shoot('health', 720)
  await page.emulateMedia({ colorScheme: 'light' })
  await page.setViewportSize({ width: 1280, height: HEIGHT })
  await app(page).getByText(DENTIST).click()
  await expect(heading(page)).toHaveText(DENTIST)
  await button(page, 'Add to a space').click()
  await expect(button(page, 'Health')).toHaveAttribute('aria-pressed', 'true')
  await shoot('add-to-space')
})
