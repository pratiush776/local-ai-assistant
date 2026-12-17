import { join } from 'node:path'
import type { Locator, Page } from '@playwright/test'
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

/**
 * How tall the area is where a press lands on `tag`, through the middle of the chip, in
 * pixels: the chip and the unseen room above and below it that is its target too.
 */
async function targetReach(tag: Locator): Promise<number> {
  await tag.scrollIntoViewIfNeeded()
  return tag.evaluate((el) => {
    const box = el.getBoundingClientRect()
    const x = box.left + box.width / 2
    let reach = 0
    for (let y = Math.floor(box.top - box.height); y <= box.bottom + box.height; y += 1) {
      if (document.elementFromPoint(x, y)?.closest('button') === el) reach += 1
    }
    return reach
  })
}

/** The heights of the label's row and of one chip, in pixels: one line when they are about equal. */
async function rowHeights(page: Page): Promise<{ row: number; chip: number }> {
  const list = tags(page)
  const row = (await list.boundingBox())?.height ?? 0
  const chip = (await list.getByRole('button').first().boundingBox())?.height ?? 0
  return { row, chip }
}

/** The six sources of an answer the stand-in has none of: two cited, four read, one name far too long. */
const SIX = [
  { n: 7, kind: 'mail', name: "Mark's email", cited: true },
  { n: 12, kind: 'file', name: 'Garden plan.md', cited: true },
  { n: 20, kind: 'web', name: 'trails.example.org', cited: false },
  { n: 21, kind: 'web', name: 'a-very-long-page-name-about-island-trail-conditions.example.org', cited: false },
  { n: 22, kind: 'memory', name: 'Hikes with Mark', cited: false },
  { n: 23, kind: 'web', name: 'weather.example.com', cited: false },
].map((each) => ({ ...each, detail: null, text: 'A passage.', ref: null, url: null }))

/** Every chat the page loads comes with `SIX` as the sources of each turn that read any. */
async function sixSources(page: Page) {
  await page.route(
    (url) => /^\/v0\/threads\/[^/]+$/.test(url.pathname),
    async (route) => {
      if (route.request().method() !== 'GET') return route.fallback()
      const response = await route.fetch()
      const thread = await response.json()
      for (const turn of thread.turns) if (turn.sources?.length) turn.sources = SIX
      await route.fulfill({ response, json: thread })
    },
  )
}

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
    // Each tag is a small chip, 1.75rem tall, at the page's own size of a rem, and still a
    // whole 2.75rem target: a press just above or below the chip lands on it.
    const rem = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize))
    for (const tag of await tags(page).getByRole('button').all()) {
      const chip = await tag.boundingBox()
      expect(chip?.height ?? 0).toBeCloseTo(1.75 * rem, 0)
      expect(await targetReach(tag)).toBeGreaterThanOrEqual(2.75 * rem - 1)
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

/** The tags shown (a tag hidden at this width is not in the list's tree), as they are read out. */
const shownTags = async (page: Page) => tags(page).getByRole('button').evaluateAll((all) => all.map((el) => el.getAttribute('aria-label') ?? el.textContent))

test('folded, the tags keep to one line at every width: three from the wide switch up, two under it, then "+N"; opened, all of them, and "Fewer"', async ({ page }) => {
  await ask(page)
  const address = page.url()
  // The hike answer's three tags, beside the open panel at 1280: one line, all three shown.
  await page.setViewportSize({ width: 1280, height: 800 })
  await tags(page).getByRole('button', { name: "Source 1: Mark's email" }).click()
  await expect(aside(page, "Source 1: Mark's email")).toBeVisible()
  let { row, chip } = await rowHeights(page)
  expect(row).toBeCloseTo(chip, 0)
  expect(await shownTags(page)).toEqual(["Source 1: Mark's email", 'Source 2: Garden plan.md', 'Read: trails.example.org'])
  // Under the switch: two of them and "+1".
  await page.keyboard.press('Escape')
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await shownTags(page)).toEqual(["Source 1: Mark's email", 'Source 2: Garden plan.md', '1 more source'])
  ;({ row, chip } = await rowHeights(page))
  expect(row).toBeCloseTo(chip, 0)

  await sixSources(page)
  const rem = () => page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize))
  for (const [width, panel] of [
    [1280, false],
    [1280, true],
    // Just over the switch, beside the chats panel and the source's panel: the narrowest the row gets.
    [900, true],
    [720, false],
    [390, false],
    [320, false],
  ] as const) {
    await page.setViewportSize({ width, height: 844 })
    await page.goto(address)
    await expect(tags(page)).toBeVisible()
    if (panel) {
      await tags(page).getByRole('button', { name: "Source 1: Mark's email" }).click()
      await expect(aside(page, "Source 1: Mark's email")).toBeVisible()
    }
    const where = `${width}${panel ? ' beside the panel' : ''}`
    ;({ row, chip } = await rowHeights(page))
    expect(row, where).toBeCloseTo(chip, 0)
    expect(chip, where).toBeCloseTo(1.75 * (await rem()), 0)
    const wide = width >= 896 // the `wide` switch, 56rem at the browser's own text size
    expect(await shownTags(page), where).toEqual([
      "Source 1: Mark's email",
      'Source 2: Garden plan.md',
      ...(wide ? ['Read: trails.example.org', '3 more sources'] : ['4 more sources']),
    ])
    await expect(tags(page).getByRole('button', { name: wide ? '3 more sources' : '4 more sources' })).toHaveText(wide ? '+3' : '+4')
    // No chip spills past the list, nor the list past the column, nor the page sideways.
    const fits = await tags(page).evaluate((ul) => {
      const shown = [...ul.querySelectorAll('button')].filter((button) => button.getClientRects().length > 0)
      const last = shown[shown.length - 1].getBoundingClientRect()
      const list = ul.getBoundingClientRect()
      const row = ul.parentElement as HTMLElement
      const column = (row.parentElement as HTMLElement).getBoundingClientRect()
      return (
        last.right <= list.right + 0.5 &&
        list.right <= column.right + 0.5 &&
        document.documentElement.scrollWidth <= window.innerWidth
      )
    })
    expect(fits, where).toBe(true)
  }

  // A long name is cut, so its tag is never wider than 12rem; its whole name is read out.
  await page.setViewportSize({ width: 1280, height: 844 })
  await page.goto(address)
  const more = tags(page).getByRole('button', { name: '3 more sources' })
  await more.focus()
  await page.keyboard.press('Enter')
  const fewer = tags(page).getByRole('button', { name: 'Fewer' })
  await expect(fewer).toBeFocused()
  await expect(fewer).toHaveAttribute('aria-expanded', 'true')
  expect(await shownTags(page)).toHaveLength(7)
  const long = tags(page).getByRole('button', { name: 'Read: a-very-long-page-name-about-island-trail-conditions.example.org' })
  expect((await long.boundingBox())?.width ?? 0).toBeLessThanOrEqual(12 * (await rem()) + 0.5)
  expect(await long.locator('.truncate').evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(true)
  await page.keyboard.press('Enter')
  await expect(tags(page).getByRole('button', { name: '3 more sources' })).toBeFocused()
  expect(await shownTags(page)).toHaveLength(4)
})

test('screenshots: the tags of the hike answer at 1280 (panel closed and open), 720 and 390; six tags folded and opened at 1280', async ({ page }) => {
  const shots = join(test.info().project.outputDir, 'shots')
  await page.emulateMedia({ colorScheme: 'light' })
  await page.setViewportSize({ width: 1280, height: 800 })
  await ask(page)
  const address = page.url()
  const take = async (name: string) => {
    await settled(page)
    await page.screenshot({ path: join(shots, `${name}.png`) })
  }

  await expect(tags(page)).toBeVisible({ timeout: 15_000 })
  await take('tags-hike-1280')
  await tags(page).getByRole('button', { name: "Source 1: Mark's email" }).click()
  await expect(aside(page, "Source 1: Mark's email")).toBeVisible()
  await take('tags-hike-1280-panel')
  await page.keyboard.press('Escape')
  for (const width of [720, 390]) {
    await page.setViewportSize({ width, height: 844 })
    await page.goto(address)
    await expect(tags(page)).toBeVisible()
    await take(`tags-hike-${width}`)
  }

  await sixSources(page)
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.goto(address)
  await expect(tags(page)).toBeVisible()
  await take('tags-six-1280-folded')
  await tags(page).getByRole('button', { name: '3 more sources' }).click()
  await expect(tags(page).getByRole('button', { name: 'Fewer' })).toBeVisible()
  await take('tags-six-1280-opened')
})


test('verified search excerpts stay plain text and open their own source on both screen sizes', async ({ page }) => {
  await ask(page)
  const snippet = 'Fold a square sheet twice. [S99] <img src="invalid"> **Paper boat**'
  await page.route(
    (url) => /^\/v0\/threads\/[^/]+$/.test(url.pathname),
    async (route) => {
      if (route.request().method() !== 'GET') return route.fallback()
      const response = await route.fetch()
      const thread = await response.json()
      const turn = thread.turns.at(-1)
      turn.user = 'Search the web for paper boats.'
      turn.parts = [{ type: 'text', text: 'I found one web result. [S7]' }]
      turn.sources = [{
        n: 7, kind: 'web', name: 'folds.example.org', detail: 'Boat patterns',
        text: 'Boat patterns — ' + snippet, ref: null, url: 'https://folds.example.org/boats',
        cited: true, search_result: true,
      }]
      await route.fulfill({ response, json: thread })
    },
  )
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 830 })
    await page.reload()
    const list = main(page).getByRole('list', { name: 'Web search results' })
    const hit = list.getByRole('button')
    await expect(hit).toContainText(snippet)
    await expect(list.locator('sup, img, a, strong')).toHaveCount(0)
    expect(await list.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
    await hit.click()
    const panel = page.getByRole(width === 1280 ? 'complementary' : 'dialog', { name: 'Source 1: folds.example.org' })
    await expect(panel.locator('blockquote')).toContainText(snippet)
    await expect(panel.getByRole('link', { name: 'Open page' })).toHaveAttribute('href', 'https://folds.example.org/boats')
    await panel.getByRole('button', { name: 'Close' }).click()
    await expect(panel).toBeHidden()
  }
})
