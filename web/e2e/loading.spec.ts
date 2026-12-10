import { join } from 'node:path'
import type { Locator, Page, Route } from '@playwright/test'
import { expect, test } from './fixtures'

// The button of a menu dips under a press as every other button does; a tab pressed or a
// search made shows at once that its list is on the way; an open email says its number
// alone. Against the stand-in (mock/server.mjs): Mail's Unread tab is long and its Starred
// tab holds two.

const WIDTHS = [640, 390, 1280]
const HEIGHT = 820

/** A new, empty chat, opened. Returns its id. */
async function openNewChat(page: Page): Promise<string> {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  await expect(page.getByLabel('Message Splash')).toBeVisible()
  return id
}

const island = (page: Page, name = 'Mail') => page.getByRole('region', { name })
const tab = (page: Page, name: string) => island(page).getByRole('group', { name: 'Lists' }).getByRole('button', { name, exact: true })

/** An app from the Apps menu of the docked panel, by mouse. */
async function openApp(page: Page, name: string) {
  await page.getByRole('button', { name: 'Apps' }).click()
  await page.getByRole('menuitem', { name }).click()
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

/** Mail, opened in a new chat. Returns the chat's id. */
async function openMail(page: Page): Promise<string> {
  const id = await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  return id
}

/** The island's scrolling list, and what holds its rows. */
const scroller = (page: Page) => page.locator('.island-scroll').first()
const holder = (page: Page) => page.locator('.island-scroll > div > div').first()
/** The rows of the island's list. */
const rows = (page: Page) => page.locator('.island-scroll [data-row]')
/** The polite region of the list. */
const live = (page: Page) => island(page).locator('p[aria-live="polite"]')

/** Whether `url` reads the first batch of a list: of tab `tab` (any tab: `true`), or a search. */
const listRead = (url: URL, ask: { tab: string | true } | { q: true }) =>
  /^\/v0\/apps\/[^/]+\/items$/.test(url.pathname) &&
  !url.searchParams.has('cursor') &&
  ('q' in ask ? url.searchParams.has('q') : ask.tab === true ? url.searchParams.has('tab') : url.searchParams.get('tab') === ask.tab)

/** The tabs and searches whose lists the page reads from now on, in order. */
function listsRead(page: Page): string[] {
  const read: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (request.method() !== 'GET' || !/^\/v0\/apps\/[^/]+\/items$/.test(url.pathname) || url.searchParams.has('cursor')) return
    read.push(url.searchParams.get('tab') ?? url.searchParams.get('q') ?? '')
  })
  return read
}

/** Holds every read of a list's first batch (a tab's, or a search's) from now on until `release`. */
async function hold(page: Page, ask: { tab: string | true } | { q: true }) {
  const held: Route[] = []
  const handler = async (route: Route) => {
    held.push(route)
  }
  const matches = (url: URL) => listRead(url, ask)
  await page.route(matches, handler)
  return {
    held,
    release: async () => {
      await page.unroute(matches, handler)
      for (const route of held.splice(0)) await route.fallback()
    },
  }
}

/** Records in the page each text of the island's list as it is drawn, with when (for flashes and order). */
async function watchList(page: Page) {
  await page.evaluate(() => {
    const seen: { text: string; at: number }[] = []
    ;(window as unknown as { seen: typeof seen }).seen = seen
    const box = document.querySelector('.island')!
    new MutationObserver((changes) => {
      for (const change of changes) {
        for (const node of change.addedNodes) {
          const text = node.textContent ?? ''
          if (text) seen.push({ text, at: performance.now() })
        }
      }
    }).observe(box, { childList: true, subtree: true, characterData: true })
  })
}
const seenTexts = (page: Page) =>
  page.evaluate(() => (window as unknown as { seen: { text: string; at: number }[] }).seen)

const opacity = (locator: Locator) => locator.evaluate((element) => getComputedStyle(element).opacity)
const scaleOf = (locator: Locator) => locator.evaluate((element) => getComputedStyle(element).scale)

/** Records in the page when `button` starts and ends its dip, and each pointer lifted. */
async function watchDips(button: Locator) {
  await button.evaluate((element) => {
    const log: { what: string; at: number }[] = []
    ;(window as unknown as { dips: typeof log }).dips = log
    new MutationObserver(() =>
      log.push({ what: element.hasAttribute('data-dipped') ? 'dip' : 'back', at: performance.now() }),
    ).observe(element, { attributes: true, attributeFilter: ['data-dipped'] })
    window.addEventListener('pointerup', () => log.push({ what: 'lifted', at: performance.now() }), true)
  })
}
const dips = (page: Page) => page.evaluate(() => (window as unknown as { dips: { what: string; at: number }[] }).dips)

/** Presses the middle of `button` with the mouse, and keeps it pressed. */
async function pressDown(page: Page, button: Locator) {
  const box = (await button.boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  await page.mouse.down()
}

test.describe('the button of a menu under a press', () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: HEIGHT })
  })

  test('Apps opens its menu on the press and dips all the same, held while the press is, and comes back after it', async ({ page }) => {
    await openNewChat(page)
    const apps = page.getByRole('button', { name: 'Apps' })
    await watchDips(apps)
    await pressDown(page, apps)
    // The menu opened on the press itself; Apps gives under it as the chats do.
    await expect(page.getByRole('menu')).toBeVisible()
    await expect.poll(() => scaleOf(apps)).toBe('0.97')
    await page.waitForTimeout(300)
    expect(await scaleOf(apps)).toBe('0.97')
    await page.mouse.up()
    await expect.poll(() => scaleOf(apps)).toBe('none')
    const [dip, lifted, back] = await dips(page)
    expect([dip?.what, lifted?.what, back?.what]).toEqual(['dip', 'lifted', 'back'])
    expect(lifted!.at - dip!.at).toBeGreaterThan(290)
    expect(back!.at - lifted!.at).toBeLessThan(50)
    await page.keyboard.press('Escape')
    await expect(page.getByRole('menu')).toHaveCount(0)
  })

  test('a quick click on Apps still dips it for the press motion’s time; Enter dips it once', async ({ page }) => {
    await openNewChat(page)
    const apps = page.getByRole('button', { name: 'Apps' })
    await watchDips(apps)
    await pressDown(page, apps)
    await page.mouse.up()
    await expect.poll(async () => (await dips(page)).length).toBe(3)
    const [dip, lifted, back] = await dips(page)
    expect([dip?.what, lifted?.what, back?.what]).toEqual(['dip', 'lifted', 'back'])
    expect(back!.at - dip!.at).toBeGreaterThanOrEqual(95)
    await expect(page.getByRole('menu')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByRole('menu')).toHaveCount(0)

    await apps.focus()
    await page.evaluate(() => (window as unknown as { dips: unknown[] }).dips.splice(0))
    await page.keyboard.press('Enter')
    await expect(page.getByRole('menu')).toBeVisible()
    await expect.poll(async () => (await dips(page)).map((entry) => entry.what)).toEqual(['dip', 'back'])
    const [down, up] = await dips(page)
    expect(up!.at - down!.at).toBeGreaterThanOrEqual(95)
    expect(up!.at - down!.at).toBeLessThan(250)
  })

  test('the app switcher at the head of the island dips under its press the same way', async ({ page }) => {
    await openMail(page)
    const switcher = island(page).getByRole('button', { name: 'Switch app, current: Mail' })
    await pressDown(page, switcher)
    await expect(page.getByRole('menu')).toBeVisible()
    await expect.poll(() => scaleOf(switcher)).toBe('0.97')
    await page.mouse.up()
    await expect.poll(() => scaleOf(switcher)).toBe('none')
    await page.keyboard.press('Escape')
  })

  test('an app chosen while the switcher is still dipped folds the island into its title at rest', async ({ page }) => {
    await openMail(page)
    const switcher = island(page).getByRole('button', { name: 'Switch app, current: Mail' })
    const section = page.locator('.island')
    const head = (await section.boundingBox())!
    const rest = (await island(page).locator('[data-island-title]').boundingBox())!
    // The moment it starts to fold (the switch waits on nothing, so it is over in a beat),
    // recorded in the page: whether the switcher was still dipped, and the box the pill
    // folds into, in the island's own pixels.
    await section.evaluate((element) => {
      const wrap = element.closest('.island-wrap')!
      const switcher = element.querySelector('[aria-label^="Switch app"]')!
      new MutationObserver((_, observer) => {
        if (wrap.getAttribute('data-phase') !== 'pill') return
        observer.disconnect()
        ;(window as unknown as { fold: unknown }).fold = {
          scale: getComputedStyle(switcher).scale,
          pill: ['--title-x', '--title-y', '--title-w', '--title-h'].map((name) =>
            parseFloat((element as HTMLElement).style.getPropertyValue(name)),
          ),
        }
      }).observe(wrap, { attributes: true, attributeFilter: ['data-phase'] })
    })
    await pressDown(page, switcher)
    await expect.poll(() => scaleOf(switcher)).toBe('0.97')
    await page.getByRole('menuitemradio', { name: 'Reminders' }).focus()
    await page.keyboard.press('Enter')
    const fold = await page.waitForFunction(() => (window as unknown as { fold?: { scale: string; pill: number[] } }).fold)
    const { scale, pill } = (await fold.jsonValue())!
    expect(scale).toBe('0.97')
    const expected = [rest.x - head.x, rest.y - head.y, rest.width, rest.height]
    pill.forEach((value, index) => expect(Math.abs(value - expected[index]!)).toBeLessThanOrEqual(0.5))
    await page.mouse.up()
    await expect(island(page, 'Reminders')).toBeVisible()
  })

  test('where motion is reduced, neither dips', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await openMail(page)
    for (const button of [
      page.getByRole('button', { name: 'Apps' }),
      island(page).getByRole('button', { name: 'Switch app, current: Mail' }),
    ]) {
      await pressDown(page, button)
      await expect(page.getByRole('menu')).toBeVisible()
      await expect(button).toHaveAttribute('data-dipped', '')
      expect(await scaleOf(button)).toBe('none')
      await page.mouse.up()
      await page.keyboard.press('Escape')
      await expect(page.getByRole('menu')).toHaveCount(0)
    }
  })
})

test.describe('a new list on its way', () => {
  test('the tab pressed is chosen at once; the rows stay, quiet, busy and out of reach; past 150 ms a quiet row says so', async ({ page }) => {
    await openMail(page)
    const gate = await hold(page, { tab: true })
    await watchList(page)
    const pressedAt = await page.evaluate(() => performance.now())
    await tab(page, 'Unread').click()

    await expect(tab(page, 'Unread')).toHaveAttribute('aria-pressed', 'true')
    await expect(tab(page, 'All')).toHaveAttribute('aria-pressed', 'false')
    expect(gate.held).toHaveLength(1)
    await expect(scroller(page)).toHaveAttribute('aria-busy', 'true')
    await expect.poll(() => opacity(holder(page))).toBe('0.45')
    await expect(rows(page)).toHaveCount(5)

    // Past 150 ms, a quiet row pinned under the tabs, above the rows; said once, politely.
    const loading = island(page).getByText('Loading…', { exact: true })
    await expect(loading).toBeVisible()
    const shownAt = (await seenTexts(page)).find((entry) => entry.text === 'Loading…')!.at
    expect(shownAt - pressedAt).toBeGreaterThanOrEqual(140)
    const tabs = (await island(page).getByRole('group', { name: 'Lists' }).boundingBox())!
    const row = (await loading.boundingBox())!
    const list = (await scroller(page).boundingBox())!
    expect(row.y).toBeGreaterThanOrEqual(tabs.y + tabs.height - 1)
    expect(row.y + row.height).toBeLessThanOrEqual(list.y + 1)
    await expect(live(page)).toHaveText('Loading Unread')

    // A row takes no press while it waits.
    const first = (await rows(page).first().boundingBox())!
    await page.mouse.click(first.x + first.width / 2, first.y + first.height / 2)
    await page.waitForTimeout(200)
    await expect(page.locator('#mail-back')).toHaveCount(0)

    await gate.release()
    await expect(island(page).getByRole('button', { name: /Insurance Desk/ })).toBeAttached()
    await expect(scroller(page)).not.toHaveAttribute('aria-busy')
    await expect(loading).toHaveCount(0)
    await expect.poll(() => opacity(holder(page))).toBe('1')
    expect(await scroller(page).evaluate((box) => box.scrollTop)).toBe(0)
  })

  test('an answer faster than 150 ms shows no flash of the wait', async ({ page }) => {
    await openMail(page)
    await page.route(
      (url) => listRead(url, { tab: 'starred' }),
      async (route) => {
        await new Promise((resolve) => setTimeout(resolve, 60))
        await route.fallback()
      },
    )
    await watchList(page)
    await tab(page, 'Starred').click()
    await expect(rows(page)).toHaveCount(2)
    await page.waitForTimeout(300)
    expect((await seenTexts(page)).filter((entry) => /Loading/.test(entry.text))).toEqual([])
    await expect(live(page)).toHaveText('')
  })

  test('presses in a row: only the last one wins, the answers before it are never drawn', async ({ page }) => {
    await openMail(page)
    const read = listsRead(page)
    const gate = await hold(page, { tab: true })
    await watchList(page)
    await tab(page, 'Unread').click()
    await tab(page, 'Starred').click()
    await expect(tab(page, 'Starred')).toHaveAttribute('aria-pressed', 'true')
    await expect(tab(page, 'Unread')).toHaveAttribute('aria-pressed', 'false')
    await expect.poll(() => gate.held.length).toBe(2)

    await gate.release()
    await expect(rows(page)).toHaveCount(2)
    await expect(island(page).getByRole('button', { name: /People Team/ })).toBeVisible()
    expect(read).toEqual(['unread', 'starred'])
    // The Unread list (it holds the insurance email) was never drawn.
    await page.waitForTimeout(300)
    expect((await seenTexts(page)).some((entry) => entry.text.includes('Insurance Desk'))).toBe(false)

    // Changing one's mind back to the list on the screen wins too.
    const again = await hold(page, { tab: 'unread' })
    await tab(page, 'Unread').click()
    await tab(page, 'Starred').click()
    await expect(tab(page, 'Starred')).toHaveAttribute('aria-pressed', 'true')
    await expect(scroller(page)).not.toHaveAttribute('aria-busy')
    await expect(rows(page)).toHaveCount(2)
    await again.release()
    await page.waitForTimeout(300)
    await expect(rows(page)).toHaveCount(2)
  })

  test('a list that could not be read: the tab stays chosen, the rows wake, and the line says so; another tab is read as ever', async ({ page }) => {
    await openMail(page)
    await page.route(
      (url) => listRead(url, { tab: 'unread' }),
      async (route) => {
        await new Promise((resolve) => setTimeout(resolve, 300))
        await route.fulfill({ status: 502, json: { error: 'unreachable' } })
      },
    )
    await tab(page, 'Unread').click()
    await expect(tab(page, 'Unread')).toHaveAttribute('aria-pressed', 'true')
    await expect(island(page).getByText('Loading…', { exact: true })).toBeVisible()
    // A failure is read again a few times before it is said.
    await expect(island(page).getByText('Could not reach Mail.')).toBeVisible({ timeout: 15_000 })
    await expect(tab(page, 'Unread')).toHaveAttribute('aria-pressed', 'true')
    await expect(scroller(page)).not.toHaveAttribute('aria-busy')
    await expect(island(page).getByText('Loading…', { exact: true })).toHaveCount(0)

    await tab(page, 'Starred').click()
    await expect(rows(page)).toHaveCount(2)
    await expect(island(page).getByText('Could not reach Mail.')).toHaveCount(0)
  })

  test('Reminders and Calendar wait for a new list the same way', async ({ page }) => {
    for (const [app, pressed, count] of [
      ['Reminders', 'Later', 25],
      ['Calendar', 'Tomorrow', 3],
    ] as const) {
      await openNewChat(page)
      await openApp(page, app)
      await grown(page)
      const gate = await hold(page, { tab: true })
      await island(page, app).getByRole('button', { name: pressed, exact: true }).click()
      await expect(island(page, app).getByRole('button', { name: pressed, exact: true })).toHaveAttribute('aria-pressed', 'true')
      await expect(scroller(page)).toHaveAttribute('aria-busy', 'true')
      await expect(island(page, app).getByText('Loading…', { exact: true })).toBeVisible()
      await expect(island(page, app).locator('p[aria-live="polite"]')).toHaveText(`Loading ${pressed}`)
      await gate.release()
      await expect(rows(page)).toHaveCount(count)
      await expect(scroller(page)).not.toHaveAttribute('aria-busy')
    }
  })

  test('a search says "Searching…" as it waits; the box and the tabs stay usable, and the last ask wins', async ({ page }) => {
    await openMail(page)
    const read = listsRead(page)
    const gate = await hold(page, { q: true })
    const box = island(page).getByLabel('Search mail')
    await box.fill('policy')
    await box.press('Enter')
    // The row under the tabs (the polite region, which says the same, is drawn after it).
    await expect(island(page).getByText('Searching…', { exact: true }).first()).toBeVisible()
    await expect(live(page)).toHaveText('Searching…')
    await expect(scroller(page)).toHaveAttribute('aria-busy', 'true')
    // The person changes their mind: the box takes more words, a tab takes a press, and its
    // list is drawn while the search is still on its way.
    await box.fill('policy in full')
    await expect(box).toHaveValue('policy in full')
    await tab(page, 'Starred').click()
    await expect(tab(page, 'Starred')).toHaveAttribute('aria-pressed', 'true')
    await expect(rows(page)).toHaveCount(2)
    // The search's answer, come late, is never drawn.
    await gate.release()
    await page.waitForTimeout(300)
    await expect(rows(page)).toHaveCount(2)
    await expect(tab(page, 'Starred')).toHaveAttribute('aria-pressed', 'true')
    await expect(scroller(page)).not.toHaveAttribute('aria-busy')
    expect(read).toEqual(['policy', 'starred'])
  })
})

test('an open email says its number alone; the way back is named after the list', async ({ page }) => {
  await openMail(page)
  await island(page).getByRole('button', { name: /Your order has shipped/ }).click()
  await expect(island(page).getByText('Email 3', { exact: true })).toBeVisible()
  await expect(island(page).getByRole('button', { name: 'Back to Latest' })).toBeVisible()
  await expect(island(page).getByText(/\d+ of \d+/)).toHaveCount(0)
})

test('screenshots: a tab on its way at 640, 390 and 1280; Apps mid-dip; "Email 3"', async ({ page }) => {
  test.setTimeout(120_000)
  // Beside the other screenshots of the web app, not in this run's own output folder.
  const screens = join(test.info().project.testDir, '..', 'test-results', 'apps-scroll-2')
  await page.emulateMedia({ colorScheme: 'light' })
  await page.setViewportSize({ width: 1280, height: HEIGHT })

  // Apps, held down: its menu open, Apps dipped.
  await openNewChat(page)
  const apps = page.getByRole('button', { name: 'Apps' })
  await pressDown(page, apps)
  await expect.poll(() => scaleOf(apps)).toBe('0.97')
  await page.screenshot({ path: join(screens, 'apps-dip-1280.png') })
  await page.mouse.up()
  await page.keyboard.press('Escape')

  // At each width a page of its own (a list read once is kept, and shows at once after),
  // opened where the Apps menu is docked.
  for (const width of WIDTHS) {
    await page.setViewportSize({ width: 1280, height: HEIGHT })
    await openMail(page)
    await page.setViewportSize({ width, height: HEIGHT })
    await expect(rows(page).first()).toBeVisible()
    await still(page)
    const gate = await hold(page, { tab: 'unread' })
    await tab(page, 'Unread').click()
    await expect(island(page).getByText('Loading…', { exact: true })).toBeVisible()
    await still(page)
    await page.screenshot({ path: join(screens, `tab-loading-${width}.png`) })
    await gate.release()
    await expect(scroller(page)).not.toHaveAttribute('aria-busy')
  }

  await page.setViewportSize({ width: 1280, height: HEIGHT })
  await openMail(page)
  await page.setViewportSize({ width: 640, height: HEIGHT })
  await island(page).getByRole('button', { name: /Your order has shipped/ }).click()
  await expect(island(page).getByText('Email 3', { exact: true })).toBeVisible()
  await still(page)
  await page.screenshot({ path: join(screens, 'email-3-640.png') })
})
