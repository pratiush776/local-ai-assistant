import { join } from 'node:path'
import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// Knowledge's spaces in the island: the Spaces tab, a space made on its own screen, opened as a page
// (its trail, its cards, its foot), things added to it on a screen of their own, one taken
// out and put back with Undo, a memory's spaces set on its screen with a space made there,
// the space edited, archived, brought back and deleted, what was filed in it staying in
// Knowledge. Against the stand-in (mock/server.mjs), which starts each test with three
// spaces: Health (Dr. Okoye, three memories and 10K plan.pdf, five things, as the board has
// it), Moving house (Lease 2026.pdf and one memory) and Old flat (archived). Then the
// screenshots of the boards of Knowledge's pages for the lead, under test-results/shots/.

const HEIGHT = 900
const DENTIST = 'Your dentist is Dr. Okoye at Harbor Dental.'

const app = (page: Page) => page.getByRole('region', { name: 'Knowledge' })
const heading = (page: Page) => page.locator('#item-heading')
const screenName = (page: Page) => page.locator('#screen-heading')
const rows = (page: Page) => page.locator('.island-scroll [data-row]')
const tab = (page: Page, name: string) =>
  app(page).getByRole('group', { name: 'Lists' }).getByRole('button', { name, exact: true })
const row = (page: Page, title: string) => app(page).locator('[data-row] > button').filter({ hasText: title })
const button = (page: Page, name: string) => app(page).getByRole('button', { name, exact: true })
/** The trail, its steps that go back (in sight), one of them by its name, and where it ends. */
const trail = (page: Page) => app(page).getByRole('navigation', { name: 'Where you are' })
const steps = (page: Page) => trail(page).getByRole('button')
const step = (page: Page, name: string) => trail(page).getByRole('button', { name, exact: true })
const here = (page: Page) => trail(page).locator('[aria-current="page"]')
/** A row with a round tick, on a screen of a choice, by its title. */
const tick = (page: Page, title: string) => app(page).locator('li > button[aria-pressed]').filter({ hasText: title })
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
    await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: 'Apps', exact: true }).click()
  } else {
    await page.getByRole('button', { name: 'Apps', exact: true }).click()
  }
  await page.getByRole('menuitem', { name: 'Knowledge' }).click()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await tab(page, 'Spaces').click()
  await expect(rows(page)).toHaveCount(3)
}

test('a space made and opened as a page; things added on their own screen, one taken out and put back', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: HEIGHT })
  await openChat(page)
  await openSpaces(page)
  await expect(rows(page).locator('> button')).toContainText(['Health', 'Moving house', 'Old flat'])
  await expect(row(page, 'Old flat')).toContainText('Archived · 1 thing')

  // New space from the tab: its own screen in the list's place, under Knowledge › Spaces ›
  // New space. Escape goes back to the list, the island open, the focus on New space.
  await button(page, 'New space').click()
  await expect(screenName(page)).toHaveText('New space')
  await expect(steps(page)).toHaveText(['Knowledge', 'Spaces'])
  await expect(here(page)).toHaveText('New space')
  await expect(rows(page)).toHaveCount(0)
  const name = app(page).getByLabel('Name', { exact: true })
  await expect(name).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(name).toHaveCount(0)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await expect(rows(page)).toHaveCount(3)
  await expect(button(page, 'New space')).toBeFocused()
  // Escape with the focus on the trail goes back one step too, and never closes the island.
  await button(page, 'New space').click()
  await step(page, 'Spaces').focus()
  await page.keyboard.press('Escape')
  await expect(name).toHaveCount(0)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await expect(button(page, 'New space')).toBeFocused()
  // The Spaces step goes back to the list as well.
  await button(page, 'New space').click()
  await step(page, 'Spaces').click()
  await expect(rows(page)).toHaveCount(3)
  await expect(button(page, 'New space')).toBeFocused()
  await button(page, 'New space').click()
  await name.fill('health')
  await page.keyboard.press('Enter')
  await expect(app(page).getByText("There's already a space with that name.")).toBeVisible()
  await expect(name).toBeFocused()
  await name.fill('Running')
  await app(page).getByLabel("What it's for").fill('Training for the 10K')
  await page.keyboard.press('Enter')
  await expect(quiet(page, 'You made the space Running.')).toBeVisible()
  // Made: the new space opens.
  await expect(heading(page)).toHaveText('Running')
  await expect(heading(page)).toBeFocused()
  await expect(steps(page)).toHaveText(['Knowledge', 'Spaces'])
  await expect(here(page)).toHaveText('Running')
  await step(page, 'Spaces').click()
  await expect(rows(page)).toHaveCount(4)
  await expect(rows(page).first()).toContainText('Running')
  await expect(rows(page).first()).toContainText('Nothing filed · Training for the 10K')

  // A search of the tab reads the spaces alone, the tab staying chosen.
  const search = app(page).getByLabel('Search spaces')
  await search.fill('alder')
  await expect(rows(page)).toHaveCount(1)
  await expect(rows(page).first()).toContainText('Moving house')
  await expect(tab(page, 'Spaces')).toHaveAttribute('aria-pressed', 'true')
  await search.fill('')
  await expect(rows(page)).toHaveCount(4)

  // Opened: the trail the way it came, its name, what it is for, nothing in it yet.
  await rows(page).first().locator('button').click()
  await expect(heading(page)).toHaveText('Running')
  await expect(heading(page)).toBeFocused()
  await expect(steps(page)).toHaveText(['Knowledge', 'Spaces'])
  await expect(here(page)).toHaveText('Running')
  await expect(app(page).getByText('Training for the 10K')).toBeVisible()
  await expect(app(page).getByRole('heading', { name: 'In this space' })).toBeVisible()
  await expect(app(page).getByRole('button', { name: /^Remove / })).toHaveCount(0)

  // Add knowledge: its own screen, the trail ending in its name; Escape goes back, nothing sent.
  const add = app(page).getByRole('button', { name: 'Add knowledge to Running' })
  await add.click()
  await expect(screenName(page)).toHaveText('Add knowledge')
  await expect(screenName(page)).toBeFocused()
  await expect(steps(page)).toHaveText(['Knowledge', 'Spaces', 'Running'])
  await expect(here(page)).toHaveText('Add knowledge')
  await page.keyboard.press('Escape')
  await expect(heading(page)).toHaveText('Running')
  await expect(add).toBeFocused()
  // Escape on the trail of a screen goes back one step, the island staying open.
  await add.click()
  await step(page, 'Running').focus()
  await page.keyboard.press('Escape')
  await expect(heading(page)).toHaveText('Running')
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await expect(add).toBeFocused()

  await add.click()
  await expect(button(page, 'Add 0')).toHaveAttribute('aria-disabled', 'true')
  await button(page, 'Memories').click()
  await app(page).getByLabel('Search', { exact: true }).fill('dentist is')
  await expect(tick(page, DENTIST)).toHaveAttribute('aria-pressed', 'false')
  await tick(page, DENTIST).click()
  await expect(tick(page, 'Dr. Amara Okoye')).toHaveCount(0) // a person: not on the Memories chip
  await expect(tick(page, DENTIST)).toHaveAttribute('aria-pressed', 'true')
  await button(page, 'Add 1').click()
  await expect(heading(page)).toHaveText('Running')
  await expect(quiet(page, 'You added a memory to Running.')).toBeVisible()
  await expect(app(page).locator('#knowledge-link-memory-memory-1')).toContainText(DENTIST)
  await expect(add).toBeFocused()

  // What is in it already is ticked, dimmed, and says so.
  await add.click()
  await button(page, 'Memories').click()
  await app(page).getByLabel('Search', { exact: true }).fill('dentist is')
  await expect(tick(page, DENTIST)).toHaveAttribute('aria-disabled', 'true')
  await expect(tick(page, DENTIST)).toContainText('In this space')
  await button(page, 'Cancel').click()
  await expect(add).toBeFocused()

  // Taken out from the space's list, then put back with Undo.
  await app(page).getByRole('button', { name: 'Remove this memory from Running' }).click()
  await expect(quiet(page, 'You took a memory out of Running.')).toBeVisible()
  await expect(app(page).getByText('Removed from Running')).toBeVisible()
  const undo = app(page).getByRole('button', { name: 'Undo: put the memory back in Running' })
  await expect(undo).toBeFocused()
  await undo.click()
  await expect(app(page).getByText('Removed from Running')).toHaveCount(0)
  await expect(app(page).locator('#knowledge-link-memory-memory-1')).toBeFocused()
})

test('two windows choosing spaces cannot silently undo each other', async ({ page, context }) => {
  await openChat(page)
  const other = await context.newPage()
  await other.goto(page.url())
  const choose = 'Change the spaces this memory is in'
  for (const window of [page, other]) {
    await openSpaces(window)
    await row(window, 'Health').click()
    await app(window).locator('#knowledge-link-memory-memory-1').click()
    await button(window, choose).click()
    await expect(tick(window, 'Health')).toHaveAttribute('aria-pressed', 'true')
  }
  await tick(page, 'Health').click()
  await tick(other, 'Moving house').click()
  await button(other, 'Save').click()
  await expect(heading(other)).toHaveText(DENTIST)

  // Reading the item again on focus must not replace the original set behind our ticks.
  const refreshed = page.waitForResponse('**/v0/apps/knowledge/items/memory-1')
  await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')))
  await refreshed
  await button(page, 'Save').click()
  await expect(app(page).getByText('Spaces changed elsewhere. Review them and try again.')).toBeVisible()
  await button(page, choose).click()
  await expect(tick(page, 'Health')).toHaveAttribute('aria-pressed', 'true')
  await expect(tick(page, 'Moving house')).toHaveAttribute('aria-pressed', 'true')
  await tick(page, 'Health').click()
  await button(page, 'Save').click()
  await expect(heading(page)).toHaveText(DENTIST)
  await expect(app(page).locator('#knowledge-link-space-space-1')).toHaveCount(0)
  await expect(app(page).locator('#knowledge-link-space-space-2')).toContainText('Moving house')
})

test("a memory's spaces set on their screen, a space made there; a space edited, archived, brought back and deleted", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: HEIGHT })
  await openChat(page)
  await openSpaces(page)
  await row(page, 'Health').click()
  await expect(heading(page)).toHaveText('Health')
  await expect(app(page).getByRole('heading', { name: 'In this space · 5' })).toBeVisible()
  // One list: the person, then the memories, then the file.
  const held = app(page).locator('[id^="knowledge-link-"]')
  await expect(held).toHaveCount(5)
  await expect(held.first()).toContainText('Dr. Amara Okoye')
  await expect(held.last()).toContainText('10K plan.pdf')

  // A memory followed from the space: the trail goes through it.
  await app(page).locator('#knowledge-link-memory-memory-1').click()
  await expect(heading(page)).toHaveText(DENTIST)
  await expect(steps(page)).toHaveText(['Knowledge', 'Spaces', 'Health'])
  const change = app(page).getByRole('button', { name: 'Change the spaces this memory is in' })
  await change.click()
  await expect(screenName(page)).toHaveText('Spaces for this memory')
  await expect(here(page)).toHaveText('Spaces')
  await expect(tick(page, 'Health')).toHaveAttribute('aria-pressed', 'true')
  await expect(tick(page, 'Moving house')).toHaveAttribute('aria-pressed', 'false')
  await expect(tick(page, 'Old flat')).toHaveCount(0) // archived: it takes no filing
  await expect(button(page, 'Save')).toHaveAttribute('aria-disabled', 'true')

  // "New space…": a screen over this one; made, it is ticked here, nothing yet saved.
  await button(page, 'New space…').click()
  await expect(screenName(page)).toHaveText('New space')
  await expect(here(page)).toHaveText('New space')
  await expect(app(page).getByLabel('Name', { exact: true })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(screenName(page)).toHaveText('Spaces for this memory')
  await expect(button(page, 'New space…')).toBeFocused()
  await button(page, 'New space…').click()
  await app(page).getByLabel('Name', { exact: true }).fill('Garden')
  await button(page, 'Create').click()
  await expect(quiet(page, 'You made the space Garden.')).toBeVisible()
  await expect(screenName(page)).toHaveText('Spaces for this memory')
  await expect(tick(page, 'Garden')).toHaveAttribute('aria-pressed', 'true')
  await tick(page, 'Health').click()
  await expect(tick(page, 'Health')).toHaveAttribute('aria-pressed', 'false')
  await button(page, 'Save').click()
  await expect(heading(page)).toHaveText(DENTIST)
  await expect(quiet(page, 'You changed which spaces a memory is in.')).toBeVisible()
  await expect(change).toBeFocused()
  await expect(app(page).locator('#knowledge-link-space-space-4')).toContainText('Garden')
  await expect(app(page).locator('#knowledge-link-space-space-1')).toHaveCount(0)

  // Back by the trail to Health, which no longer holds it.
  await step(page, 'Health').click()
  await expect(heading(page)).toHaveText('Health')
  await expect(app(page).getByRole('heading', { name: 'In this space · 4' })).toBeVisible()

  // Edited on its own screen.
  await button(page, 'Edit').click()
  await expect(screenName(page)).toHaveText('Edit Health')
  await expect(here(page)).toHaveText('Edit')
  const about = app(page).getByLabel("What it's for")
  await expect(about).toHaveValue('Check-ups, my knee, and training for a 10K in April.')
  // Save waits for a field to differ, and is off again when it is as it was.
  await expect(button(page, 'Save')).toHaveAttribute('aria-disabled', 'true')
  await about.fill('Check-ups and my knee.')
  await expect(button(page, 'Save')).not.toHaveAttribute('aria-disabled')
  await about.fill('Check-ups, my knee, and training for a 10K in April.')
  await expect(button(page, 'Save')).toHaveAttribute('aria-disabled', 'true')
  await about.fill('Check-ups and my knee.')
  await button(page, 'Save').click()
  await expect(quiet(page, 'You changed what Health is about.')).toBeVisible()
  await expect(heading(page)).toHaveText('Health')
  await expect(app(page).getByText('Check-ups and my knee.')).toBeVisible()
  await expect(button(page, 'Edit')).toBeFocused()

  // Archived and brought back.
  await button(page, 'Archive').click()
  await expect(quiet(page, 'You archived Health.')).toBeVisible()
  await button(page, 'Bring back').click()
  await expect(quiet(page, 'You brought Health back.')).toBeVisible()
  await expect(button(page, 'Archive')).toBeVisible()

  // Deleted, asked in the foot first; Escape keeps it.
  await button(page, 'Delete').click()
  const asked = app(page).getByRole('group', { name: 'Delete Health?' })
  await expect(asked).toContainText('Its 4 things stay in Knowledge.')
  await expect(asked.getByRole('button', { name: 'Delete' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(asked).toHaveCount(0)
  await expect(button(page, 'Delete')).toBeFocused()
  await button(page, 'Delete').click()
  await asked.getByRole('button', { name: 'Delete' }).click()
  await expect(quiet(page, 'You deleted the space Health.')).toBeVisible()
  await expect(row(page, 'Health')).toHaveCount(0)
  await expect(row(page, 'Garden')).toBeVisible()
})

test('Undo refused says why and can be pressed again; put back but not read back, "Removed from" goes; Remove is never left off; Add knowledge stops at 50 ticked', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: HEIGHT })
  await openChat(page)
  await openSpaces(page)
  await row(page, 'Health').click()
  await expect(heading(page)).toHaveText('Health')
  const removes = app(page).getByRole('button', { name: /^Remove / })
  await expect(removes).toHaveCount(5)
  await removes.nth(1).click()
  await expect(app(page).getByText('Removed from Health')).toBeVisible()
  await expect(removes).toHaveCount(4)
  const undo = app(page).getByRole('button', { name: /^Undo: put / })

  // Refused: the foot says why; Undo and every Remove can be pressed again.
  const acting = (url: URL) => url.pathname.endsWith('/act')
  await page.route(acting, (route) => route.fulfill({ status: 409, json: { error: 'changed' } }))
  await undo.click()
  await expect(app(page).getByText('This space just changed. Look at it again.')).toBeVisible()
  await expect(app(page).getByText('Removed from Health')).toBeVisible()
  await expect(undo).not.toHaveAttribute('aria-disabled')
  for (const remove of await removes.all()) await expect(remove).not.toHaveAttribute('aria-disabled')
  await page.unroute(acting)

  // Put back, but the space read again after it does not hold it (as if taken out again
  // meanwhile): "Removed from" goes all the same, and nothing is left off.
  const asOpened = (url: URL) => url.pathname === '/v0/apps/knowledge/items/space-1'
  const without = await (await page.request.get('/v0/apps/knowledge/items/space-1')).json()
  await page.route(asOpened, (route) => route.fulfill({ json: without }))
  await undo.click()
  await expect(app(page).getByText('Removed from Health')).toHaveCount(0)
  await expect(undo).toHaveCount(0)
  await expect(removes).toHaveCount(4)
  for (const remove of await removes.all()) await expect(remove).not.toHaveAttribute('aria-disabled')
  await page.unroute(asOpened)

  // Add knowledge, over a list of 52 memories: at 50 ticked, the rows not ticked can not be
  // ticked, and nothing says so.
  const listing = (url: URL) => url.pathname === '/v0/apps/knowledge/items'
  const memories = Array.from({ length: 52 }, (_, at) => ({
    ref: { kind: 'memory', id: `memory-many-${at + 1}` },
    pos: at + 1,
    kind: 'memory',
    title: `Note ${at + 1} of 52`,
    line: '',
    date: null,
    progress: null,
  }))
  await page.route(listing, (route) => route.fulfill({ json: { rows: memories, next: null, what: 'everything' } }))
  await app(page).getByRole('button', { name: 'Add knowledge to Health' }).click()
  await expect(tick(page, 'Note 52 of 52')).toBeVisible()
  for (let n = 1; n <= 50; n += 1) await tick(page, `Note ${n} of 52`).click()
  await expect(button(page, 'Add 50')).toBeVisible()
  for (const n of [51, 52]) {
    await expect(tick(page, `Note ${n} of 52`)).toHaveAttribute('aria-disabled', 'true')
    await expect(tick(page, `Note ${n} of 52`)).toHaveAttribute('aria-pressed', 'false')
  }
  await tick(page, 'Note 51 of 52').click({ force: true })
  await expect(button(page, 'Add 50')).toBeVisible()
  await expect(tick(page, 'Note 51 of 52')).not.toContainText('In this space')
  // One unticked: the rest can be ticked again.
  await tick(page, 'Note 1 of 52').click()
  await expect(button(page, 'Add 49')).toBeVisible()
  await expect(tick(page, 'Note 51 of 52')).not.toHaveAttribute('aria-disabled')
  await page.unroute(listing)
})

test("leaving a tall page eases the island's edge: the box keeps its height until the clip has eased, then takes the cap", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  await openChat(page)
  await openSpaces(page)
  await row(page, 'Health').click()
  await expect(heading(page)).toHaveText('Health')
  await fitted(page)
  const cap = await page.evaluate(() => {
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
    return Math.min(0.62 * innerHeight, innerHeight - 14 * rem)
  })
  // The page is shown higher than the list's cap: the case where the box drops.
  expect(parseFloat(await page.locator('.island').evaluate((el: HTMLElement) => el.style.getPropertyValue('--island-h')))).toBeGreaterThan(cap + 50)

  // Each frame while it goes back: the box's height, and where the clip puts the edge.
  await page.evaluate(() => {
    const island = document.querySelector<HTMLElement>('.island')!
    const seen: { box: number; edge: number }[] = []
    ;(window as unknown as { seen: typeof seen }).seen = seen
    const frame = () => {
      const edge = /calc\(100% - ([\d.]+)px\)/.exec(getComputedStyle(island).clipPath)
      seen.push({ box: island.offsetHeight, edge: edge ? Number(edge[1]) : NaN })
      if (seen.length < 60) requestAnimationFrame(frame)
    }
    requestAnimationFrame(frame)
  })
  await step(page, 'Spaces').click()
  await expect(rows(page)).toHaveCount(3)
  await page.waitForFunction(() => (window as unknown as { seen: unknown[] }).seen.length >= 60)
  const seen = await page.evaluate(() => (window as unknown as { seen: { box: number; edge: number }[] }).seen)
  // The box never cuts the clip short: the shown edge is the clip's, and it eases.
  for (const { box, edge } of seen) expect(edge, JSON.stringify(seen)).toBeLessThanOrEqual(box + 0.5)
  // Settled, the box is the list's cap again.
  expect(seen.at(-1)!.box).toBeCloseTo(cap, 0)
})

test('the page fits each board: screenshots of every board at 720, the space page at 1280 and 390', async ({ page }) => {
  test.setTimeout(180_000)
  const shots = join(test.info().project.outputDir, 'shots')
  const shoot = async (board: string, width = 720) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : HEIGHT })
    // The pointer off the island, so no row is drawn hovered.
    await page.mouse.move(0, 0)
    await fitted(page)
    // Nothing in the page or the island scrolls sideways.
    const sideways = await page.evaluate(() =>
      [document.documentElement, ...document.querySelectorAll('.island-scroll, .island-content')]
        .filter((element) => element.scrollWidth > element.clientWidth + 1)
        .map((element) => element.className),
    )
    expect(sideways, `${board} at ${width}`).toEqual([])
    await page.screenshot({ path: join(shots, `kp-${board}-${width}.png`) })
  }
  /** Back to the page of the space open, by its step in the trail. */
  const toHealth = async () => {
    await page.setViewportSize({ width: 720, height: HEIGHT })
    await step(page, 'Health').click()
    await expect(heading(page)).toHaveText('Health')
  }
  // The boards are drawn in the light scheme.
  await page.emulateMedia({ colorScheme: 'light' })
  await page.setViewportSize({ width: 720, height: HEIGHT })
  await openChat(page)
  await openSpaces(page)
  // New space from the tab: the SpaceForm board, its trail Knowledge › Spaces › New space.
  await button(page, 'New space').click()
  await expect(screenName(page)).toHaveText('New space')
  await shoot('SpaceFormFromTab')
  await page.keyboard.press('Escape')
  await row(page, 'Health').click()
  await expect(heading(page)).toHaveText('Health')
  await shoot('Space')
  await shoot('Main')
  await shoot('Main', 1080)
  await shoot('SpaceWide', 1280)
  await shoot('SpacePhone', 390)
  await expect(trail(page).getByRole('button', { name: 'Back to Spaces' })).toBeVisible()
  await page.setViewportSize({ width: 720, height: HEIGHT })

  await button(page, 'Delete').click()
  await shoot('SpaceDelete')
  await page.keyboard.press('Escape')
  await button(page, 'Edit').click()
  await shoot('SpaceEdit')
  await page.keyboard.press('Escape')
  await app(page).getByRole('button', { name: 'Add knowledge to Health' }).click()
  // Three ticked, as the board has it.
  for (let n = 0; n < 3; n += 1) await app(page).locator('li > button[aria-pressed="false"]').first().click()
  await expect(button(page, 'Add 3')).toBeVisible()
  await shoot('AddKnowledge')
  await page.keyboard.press('Escape')
  await app(page).getByRole('button', { name: `Remove this memory from Health` }).first().click()
  await expect(app(page).getByText('Removed from Health')).toBeVisible()
  await shoot('SpaceRemoved')
  await app(page).getByRole('button', { name: /^Undo/ }).click()
  await expect(app(page).getByText('Removed from Health')).toHaveCount(0)

  await app(page).locator('#knowledge-link-memory-memory-1').click()
  await expect(heading(page)).toHaveText(DENTIST)
  await shoot('MemoryFromSpace')
  await app(page).getByRole('button', { name: 'Change the spaces this memory is in' }).click()
  await shoot('SpacesForThing')
  await button(page, 'New space…').click()
  await shoot('SpaceForm')
  await page.keyboard.press('Escape')
  await page.keyboard.press('Escape')
  await toHealth()

  await step(page, 'Knowledge').click()
  await tab(page, 'People').click()
  await row(page, 'Dr. Amara Okoye').click()
  await expect(heading(page)).toHaveText('Dr. Amara Okoye')
  await shoot('Person')

  await step(page, 'Knowledge').click()
  await app(page).getByLabel('Search people, memories and files').fill('the lease asks')
  await row(page, 'The lease asks').click()
  await shoot('Memory')

  await step(page, 'Knowledge').click()
  await tab(page, 'Files').click()
  await row(page, 'Lease 2026.pdf').click()
  await expect(app(page).getByRole('button', { name: 'Read all of Lease 2026.pdf' })).toBeVisible()
  await shoot('File')
  await app(page).getByRole('button', { name: 'Read all of Lease 2026.pdf' }).click()
  await expect(here(page)).toHaveText('Text')
  await shoot('ReadFile')
})
