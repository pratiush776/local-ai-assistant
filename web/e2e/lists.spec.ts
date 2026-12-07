import { join } from 'node:path'
import type { Locator, Page, Request, Route } from '@playwright/test'
import { expect, test } from './fixtures'

// A list in the island loads its next batch as it scrolls, and tells the backend which of
// its rows are on the screen; the chats panel's items show a hover; the menus open with
// their motion. Against the stand-in (mock/server.mjs): a search of Mail for "Garden
// Weekly" finds 30 emails and one for "subscribed" 240 (a list stops at 200); Reminders'
// Later tab holds 45; "What's on this month?" lists 50 events. A batch is 25.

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

const island = (page: Page, name: string) => page.getByRole('region', { name })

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

/** Types `text` in the message field, from the keyboard (no press lands outside the island). */
async function type(page: Page, text: string) {
  await page.getByLabel('Message Splash').focus()
  await page.keyboard.type(text)
}

/** Searches Mail for `query` and waits for its first batch, in a list of its own. */
async function search(page: Page, query: string) {
  await scroller(page).evaluate((list) => list.setAttribute('data-before', ''))
  const box = island(page, 'Mail').getByLabel('Search mail')
  await box.fill(query)
  await box.press('Enter')
  await expect(page.locator('.island-scroll[data-before]')).toHaveCount(0)
  await expect(rows(page)).toHaveCount(25)
}

/** The island's scrolling list. */
const scroller = (page: Page) => page.locator('.island-scroll').first()
/** The rows of the island's list, each marked with its number. */
const rows = (page: Page) => page.locator('.island-scroll [data-row]')
const numbers = (page: Page) => rows(page).evaluateAll((all) => all.map((row) => Number((row as HTMLElement).dataset.row)))
const range = (first: number, last: number) => Array.from({ length: last - first + 1 }, (_, i) => first + i)

/** Scrolls the list to its very end. */
const toEnd = (page: Page) => scroller(page).evaluate((box) => box.scrollTo({ top: box.scrollHeight }))
/** Scrolls the list so that row `n` is at its top. */
const toRow = (page: Page, n: number) =>
  scroller(page).evaluate((box, n) => {
    const row = box.querySelector(`[data-row="${n}"]`)!
    box.scrollTo({ top: box.scrollTop + row.getBoundingClientRect().top - box.getBoundingClientRect().top })
  }, n)

/** The rows of the list at least half of which show in its scrolling box. */
const visible = (page: Page) =>
  scroller(page).evaluate((box) => {
    const area = box.getBoundingClientRect()
    const shown = [...box.querySelectorAll<HTMLElement>('[data-row]')]
      .filter((row) => {
        const edges = row.getBoundingClientRect()
        return Math.min(edges.bottom, area.bottom) - Math.max(edges.top, area.top) >= edges.height / 2
      })
      .map((row) => Number(row.dataset.row))
    return { first: Math.min(...shown), last: Math.max(...shown) }
  })

interface Click {
  action: string
  version?: number
  first?: number
  last?: number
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

/** Holds every `more` from now on until `release`. */
async function holdMore(page: Page) {
  const held: Route[] = []
  const handler = async (route: Route) => {
    if ((route.request().postDataJSON() as Click).action !== 'more') return route.fallback()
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

/**
 * Records, in the page, each report of the rows on the screen as it is sent: its body, the
 * island's phase then, whether the island was still moving, and when.
 */
async function watchReports(page: Page) {
  await page.addInitScript(() => {
    const reports: unknown[] = []
    ;(window as unknown as { reports: unknown[] }).reports = reports
    const send = window.fetch
    window.fetch = function (input, init) {
      if (typeof init?.body === 'string' && init.body.includes('"action":"window"')) {
        const section = document.querySelector<HTMLElement>('.island')
        const layers = section ? [section, ...section.querySelectorAll('.island-face, .island-content, .island-eyes')] : []
        reports.push({
          body: JSON.parse(init.body),
          phase: document.querySelector('.island-wrap')?.getAttribute('data-phase'),
          moving: layers
            .flatMap((layer) => layer.getAnimations())
            .some((animation) => animation instanceof CSSTransition && animation.playState === 'running'),
          at: performance.now(),
        })
      }
      return send.call(this, input, init)
    }
  })
}

interface Report {
  body: Click & { first: number; last: number }
  phase: string
  moving: boolean
  at: number
}
const reports = (page: Page) => page.evaluate(() => (window as unknown as { reports: Report[] }).reports)

/** The version of each view the backend answered a click with, from now on. */
function versionsAnswered(page: Page): number[] {
  const versions: number[] = []
  page.on('response', async (response) => {
    const request = response.request()
    if (request.method() !== 'POST' || !/\/view$/.test(request.url()) || response.status() !== 200) return
    if ((request.postDataJSON() as Click).action === 'window') return
    const body = (await response.json().catch(() => null)) as { view?: { version: number } | null } | null
    if (body?.view) versions.push(body.view.version)
  })
  return versions
}

test('Mail asks for its next 25 once as its end comes near: the numbers go on, the place stays, the focus stays', async ({ page }) => {
  await openNewChat(page)
  const sent = viewsSent(page)
  await openApp(page, 'Mail')
  await grown(page)
  await search(page, 'Garden Weekly')
  const app = island(page, 'Mail')
  const box = app.getByLabel('Search mail')
  await expect(box).toBeFocused()

  const gate = await holdMore(page)
  await toEnd(page)
  await expect(app.getByText('Loading more…')).toBeVisible()
  await expect.poll(() => gate.held.length).toBe(1)
  // Scrolling on while it loads asks for nothing more.
  await scroller(page).evaluate((list) => list.scrollBy({ top: -120 }))
  await toEnd(page)
  await page.waitForTimeout(600)
  expect(asked(sent, 'more')).toEqual([{ action: 'more', version: expect.any(Number) }])

  const row25 = rows(page).nth(24)
  const before = (await row25.boundingBox())!.y
  await gate.release()
  await expect(rows(page)).toHaveCount(30)
  expect(await numbers(page)).toEqual(range(1, 30))
  expect((await row25.boundingBox())!.y).toBeCloseTo(before, 0)
  await expect(app.getByText('Loading more…')).toHaveCount(0)
  await expect(app.locator('p[aria-live="polite"]')).toHaveText('5 more emails loaded')
  await expect(box).toBeFocused()

  // The whole list is in: nothing more is asked for, and it closes with no line.
  await toEnd(page)
  await page.waitForTimeout(600)
  expect(asked(sent, 'more')).toHaveLength(1)
  await expect(app.getByText("That's the first 200.")).toHaveCount(0)
})

test('a long search loads batch by batch and stops at 200, with one line that says how to find older ones', async ({ page }) => {
  await openNewChat(page)
  const sent = viewsSent(page)
  await openApp(page, 'Mail')
  await grown(page)
  await search(page, 'subscribed')
  const app = island(page, 'Mail')
  for (let count = 50; count <= 200; count += 25) {
    await toEnd(page)
    await expect(rows(page)).toHaveCount(count)
  }
  await toEnd(page)
  await expect(app.getByText("That's the first 200. Search to find older ones.")).toBeVisible()
  await expect(app.getByText('Loading more…')).toHaveCount(0)
  expect(await numbers(page)).toEqual(range(1, 200))
  await page.waitForTimeout(600)
  expect(asked(sent, 'more')).toHaveLength(7)
})

test('a batch that did not load says so, offers to try again, and loads when asked', async ({ page }) => {
  await openNewChat(page)
  const sent = viewsSent(page)
  await openApp(page, 'Mail')
  await grown(page)
  await search(page, 'Garden Weekly')
  const app = island(page, 'Mail')
  let failures = 1
  await page.route(VIEW, async (route) => {
    if ((route.request().postDataJSON() as Click).action !== 'more' || failures-- <= 0) return route.fallback()
    await route.fulfill({ status: 502, json: { error: 'not_opened' } })
  })

  await toEnd(page)
  await expect(app.getByText('Could not reach Mail.')).toBeVisible()
  const retry = app.getByRole('button', { name: 'Try again' })
  await expect(retry).toBeVisible()
  await expect(app.getByText('Loading more…')).toHaveCount(0)
  // Never asked again by itself.
  await page.waitForTimeout(600)
  expect(asked(sent, 'more')).toHaveLength(1)

  await retry.click()
  await expect(rows(page)).toHaveCount(30)
  await expect(app.getByText('Could not reach Mail.')).toHaveCount(0)
  await expect(app.getByRole('button', { name: 'Try again' })).toHaveCount(0)
  expect(asked(sent, 'more')).toHaveLength(2)
})

test('a batch waits while a turn runs, with no failure, and loads once the turn ends; so does one the backend found busy', async ({ page }) => {
  const id = await openNewChat(page)
  const sent = viewsSent(page)
  await openApp(page, 'Mail')
  await grown(page)
  await search(page, 'subscribed')
  const app = island(page, 'Mail')

  // A turn of this page runs: the batch is not asked for until it ends.
  await type(page, 'Write slowly')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  await toEnd(page)
  await expect(app.getByText('Loading more…')).toBeVisible()
  await page.waitForTimeout(800)
  expect(asked(sent, 'more')).toHaveLength(0)
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(rows(page)).toHaveCount(50)
  expect(asked(sent, 'more')).toHaveLength(1)
  await expect(app.getByText(/Could not reach/)).toHaveCount(0)

  // A turn started elsewhere, which the page does not know of: the backend answers busy,
  // the page reads the chat, follows the turn, and asks again once it has ended.
  const elsewhere = page.request
    .post(`/v0/threads/${id}/messages`, { data: { text: 'Write slowly', client_id: 'elsewhere' } })
    .catch(() => null)
  await expect
    .poll(async () => ((await (await page.request.get(`/v0/threads/${id}`)).json()) as { running: boolean }).running)
    .toBe(true)
  await toEnd(page)
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  await expect(app.getByText('Loading more…')).toBeVisible()
  await expect(app.getByText(/Could not reach/)).toHaveCount(0)
  expect(asked(sent, 'more')).toHaveLength(2)
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(rows(page)).toHaveCount(75)
  expect(asked(sent, 'more')).toHaveLength(3)
  await expect(app.getByText(/Could not reach/)).toHaveCount(0)
  await elsewhere
})

test('a new list starts at its top; a batch keeps the place', async ({ page }) => {
  await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  await search(page, 'subscribed')
  await toEnd(page)
  await expect(rows(page)).toHaveCount(50)
  expect(await scroller(page).evaluate((box) => box.scrollTop)).toBeGreaterThan(0)
  await search(page, 'Garden Weekly')
  expect(await scroller(page).evaluate((box) => box.scrollTop)).toBe(0)

  await island(page, 'Mail').getByRole('button', { name: 'Switch app, current: Mail' }).click()
  await page.getByRole('menuitemradio', { name: 'Reminders' }).click()
  await grown(page)
  const app = island(page, 'Reminders')
  await app.getByRole('button', { name: 'Later', exact: true }).click()
  await expect(rows(page)).toHaveCount(25)
  await toEnd(page)
  await expect(rows(page)).toHaveCount(45)
  await app.getByRole('button', { name: 'This week', exact: true }).click()
  await app.getByRole('button', { name: 'Later', exact: true }).click()
  await expect(rows(page)).toHaveCount(25)
  expect(await scroller(page).evaluate((box) => box.scrollTop)).toBe(0)
})

test('Reminders and Calendar load more as they scroll, and a list that is whole closes with nothing', async ({ page }) => {
  await openNewChat(page)
  await openApp(page, 'Reminders')
  await grown(page)
  const reminders = island(page, 'Reminders')
  await reminders.getByRole('button', { name: 'Later', exact: true }).click()
  await expect(rows(page)).toHaveCount(25)
  await toEnd(page)
  await expect(rows(page)).toHaveCount(45)
  expect(await numbers(page)).toEqual(range(1, 45))
  await expect(reminders.locator('p[aria-live="polite"]')).toHaveText('20 more reminders loaded')
  await toEnd(page)
  await expect(reminders.getByText('Loading more…')).toHaveCount(0)
  await expect(reminders.getByText("That's the first 200.")).toHaveCount(0)

  await openNewChat(page)
  await type(page, "What's on this month?")
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText('You have 50 events in the next 30 days.')).toBeVisible()
  await grown(page)
  const calendar = island(page, 'Calendar')
  await expect(rows(page)).toHaveCount(25)
  await toEnd(page)
  await expect(rows(page)).toHaveCount(50)
  expect(await numbers(page)).toEqual(range(1, 50))
  await expect(calendar.locator('p[aria-live="polite"]')).toHaveText('25 more events loaded')
})

test.describe('the rows on the screen', () => {
  test.beforeEach(async ({ page }) => {
    await watchReports(page)
  })

  test('are told once the list is still and the island at rest, one report after a burst of scrolling, as they show', async ({ page }) => {
    await openNewChat(page)
    const versions = versionsAnswered(page)
    await openApp(page, 'Mail')
    await grown(page)
    // Opened from closed: the five latest are told once the island is open.
    await expect.poll(async () => (await reports(page)).length).toBe(1)
    expect((await reports(page))[0]!.body).toEqual({ action: 'window', first: 1, last: 5, version: versions.at(-1) })

    await search(page, 'subscribed')
    await toEnd(page)
    await expect(rows(page)).toHaveCount(50)
    await page.waitForTimeout(800)
    const before = (await reports(page)).length
    for (let step = 0; step < 10; step++) {
      await toRow(page, 14 + step)
      await page.waitForTimeout(40)
    }
    await page.waitForTimeout(1000)
    const after = await reports(page)
    expect(after).toHaveLength(before + 1)
    expect(after.at(-1)!.body).toEqual({ action: 'window', ...(await visible(page)), version: versions.at(-1) })
    expect(after.at(-1)!.body.first).toBe(23)
    // Never while the island moves, or anywhere but open.
    expect(after.every((report) => report.phase === 'open' && !report.moving)).toBe(true)
  })

  test('are told again after a batch, with its version, and none goes out for no change', async ({ page }) => {
    await openNewChat(page)
    const versions = versionsAnswered(page)
    await openApp(page, 'Mail')
    await grown(page)
    await search(page, 'Garden Weekly')
    await page.waitForTimeout(800)
    const before = (await reports(page)).length
    // Scrolled to the end: the batch comes, and what shows once it has is told, once.
    await toEnd(page)
    await expect(rows(page)).toHaveCount(30)
    await expect.poll(async () => (await reports(page)).length).toBe(before + 1)
    const last = (await reports(page)).at(-1)!
    expect(last.body.version).toBe(versions.at(-1))
    expect(last.body).toMatchObject(await visible(page))
    await page.waitForTimeout(800)
    expect(await reports(page)).toHaveLength(before + 1)
    await toEnd(page)
    await expect.poll(async () => (await reports(page)).at(-1)?.body.last).toBe(30)
    // Nothing moved: nothing more is told.
    const told = (await reports(page)).length
    await toEnd(page)
    await page.waitForTimeout(800)
    expect(await reports(page)).toHaveLength(told)
  })

  test('are not told while an email is open or the island is closed; going back tells them', async ({ page }) => {
    await openNewChat(page)
    await openApp(page, 'Mail')
    await grown(page)
    await search(page, 'Garden Weekly')
    await page.waitForTimeout(800)
    const before = (await reports(page)).length
    // Scrolled, then an email opened before the pause ends: nothing is told.
    await toRow(page, 6)
    await page.locator('#mail-row-7').click()
    await expect(page.locator('#mail-back')).toBeVisible()
    await page.waitForTimeout(800)
    await scroller(page).evaluate((box) => box.scrollBy({ top: 200 }))
    await page.waitForTimeout(800)
    expect(await reports(page)).toHaveLength(before)

    await page.locator('#mail-back').click()
    await expect.poll(async () => (await reports(page)).length).toBe(before + 1)
    await page.waitForTimeout(400)

    // Closed: nothing is told, though rows were on the screen as it closed.
    const open = (await reports(page)).length
    await toRow(page, 3)
    await island(page, 'Mail').getByRole('button', { name: 'Close Mail' }).click()
    await expect(page.locator('.island-wrap')).toHaveCount(0)
    await page.waitForTimeout(800)
    expect(await reports(page)).toHaveLength(open)
    expect((await reports(page)).every((report) => report.phase === 'open' && !report.moving)).toBe(true)
  })

  test('are told at once before a message is sent, and taken while a turn runs', async ({ page }) => {
    await openNewChat(page)
    const order: string[] = []
    page.on('request', (request) => {
      if (request.method() !== 'POST') return
      if (request.url().endsWith('/messages')) order.push('message')
      else if (request.url().endsWith('/view')) order.push((request.postDataJSON() as Click).action)
    })
    await openApp(page, 'Mail')
    await grown(page)
    await search(page, 'Garden Weekly')
    await page.waitForTimeout(800)

    // The message is typed, the list scrolled, and the message sent before the pause ends.
    await type(page, 'Write slowly')
    order.length = 0
    const scrolled = await scroller(page).evaluate(async (box) => {
      box.scrollBy({ top: 150 })
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))
      return performance.now()
    })
    await page.keyboard.press('Enter')
    await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
    expect(order.slice(0, 2)).toEqual(['window', 'message'])
    const flushed = (await reports(page)).at(-1)!
    expect(flushed.at - scrolled).toBeLessThan(300)
    expect(flushed.body).toMatchObject(await visible(page))

    // While the turn runs, a report is taken.
    const taken = page.waitForResponse(
      (response) => response.url().endsWith('/view') && (response.request().postDataJSON() as Click).action === 'window',
    )
    await toRow(page, 10)
    expect((await taken).status()).toBe(200)
    await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
    await page.getByRole('button', { name: 'Stop' }).click()
  })
})

test.describe('in a wide window', () => {
  const panel = (page: Page) => page.getByRole('navigation', { name: 'Conversations' })

  /** A chat with one answered message, opened. Returns its id. */
  async function answeredChat(page: Page, text: string): Promise<string> {
    const created = await page.request.post('/v0/threads')
    const { thread_id: id } = (await created.json()) as { thread_id: string }
    await page.request.post(`/v0/threads/${id}/messages`, { data: { text, client_id: `${id}-1` } })
    return id
  }

  const background = (target: Locator) => target.evaluate((element) => getComputedStyle(element).backgroundColor)
  const CLEAR = 'rgba(0, 0, 0, 0)'

  test('every item of the chats panel takes a faint tint under a hovering pointer, a stronger one pressed; the selected chat keeps its own', async ({ page }) => {
    const other = await answeredChat(page, 'Hello from the other chat')
    const id = await answeredChat(page, 'Hello from this chat')
    await page.goto(`/c/${id}`)
    const selected = panel(page).locator('.chat-row', { has: page.locator(`a[href="/c/${id}"]`) })
    const row = panel(page).locator('.chat-row', { has: page.locator(`a[href="/c/${other}"]`) })
    const newChat = panel(page).getByRole('button', { name: 'New chat' })
    const apps = panel(page).getByRole('button', { name: 'Apps' })
    await expect(selected).toBeVisible()
    const tint = await background(selected)
    expect(tint).not.toBe(CLEAR)

    for (const [name, item] of [
      ['New chat', newChat],
      ['Apps', apps],
      ['a chat', row],
    ] as const) {
      expect(await background(item), name).toBe(CLEAR)
      await item.hover()
      await expect.poll(() => background(item), { message: name }).not.toBe(CLEAR)
      await still(page)
      const hovered = await background(item)
      expect(hovered, name).not.toBe(tint)
      // Pressed, one step stronger: the whole tint. (Moved off before letting go: no click.)
      await page.mouse.down()
      await expect.poll(() => background(item), { message: name }).toBe(tint)
      await page.mouse.move(0, 0)
      await page.mouse.up()
      await page.keyboard.press('Escape')
      await expect(page.getByRole('menu')).toHaveCount(0)
      await expect.poll(() => background(item)).toBe(CLEAR)
    }
    await selected.getByRole('link').hover()
    await still(page)
    expect(await background(selected)).toBe(tint)

    // Only a pointer that can hover, and a fine one, ever shows it; it eases in.
    // Each rule that draws the hover or the press, with the conditions it sits in (nested
    // in it, or around it).
    const gates = await page.evaluate(() => {
      const found: string[] = []
      const walk = (rules: CSSRuleList, within: string[]) => {
        for (const rule of rules) {
          if (rule instanceof CSSStyleRule && /bg-tint\\\/50|has-\\\[\\>a\\:active\\\]/.test(rule.selectorText)) {
            found.push([...within, rule.cssText].join(' '))
          } else if (rule instanceof CSSMediaRule) walk(rule.cssRules, [...within, rule.conditionText])
          else if ('cssRules' in rule) walk((rule as CSSGroupingRule).cssRules, within)
        }
      }
      for (const sheet of document.styleSheets) walk(sheet.cssRules, [])
      return found
    })
    expect(gates.length).toBeGreaterThanOrEqual(2)
    for (const gate of gates) expect(gate).toContain('pointer: fine')
    expect(gates.filter((gate) => gate.includes('hover: hover')).length).toBeGreaterThanOrEqual(1)
    await row.hover()
    expect(await row.evaluate((element) => getComputedStyle(element).transitionProperty)).toContain('background-color')
  })
})

/** The popup's opacity and scale on each frame from the one it first shows on. */
async function framesOfNextMenu(page: Page, open: () => Promise<void>) {
  await page.evaluate(() => {
    const frames: { opacity: number; scale: number }[] = []
    ;(window as unknown as { frames: typeof frames }).frames = frames
    const scaleOf = (value: string) => (value === 'none' ? 1 : Number.parseFloat(value) / (value.endsWith('%') ? 100 : 1))
    const watch = new MutationObserver(() => {
      const menu = document.querySelector<HTMLElement>('[role="menu"]')
      if (!menu) return
      watch.disconnect()
      const sample = () => {
        const style = getComputedStyle(menu)
        frames.push({ opacity: Number(style.opacity), scale: scaleOf(style.scale) })
        if (frames.length < 24) requestAnimationFrame(sample)
      }
      requestAnimationFrame(sample)
    })
    watch.observe(document.body, { childList: true, subtree: true })
  })
  await open()
  await expect(page.getByRole('menu')).toBeVisible()
  await expect.poll(() => page.evaluate(() => (window as unknown as { frames: unknown[] }).frames.length)).toBe(24)
  return page.evaluate(() => (window as unknown as { frames: { opacity: number; scale: number }[] }).frames)
}

test('the Apps menus and the chat menu open from their button as they fade in; where motion is reduced they only fade', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: HEIGHT })
  await openNewChat(page)
  const menus: [string, () => Promise<void>][] = [
    ['Apps', () => page.getByRole('button', { name: 'Apps' }).click()],
    [
      'the chat menu',
      () => page.getByRole('navigation', { name: 'Conversations' }).getByRole('button', { name: 'Chat options' }).first().click(),
    ],
  ]
  for (const [name, open] of menus) {
    const frames = await framesOfNextMenu(page, open)
    expect(frames[0]!.opacity, name).toBeLessThan(0.5)
    expect(frames[0]!.scale, name).toBeLessThan(0.99)
    expect(frames.some((frame) => frame.opacity > 0.05 && frame.opacity < 0.95), name).toBe(true)
    expect(frames.at(-1), name).toEqual({ opacity: 1, scale: 1 })
    // Its first style is the same starting point, should the browser draw it only after the
    // menu's own first frame (@starting-style).
    // (Inside @starting-style, or with it nested in the rule.)
    const starts = await page.getByRole('menu').evaluate((menu) => {
      const rules: string[] = []
      const walk = (list: CSSRuleList, starting: boolean) => {
        for (const rule of list) {
          const inside = starting || rule.cssText.startsWith('@starting-style')
          if (rule instanceof CSSStyleRule && menu.matches(rule.selectorText)) {
            if (inside || rule.cssText.includes('@starting-style')) rules.push(rule.cssText)
          } else if ('cssRules' in rule) walk((rule as CSSGroupingRule).cssRules, inside)
        }
      }
      for (const sheet of document.styleSheets) walk(sheet.cssRules, false)
      return rules.join(' ')
    })
    expect(starts, name).toContain('opacity: 0')
    expect(starts, name).toContain('scale:')
    await page.keyboard.press('Escape')
    await expect(page.getByRole('menu')).toHaveCount(0)
  }

  await openApp(page, 'Mail')
  await grown(page)
  const switcher = await framesOfNextMenu(page, () =>
    island(page, 'Mail').getByRole('button', { name: 'Switch app, current: Mail' }).click(),
  )
  expect(switcher[0]!.opacity).toBeLessThan(0.5)
  expect(switcher[0]!.scale).toBeLessThan(0.99)
  expect(switcher.at(-1)).toEqual({ opacity: 1, scale: 1 })
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menu')).toHaveCount(0)

  // Where motion is reduced: a fade, nothing grows.
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/')
  const reduced = await framesOfNextMenu(page, () => page.getByRole('button', { name: 'Apps' }).click())
  expect(reduced.every((frame) => frame.scale === 1)).toBe(true)
  expect(reduced[0]!.opacity).toBeLessThan(0.5)
  expect(reduced.some((frame) => frame.opacity > 0.05 && frame.opacity < 0.95)).toBe(true)
  expect(reduced.at(-1)!.opacity).toBe(1)
})

test('screenshots: long lists, the end of a list, the sidebar hovered, the Apps menu opening, at 640, 390 and 1280', async ({ page }) => {
  test.setTimeout(180_000)
  // Beside the other screenshots of the web app, not in this run's own output folder.
  const screens = join(test.info().project.testDir, '..', 'test-results', 'apps-scroll')
  await page.emulateMedia({ colorScheme: 'light' })

  // The chats, each left at its state: a Mail search with the first 25, one at 200, and the
  // long Reminders and Calendar lists, loaded once.
  await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  await search(page, 'subscribed')
  const mail = page.url()

  await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  await search(page, 'subscribed')
  while ((await rows(page).count()) < 200) {
    const count = await rows(page).count()
    await toEnd(page)
    await expect.poll(() => rows(page).count()).toBeGreaterThan(count)
  }
  const ceiling = page.url()

  await openNewChat(page)
  await openApp(page, 'Reminders')
  await grown(page)
  await island(page, 'Reminders').getByRole('button', { name: 'Later', exact: true }).click()
  await expect(rows(page)).toHaveCount(25)
  await toEnd(page)
  await expect(rows(page)).toHaveCount(45)
  const reminders = page.url()

  await openNewChat(page)
  await type(page, "What's on this month?")
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText('You have 50 events in the next 30 days.')).toBeVisible()
  await grown(page)
  await toEnd(page)
  await expect(rows(page)).toHaveCount(50)
  const calendar = page.url()

  // A chat with no app open, for the chats panel.
  await openNewChat(page)
  await type(page, 'Hello there')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  const plain = page.url()

  const opened = async (address: string) => {
    await page.goto(address)
    await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
    await expect(rows(page).first()).toBeVisible()
    await still(page)
  }

  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: HEIGHT })

    // Mail: the end of the first 25 with the next batch on its way, then row 30 once it came.
    await opened(mail)
    const count = await rows(page).count()
    const gate = await holdMore(page)
    await toEnd(page)
    await expect(island(page, 'Mail').getByText('Loading more…')).toBeVisible()
    await still(page)
    await page.screenshot({ path: join(screens, `mail-loading-${width}.png`) })
    await gate.release()
    await expect(rows(page)).toHaveCount(count + 25)
    await toRow(page, 24)
    await still(page)
    await page.screenshot({ path: join(screens, `mail-row-30-${width}.png`) })

    await opened(ceiling)
    await toEnd(page)
    await expect(island(page, 'Mail').getByText("That's the first 200. Search to find older ones.")).toBeVisible()
    await still(page)
    await page.screenshot({ path: join(screens, `mail-ceiling-${width}.png`) })

    await opened(reminders)
    await toRow(page, 20)
    await still(page)
    await page.screenshot({ path: join(screens, `reminders-long-${width}.png`) })

    await opened(calendar)
    await toRow(page, 22)
    await still(page)
    await page.screenshot({ path: join(screens, `calendar-long-${width}.png`) })

    // The chats panel (the sheet, where the window is narrow): one chat selected, another
    // hovered.
    await page.goto(plain)
    await expect(page.getByLabel('Message Splash')).toBeVisible()
    if (width < 900) await page.getByRole('button', { name: 'Chats', exact: true }).click()
    const panel = page.getByRole('navigation', { name: 'Conversations' }).last()
    const other = panel.locator('.chat-row:not(.bg-tint)').first()
    await still(page)
    // By the mouse alone: nothing is scrolled to reach it.
    const spot = (await other.boundingBox())!
    await page.mouse.move(spot.x + spot.width / 3, spot.y + spot.height / 2)
    await still(page)
    await page.screenshot({ path: join(screens, `sidebar-hover-${width}.png`) })

    // The Apps menu, mid-opening, at a tenth of its speed: two frames.
    await page.goto('/')
    if (width < 900) await page.getByRole('button', { name: 'Chats', exact: true }).click()
    await still(page)
    const session = await page.context().newCDPSession(page)
    await session.send('Animation.enable')
    await session.send('Animation.setPlaybackRate', { playbackRate: 0.1 })
    await page.getByRole('button', { name: 'Apps' }).click()
    await page.waitForTimeout(250)
    await page.screenshot({ path: join(screens, `apps-menu-opening-1-${width}.png`) })
    await page.waitForTimeout(450)
    await page.screenshot({ path: join(screens, `apps-menu-opening-2-${width}.png`) })
    await session.send('Animation.setPlaybackRate', { playbackRate: 1 })
    await session.detach()
  }
})

test('screenshot: a Mail list scrolled to its middle, with the rows the page told', async ({ page }) => {
  await watchReports(page)
  await page.emulateMedia({ colorScheme: 'light' })
  await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  await page.setViewportSize({ width: 640, height: HEIGHT })
  await search(page, 'subscribed')
  await toEnd(page)
  await expect(rows(page)).toHaveCount(50)
  await toRow(page, 22)
  await expect
    .poll(async () => (await reports(page)).at(-1)?.body.first)
    .toBe(22)
  const told = (await reports(page)).at(-1)!.body
  expect(told).toMatchObject(await visible(page))
  console.log(`mail-window-middle-640: the page told rows ${told.first}–${told.last} of version ${told.version}`)
  await still(page)
  await page.screenshot({
    path: join(test.info().project.testDir, '..', 'test-results', 'apps-scroll', 'mail-window-middle-640.png'),
  })
})
