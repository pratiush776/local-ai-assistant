import { join } from 'node:path'
import type { Locator, Page, Request, Route } from '@playwright/test'
import { expect, test } from './fixtures'

// The button of a menu dips under a press as every other button does; a tab pressed or a
// search made shows at once that its list is on the way; an open email says its number
// alone; a Mail list shown from a page the backend kept is read again, and the newer list
// found there is taken, or offered where the person has scrolled. Against the stand-in
// (mock/server.mjs): Mail's Unread tab is long and its Starred tab holds two; a search for
// "library" (31 emails) is shown from a page kept a minute, and listed again behind it
// with a newly arrived email at its top; one for "Garden Weekly" (30) is fetched at once.

const VIEW = '**/v0/threads/*/view'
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

interface Click {
  action: string
  version?: number
  tab?: string
  query?: string
}

/** The bodies of the clicks (and reports) the page sends from now on. */
function viewsSent(page: Page): Click[] {
  const sent: Click[] = []
  page.on('request', (request: Request) => {
    if (request.method() === 'POST' && /\/v0\/threads\/[^/]+\/view$/.test(request.url())) {
      sent.push(request.postDataJSON() as Click)
    }
  })
  return sent
}
const asked = (sent: Click[], action: string) => sent.filter((click) => click.action === action)

/** The reads of chat `id` the page makes from now on, each with when it was made. */
function readsOf(page: Page, id: string): number[] {
  const reads: number[] = []
  page.on('request', (request: Request) => {
    if (request.method() === 'GET' && new URL(request.url()).pathname === `/v0/threads/${id}`) reads.push(Date.now())
  })
  return reads
}

/** Holds every click `action` from now on until `release`, which sends them on. */
async function hold(page: Page, action: string) {
  const held: Route[] = []
  const handler = async (route: Route) => {
    if ((route.request().postDataJSON() as Click).action !== action) return route.fallback()
    held.push(route)
  }
  await page.route(VIEW, handler)
  return {
    held,
    release: async () => {
      await page.unroute(VIEW, handler)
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
    const starts = await hold(page, 'start')
    await pressDown(page, switcher)
    await expect.poll(() => scaleOf(switcher)).toBe('0.97')
    await page.getByRole('menuitemradio', { name: 'Reminders' }).focus()
    await page.keyboard.press('Enter')
    await expect(page.locator('.island-wrap')).toHaveAttribute('data-folded', '')
    expect(await scaleOf(switcher)).toBe('0.97')
    // The box the pill folds into, in the island's own pixels.
    const pill = await section.evaluate((element) =>
      ['--title-x', '--title-y', '--title-w', '--title-h'].map((name) => parseFloat(element.style.getPropertyValue(name))),
    )
    const expected = [rest.x - head.x, rest.y - head.y, rest.width, rest.height]
    pill.forEach((value, index) => expect(Math.abs(value - expected[index]!)).toBeLessThanOrEqual(0.5))
    await page.mouse.up()
    await starts.release()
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
    const sent = viewsSent(page)
    const gate = await hold(page, 'tab')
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
    expect(asked(sent, 'open')).toEqual([])

    await gate.release()
    await expect(island(page).getByRole('button', { name: /Insurance Desk/ })).toBeAttached()
    await expect(scroller(page)).not.toHaveAttribute('aria-busy')
    await expect(loading).toHaveCount(0)
    expect(await opacity(holder(page))).toBe('1')
    expect(await scroller(page).evaluate((box) => box.scrollTop)).toBe(0)
  })

  test('an answer faster than 150 ms shows no flash of the wait', async ({ page }) => {
    await openMail(page)
    await page.route(VIEW, async (route) => {
      if ((route.request().postDataJSON() as Click).action !== 'tab') return route.fallback()
      await new Promise((resolve) => setTimeout(resolve, 60))
      await route.fallback()
    })
    await watchList(page)
    await tab(page, 'Starred').click()
    await expect(rows(page)).toHaveCount(2)
    await page.waitForTimeout(300)
    expect((await seenTexts(page)).filter((entry) => /Loading/.test(entry.text))).toEqual([])
    await expect(live(page)).toHaveText('')
  })

  test('presses in a row: only the last one wins, the answers before it are never drawn', async ({ page }) => {
    await openMail(page)
    const sent = viewsSent(page)
    const gate = await hold(page, 'tab')
    await watchList(page)
    await tab(page, 'Unread').click()
    await tab(page, 'Starred').click()
    await expect(tab(page, 'Starred')).toHaveAttribute('aria-pressed', 'true')
    await expect(tab(page, 'Unread')).toHaveAttribute('aria-pressed', 'false')
    // The second waits for the first one's answer.
    await page.waitForTimeout(300)
    expect(asked(sent, 'tab')).toHaveLength(1)

    await gate.release()
    await expect(rows(page)).toHaveCount(2)
    await expect(island(page).getByRole('button', { name: /People Team/ })).toBeVisible()
    const [unread, starred] = asked(sent, 'tab')
    expect([unread?.tab, starred?.tab]).toEqual(['unread', 'starred'])
    expect(starred!.version).toBe(unread!.version! + 1)
    // The Unread list (it holds the insurance email) was never drawn.
    expect((await seenTexts(page)).some((entry) => entry.text.includes('Insurance Desk'))).toBe(false)

    // Changing one's mind back to the list on the screen wins too.
    const again = await hold(page, 'tab')
    await tab(page, 'Unread').click()
    await tab(page, 'Starred').click()
    await again.release()
    await expect(tab(page, 'Starred')).toHaveAttribute('aria-pressed', 'true')
    await expect(scroller(page)).not.toHaveAttribute('aria-busy')
    await expect(rows(page)).toHaveCount(2)
    expect(asked(sent, 'tab').slice(2).map((click) => click.tab)).toEqual(['unread', 'starred'])
  })

  test('a list that could not be made: the tab goes back, the rows wake, and the line says so', async ({ page }) => {
    await openMail(page)
    await page.route(VIEW, async (route) => {
      if ((route.request().postDataJSON() as Click).action !== 'tab') return route.fallback()
      await new Promise((resolve) => setTimeout(resolve, 300))
      await route.fulfill({ status: 502, contentType: 'application/json', body: '{"error":"not_opened"}' })
    })
    await tab(page, 'Unread').click()
    await expect(tab(page, 'Unread')).toHaveAttribute('aria-pressed', 'true')
    await expect(island(page).getByText('Loading…', { exact: true })).toBeVisible()
    await expect(island(page).getByText('Could not reach Mail.')).toBeVisible()
    await expect(tab(page, 'All')).toHaveAttribute('aria-pressed', 'true')
    await expect(tab(page, 'Unread')).toHaveAttribute('aria-pressed', 'false')
    await expect(scroller(page)).not.toHaveAttribute('aria-busy')
    await expect(island(page).getByText('Loading…', { exact: true })).toHaveCount(0)
    await expect(rows(page)).toHaveCount(5)
  })

  test('a press that waits on one that fails still goes out, and wins', async ({ page }) => {
    await openMail(page)
    const sent = viewsSent(page)
    let first = true
    await page.route(VIEW, async (route) => {
      if ((route.request().postDataJSON() as Click).action !== 'tab' || !first) return route.fallback()
      first = false
      await new Promise((resolve) => setTimeout(resolve, 300))
      await route.fulfill({ status: 502, contentType: 'application/json', body: '{"error":"not_opened"}' })
    })
    await tab(page, 'Unread').click()
    await tab(page, 'Starred').click()
    await expect(rows(page)).toHaveCount(2)
    await expect(tab(page, 'Starred')).toHaveAttribute('aria-pressed', 'true')
    await expect(island(page).getByText('Could not reach Mail.')).toHaveCount(0)
    const [unread, starred] = asked(sent, 'tab')
    expect([unread?.tab, starred?.tab]).toEqual(['unread', 'starred'])
    // The failed one changed nothing: the next goes out on the same view.
    expect(starred!.version).toBe(unread!.version)
  })

  test('Reminders and Calendar wait for a new list the same way', async ({ page }) => {
    for (const [app, pressed, count] of [
      ['Reminders', 'Later', 25],
      ['Calendar', 'Tomorrow', 3],
    ] as const) {
      await openNewChat(page)
      await openApp(page, app)
      await grown(page)
      const gate = await hold(page, 'tab')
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
    const sent = viewsSent(page)
    const gate = await hold(page, 'search')
    const box = island(page).getByLabel('Search mail')
    await box.fill('policy')
    await box.press('Enter')
    // The row under the tabs (the polite region, which says the same, is drawn after it).
    await expect(island(page).getByText('Searching…', { exact: true }).first()).toBeVisible()
    await expect(live(page)).toHaveText('Searching…')
    await expect(scroller(page)).toHaveAttribute('aria-busy', 'true')
    // The person changes their mind: the box takes more words, a tab takes a press.
    await box.fill('policy in full')
    await expect(box).toHaveValue('policy in full')
    await tab(page, 'Starred').click()
    await expect(tab(page, 'Starred')).toHaveAttribute('aria-pressed', 'true')
    await expect(island(page).getByText('Loading…', { exact: true })).toBeVisible()
    await gate.release()
    await expect(rows(page)).toHaveCount(2)
    await expect(scroller(page)).not.toHaveAttribute('aria-busy')
    expect([...asked(sent, 'search'), ...asked(sent, 'tab')].map((click) => click.query ?? click.tab)).toEqual([
      'policy',
      'starred',
    ])
  })
})

test('an open email says its number alone; the way back is named after the list', async ({ page }) => {
  await openMail(page)
  await island(page).getByRole('button', { name: /Your order has shipped/ }).click()
  await expect(island(page).getByText('Email 3', { exact: true })).toBeVisible()
  await expect(island(page).getByRole('button', { name: 'Back to Latest' })).toBeVisible()
  await expect(island(page).getByText(/\d+ of \d+/)).toHaveCount(0)
})

test.describe('a Mail list from a page the backend kept', () => {
  /** Searches Mail for `query`, and waits for its first 25. */
  async function search(page: Page, query: string) {
    const box = island(page).getByLabel('Search mail')
    await box.fill(query)
    await box.press('Enter')
    await expect(rows(page)).toHaveCount(25)
  }
  const firstRow = (page: Page) => rows(page).first()

  test('is read again once, 1.5 s after it shows; the newer list takes its place from the top, its rows easing in', async ({ page }) => {
    const id = await openMail(page)
    const reads = readsOf(page, id)
    // Each list drawn: whether its rows came in on an opacity transition.
    await page.evaluate(() => {
      const eased: boolean[] = []
      ;(window as unknown as { eased: boolean[] }).eased = eased
      new MutationObserver((changes) => {
        for (const change of changes) {
          for (const node of change.addedNodes) {
            if (!(node instanceof HTMLElement) || !node.classList.contains('island-scroll')) continue
            const rowsHolder = node.querySelector(':scope > div > div')
            eased.push(!!rowsHolder?.getAnimations().some((a) => a instanceof CSSTransition && a.transitionProperty === 'opacity'))
          }
        }
      }).observe(document.querySelector('.island')!, { childList: true, subtree: true })
    })
    await search(page, 'library')
    const shownAt = Date.now()
    await expect(firstRow(page)).toContainText('Two books are due next week')

    await expect(firstRow(page)).toContainText('Your reserved book is ready to collect', { timeout: 4000 })
    expect(reads).toHaveLength(1)
    expect(reads[0]! - shownAt).toBeGreaterThan(1200)
    expect(await scroller(page).evaluate((box) => box.scrollTop)).toBe(0)
    expect(await page.evaluate(() => (window as unknown as { eased: boolean[] }).eased)).toEqual([false, true])
    await expect(island(page).getByRole('button', { name: /New mail/ })).toHaveCount(0)

    // Once: not read again.
    await page.waitForTimeout(2000)
    expect(reads).toHaveLength(1)
    // The page holds the newer list's version: its rows open.
    await firstRow(page).getByRole('button').click()
    await expect(island(page).getByRole('heading', { name: 'Your reserved book is ready to collect' })).toBeVisible()
    await expect(island(page).getByText('Email 1', { exact: true })).toBeVisible()
  })

  test('scrolled, the list being read stays, the newer one is offered, and "Show" takes it from the top', async ({ page }) => {
    const id = await openMail(page)
    const reads = readsOf(page, id)
    const sent = viewsSent(page)
    await search(page, 'library')
    await scroller(page).evaluate((box) => box.scrollTo({ top: 200 }))
    const show = island(page).getByRole('button', { name: 'New mail · Show' })
    await expect(show).toBeVisible({ timeout: 4000 })
    expect(reads).toHaveLength(1)
    const offeredAt = sent.length
    await expect(firstRow(page)).toContainText('Two books are due next week')
    expect(await scroller(page).evaluate((box) => box.scrollTop)).toBe(200)

    // Read on, to the very end: the list stays, nothing of it is reported, and no more of
    // it is asked for (the backend no longer holds it); its end says more is to come.
    await scroller(page).evaluate((box) => box.scrollTo({ top: box.scrollHeight }))
    await page.waitForTimeout(1200)
    await expect(show).toBeVisible()
    await expect(firstRow(page)).toContainText('Two books are due next week')
    await expect(rows(page)).toHaveCount(25)
    await expect(island(page).getByText('Loading more…')).toBeVisible()
    expect(sent.slice(offeredAt)).toEqual([])

    await show.click()
    await expect(firstRow(page)).toContainText('Your reserved book is ready to collect')
    expect(await scroller(page).evaluate((box) => box.scrollTop)).toBe(0)
    await expect(show).toHaveCount(0)
    expect(reads).toHaveLength(1)
  })

  test('scrolled after the backend listed it again: the refused report brings the newer list, offered', async ({ page }) => {
    const id = await openMail(page)
    const reads = readsOf(page, id)
    const sent = viewsSent(page)
    await search(page, 'library')
    const shownAt = Date.now()
    // The stand-in lists it again 0.6 s after it is shown; the person scrolls after that.
    await page.waitForTimeout(800)
    await scroller(page).evaluate((box) => box.scrollTo({ top: 200 }))
    const show = island(page).getByRole('button', { name: 'New mail · Show' })
    await expect(show).toBeVisible()
    // Read at the refusal, before the reread due 1.5 s after the list showed, and once.
    expect(reads).toHaveLength(1)
    expect(reads[0]! - shownAt).toBeLessThan(1500)
    expect(asked(sent, 'window').length).toBeGreaterThan(0)
    await expect(firstRow(page)).toContainText('Two books are due next week')
    expect(await scroller(page).evaluate((box) => box.scrollTop)).toBe(200)
    await page.waitForTimeout(1500)
    expect(reads).toHaveLength(1)
    await expect(show).toBeVisible()
  })

  test('a list Gmail gave just now is not read again', async ({ page }) => {
    const id = await openMail(page)
    const reads = readsOf(page, id)
    await search(page, 'Garden Weekly')
    await page.waitForTimeout(2500)
    expect(reads).toEqual([])
  })
})

test('screenshots: a tab on its way at 640, 390 and 1280; Apps mid-dip; "Email 3"; "New mail · Show"', async ({ page }) => {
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

  // The chats, opened where the Apps menu is docked, each shown later at its width.
  await openMail(page)
  const chat = page.url()
  await openMail(page)
  const opened = page.url()
  await openMail(page)
  const searched = page.url()
  /** Chat `address` at `width`, its island open and still. */
  const at = async (address: string, width: number) => {
    await page.setViewportSize({ width, height: HEIGHT })
    await page.goto(address)
    await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
    await expect(rows(page).first()).toBeVisible()
    await still(page)
  }
  let next = 'Unread'
  for (const width of WIDTHS) {
    await at(chat, width)
    const gate = await hold(page, 'tab')
    await tab(page, next).click()
    await expect(island(page).getByText('Loading…', { exact: true })).toBeVisible()
    await still(page)
    await page.screenshot({ path: join(screens, `tab-loading-${width}.png`) })
    await gate.release()
    await expect(scroller(page)).not.toHaveAttribute('aria-busy')
    next = next === 'Unread' ? 'All' : 'Unread'
  }

  await at(opened, 640)
  await island(page).getByRole('button', { name: /Your order has shipped/ }).click()
  await expect(island(page).getByText('Email 3', { exact: true })).toBeVisible()
  await still(page)
  await page.screenshot({ path: join(screens, 'email-3-640.png') })

  await at(searched, 640)
  const box = island(page).getByLabel('Search mail')
  await box.fill('library')
  await box.press('Enter')
  await expect(rows(page)).toHaveCount(25)
  await scroller(page).evaluate((list) => list.scrollTo({ top: 200 }))
  await expect(island(page).getByRole('button', { name: 'New mail · Show' })).toBeVisible({ timeout: 4000 })
  await still(page)
  await page.screenshot({ path: join(screens, 'new-mail-show-640.png') })
})
