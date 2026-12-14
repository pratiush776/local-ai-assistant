import { join } from 'node:path'
import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// The sources of an answer, against the stand-in backend (mock/server.mjs): its "hike"
// answer marks Mark's email and Garden plan.md with the model's tags [S7] and [S12], which the
// page shows as 1 and 2, in the text and on the tags under the answer, after a web page it
// read and did not cite; its "ferry" answer cites none of the two pages it read. A tag or a
// number opens the source's panel: beside the chat in a wide window, a sheet in a narrow one.

async function startChat(page: Page, message: string) {
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.fill(message)
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
}

const main = (page: Page) => page.getByRole('main')

/** The hike answer, finished. */
async function ask(page: Page) {
  await startChat(page, `What's the plan for the hike and the garden? ${Date.now()}`)
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
}

const tags = (page: Page) => main(page).getByRole('list', { name: 'Sources' })

/** The panel beside the chat, by how it is read out. */
const aside = (page: Page, name: string) => page.getByRole('complementary', { name })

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

/** Once the fonts are in and every fade is over, so a screenshot shows the page at rest. */
async function settled(page: Page) {
  await page.evaluate(async () => {
    await document.fonts.ready
    const fades = document
      .getAnimations()
      .filter((animation) => animation.effect?.getComputedTiming().iterations !== Infinity)
    await Promise.all(fades.map((animation) => animation.finished.catch(() => {})))
  })
}

test('an answer with sources: markers hidden while it is written, then numbered after the punctuation, tags under it, the same after a reload', async ({ page }) => {
  await startChat(page, `What's the plan for the hike and the garden? ${Date.now()}`)
  const answer = main(page).locator('.answer')
  await expect(answer).toContainText('Mark suggests meeting')
  await expect(answer).not.toContainText('[S7]')
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })

  for (const reloaded of [false, true]) {
    if (reloaded) await page.reload()
    await expect(answer).not.toContainText('[')
    await expect(answer.locator('.source-mark')).toHaveText(['1', '2'])
    // Each number sits after its sentence's period, as the boards draw it.
    await expect(answer).toContainText('at the island trailhead.1 Back by lunch')
    await expect(answer).toContainText('by the fence.2')
    // the cited ones numbered, then the page it read and did not cite, with no number
    await expect(tags(page).getByRole('listitem')).toHaveText(["1Mark's email", '2Garden plan.md', 'trails.example.org'])
    await expect(tags(page).getByRole('button')).toHaveCount(3)
    await expect(tags(page).getByRole('link')).toHaveCount(0)
    // Each tag is a whole 2.75rem target, at the page's own size of a rem.
    const rem = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize))
    for (const tag of await tags(page).getByRole('button').all()) {
      expect((await tag.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(2.75 * rem - 0.5)
    }
    // A number is a small pill raised 0.125rem off the line, as the boards draw it: not a
    // superscript's half line. Its number is 12px here, where the root is fluid.
    const number = answer.getByRole('button', { name: "Source 1: Mark's email" })
    const box = await number.boundingBox()
    expect(box?.height ?? 0).toBeCloseTo(1.25 * rem, 0)
    expect(await number.evaluate((el) => getComputedStyle(el.parentElement as Element).top)).toBe('0px')
    expect(parseFloat(await number.evaluate((el) => getComputedStyle(el).verticalAlign))).toBeCloseTo(0.125 * rem, 2)
    expect(parseFloat(await number.evaluate((el) => getComputedStyle(el).fontSize))).toBeCloseTo(12, 1)
  }
})

test('an answer that cites none of what it read: its tags under a "Read" label, unnumbered, no marks', async ({ page }) => {
  await startChat(page, `When is the first ferry to the island? ${Date.now()}`)
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  for (const reloaded of [false, true]) {
    if (reloaded) await page.reload()
    await expect(main(page).locator('.answer .source-mark')).toHaveCount(0)
    const read = main(page).getByRole('list', { name: 'Read' })
    await expect(read.getByRole('listitem')).toHaveText(['ferries.example.com', 'harbor.example.org'])
    await expect(main(page).getByRole('list', { name: 'Sources' })).toHaveCount(0)
  }
})

test("a tag opens its source's panel beside the chat: what Splash read, as text; Escape and Close give the focus back", async ({ page }) => {
  await ask(page)
  const email = tags(page).getByRole('button', { name: "Source 1: Mark's email" })
  await email.focus()
  await page.keyboard.press('Enter')

  const panel = aside(page, "Source 1: Mark's email")
  await expect(panel).toBeVisible()
  await expect(panel.getByRole('button', { name: 'Close' })).toBeFocused()
  await expect(panel.getByRole('heading', { level: 2 })).toHaveText("Mark's email")
  await expect(panel.getByText('Re: Hiking trip Saturday')).toBeVisible()
  await expect(panel.getByRole('heading', { level: 3 })).toHaveText('What Splash read')
  const passage = panel.locator('blockquote')
  // The passage as written, its line breaks kept and its address no link.
  expect(await passage.evaluate((el) => (el as HTMLElement).innerText)).toBe(
    'Yes! How about 8:00 at the island trailhead?\n\nThe forecast looks clear. Map: https://maps.example.com/trailhead\n\nMark',
  )
  await expect(panel.getByRole('link')).toHaveCount(0)
  await expect(panel.getByRole('button', { name: 'Open in Mail' })).toBeVisible()
  // Beside the chat: the conversation is still there, at its left.
  const chatBox = await main(page).boundingBox()
  const panelBox = await panel.boundingBox()
  expect((panelBox?.x ?? 0) >= (chatBox?.x ?? 0) + (chatBox?.width ?? 0)).toBe(true)
  // Its tag and its number are drawn pressed.
  await expect(email).toHaveAttribute('aria-pressed', 'true')
  await expect(main(page).locator('.answer').getByRole('button', { name: "Source 1: Mark's email" })).toHaveAttribute('aria-pressed', 'true')

  await page.keyboard.press('Escape')
  await expect(panel).toHaveCount(0)
  await expect(email).toBeFocused()
  await expect(email).toHaveAttribute('aria-pressed', 'false')

  // A number in the text opens the same kind of panel; another source takes its place.
  const number = main(page).locator('.answer').getByRole('button', { name: 'Source 2: Garden plan.md' })
  await number.click()
  const file = aside(page, 'Source 2: Garden plan.md')
  await expect(file).toBeVisible()
  await expect(file.getByText('The climbing roses go in the sunny bed by the fence.')).toBeVisible()
  await expect(file.getByRole('button', { name: 'Open in Knowledge' })).toBeVisible()

  const web = tags(page).getByRole('button', { name: 'Read: trails.example.org' })
  await web.click()
  const pagePanel = aside(page, 'Read: trails.example.org')
  await expect(pagePanel).toBeVisible()
  await expect(page.getByRole('complementary')).toHaveCount(1)
  await expect(pagePanel.getByRole('button', { name: 'Close' })).toBeFocused()
  await expect(pagePanel.getByText('Island trail conditions', { exact: true })).toBeVisible()
  const open = pagePanel.getByRole('link', { name: 'Open page' })
  await expect(open).toHaveAttribute('href', 'https://trails.example.org/island')
  await expect(open).toHaveAttribute('target', '_blank')
  await expect(open).toHaveAttribute('rel', 'noopener noreferrer')
  await expect(pagePanel.getByText('trails.example.org', { exact: true }).last()).toBeVisible()

  await pagePanel.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('complementary')).toHaveCount(0)
  await expect(web).toBeFocused()

  // Pressed again while its panel is open, a tag closes it.
  await web.click()
  await expect(pagePanel).toBeVisible()
  await web.click()
  await expect(page.getByRole('complementary')).toHaveCount(0)
})

test('Open in Mail closes the panel and opens the email in the island; closing the island gives the focus back to the tag', async ({ page }) => {
  await ask(page)
  const email = tags(page).getByRole('button', { name: "Source 1: Mark's email" })
  await email.click()
  await aside(page, "Source 1: Mark's email").getByRole('button', { name: 'Open in Mail' }).click()
  await expect(page.getByRole('complementary')).toHaveCount(0)
  await grown(page)
  const mail = page.getByRole('region', { name: 'Mail' })
  await expect(mail.getByRole('button', { name: 'Switch app, current: Mail' })).toBeFocused()
  await expect(mail.getByText('Re: Hiking trip Saturday').first()).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await expect(email).toBeFocused()

  await tags(page).getByRole('button', { name: 'Source 2: Garden plan.md' }).click()
  await aside(page, 'Source 2: Garden plan.md').getByRole('button', { name: 'Open in Knowledge' }).click()
  await grown(page)
  await expect(page.getByRole('region', { name: 'Knowledge' }).getByText('Garden plan').first()).toBeVisible()
})

test('a press in the panel keeps an open island open', async ({ page }) => {
  await ask(page)
  await tags(page).getByRole('button', { name: "Source 1: Mark's email" }).click()
  await aside(page, "Source 1: Mark's email").getByRole('button', { name: 'Open in Mail' }).click()
  await grown(page)
  await tags(page).getByRole('button', { name: 'Source 2: Garden plan.md' }).click()
  const file = aside(page, 'Source 2: Garden plan.md')
  await file.getByRole('heading', { level: 2 }).click()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
})

for (const width of [720, 390]) {
  test(`at ${width} wide the panel is a sheet: a dialog over a veil, closed by Close, Escape or the veil`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 })
    await ask(page)
    // A number in the text is never under the 12px floor.
    for (const number of await main(page).locator('.source-mark-number').all()) {
      expect(parseFloat(await number.evaluate((el) => getComputedStyle(el).fontSize))).toBeGreaterThanOrEqual(12)
    }
    const email = tags(page).getByRole('button', { name: "Source 1: Mark's email" })
    await email.click()
    const sheet = page.getByRole('dialog', { name: "Source 1: Mark's email" })
    await expect(sheet).toBeVisible()
    await expect(page.getByRole('complementary')).toHaveCount(0)
    await expect(sheet.getByRole('button', { name: 'Close' })).toBeFocused()
    await expect(sheet.getByRole('heading', { level: 3 })).toHaveText('What Splash read')
    await expect(sheet.getByRole('button', { name: 'Open in Mail' })).toBeVisible()
    // At the bottom of the window, nothing in it scrolling sideways.
    const box = await sheet.boundingBox()
    expect(Math.round((box?.y ?? 0) + (box?.height ?? 0))).toBeGreaterThan(844 - 20)
    expect(await sheet.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)

    await page.keyboard.press('Escape')
    await expect(sheet).toHaveCount(0)
    await expect(email).toBeFocused()

    await email.click()
    await expect(sheet).toBeVisible()
    await page.mouse.click(width / 2, 10)
    await expect(sheet).toHaveCount(0)
    await expect(email).toBeFocused()

    await email.click()
    await sheet.getByRole('button', { name: 'Close' }).click()
    await expect(sheet).toHaveCount(0)
    await expect(email).toBeFocused()

    // Open in Mail from the sheet: it closes and the island opens on the email.
    await email.click()
    await sheet.getByRole('button', { name: 'Open in Mail' }).click()
    await expect(sheet).toHaveCount(0)
    await grown(page)
    await expect(page.getByRole('region', { name: 'Mail' }).getByText('Re: Hiking trip Saturday').first()).toBeVisible()
  })
}

test('where motion is reduced, the sheet and the panel do not travel or fade: they are there at once', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await ask(page)
  const email = tags(page).getByRole('button', { name: "Source 1: Mark's email" })
  await email.click()
  const durations = (el: Element) => getComputedStyle(el).transitionDuration
  expect(await aside(page, "Source 1: Mark's email").evaluate(durations)).toMatch(/^0s(, 0s)*$/)
  await page.keyboard.press('Escape')
  await page.setViewportSize({ width: 390, height: 844 })
  await email.click()
  expect(await page.getByRole('dialog', { name: "Source 1: Mark's email" }).evaluate(durations)).toMatch(/^0s(, 0s)*$/)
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
  await page.getByRole('button', { name: 'Copy answer' }).click()
  const [copied] = await page.evaluate(() => (window as unknown as { copied: string[] }).copied)
  expect(copied).toContain('at the island trailhead. Back by lunch')
  expect(copied).not.toMatch(/\[S\d/)
})

test('screenshots: the panel beside the chat at 1280 (an email, a file; light and dark) and the sheet at 720 and 390', async ({ page }) => {
  const shots = join(test.info().project.outputDir, 'shots')
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.emulateMedia({ colorScheme: 'light' })
  await ask(page)
  const address = page.url()

  const take = async (name: string) => {
    await settled(page)
    await page.screenshot({ path: join(shots, `${name}.png`) })
  }

  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    await page.goto(address)
    await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
    await tags(page).getByRole('button', { name: "Source 1: Mark's email" }).click()
    await expect(aside(page, "Source 1: Mark's email")).toBeVisible()
    await take(`panel-1280-mail-${scheme}`)
    await tags(page).getByRole('button', { name: 'Source 2: Garden plan.md' }).click()
    await expect(aside(page, 'Source 2: Garden plan.md')).toBeVisible()
    await take(`panel-1280-file-${scheme}`)
  }

  await page.emulateMedia({ colorScheme: 'light' })
  for (const width of [720, 390]) {
    await page.setViewportSize({ width, height: 844 })
    await page.goto(address)
    await tags(page).getByRole('button', { name: "Source 1: Mark's email" }).click()
    await expect(page.getByRole('dialog', { name: "Source 1: Mark's email" })).toBeVisible()
    await take(`sheet-${width}-mail-light`)
  }
})
