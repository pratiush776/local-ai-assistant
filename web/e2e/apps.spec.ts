import { join } from 'node:path'
import type { Page, Request } from '@playwright/test'
import { expect, test } from './fixtures'

// The island holds any app: Mail, Reminders, Calendar and Clock, against the stand-in
// backend (mock/server.mjs). Each chat ticks its own copy of the stand-in's reminders:
// Today lists "Return the library book" (overdue), "Call the dentist" and "Submit the
// receipt"; Done lists "Water the plants" and "Send the photos to Tom".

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

/** Sends `text` from the keyboard, so no press lands outside the island, and waits for the answer. */
async function say(page: Page, text: string, answer: string | RegExp) {
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type(text)
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText(answer)).toBeVisible()
}

/**
 * The bodies of the clicks the page sends from now on. (The report of the rows on the
 * screen goes to the same route and is no click: lists.spec.ts covers it.)
 */
function clicksSent(page: Page): unknown[] {
  const sent: unknown[] = []
  page.on('request', (request: Request) => {
    if (request.method() === 'POST' && /\/v0\/threads\/[^/]+\/view$/.test(request.url())) {
      const body = request.postDataJSON() as { action: string }
      if (body.action !== 'window') sent.push(body)
    }
  })
  return sent
}

/** Records every phase the island passes through from now on, on the page. */
async function watchPhases(page: Page) {
  await page.evaluate(() => {
    const seen: string[] = []
    ;(window as unknown as { phases: string[] }).phases = seen
    const wrap = document.querySelector('.island-wrap')!
    seen.push(wrap.getAttribute('data-phase') ?? '')
    new MutationObserver(() => seen.push(wrap.getAttribute('data-phase') ?? '')).observe(wrap, {
      attributes: true,
      attributeFilter: ['data-phase'],
    })
  })
}

const phasesSeen = (page: Page) =>
  page.evaluate(() => (window as unknown as { phases: string[] }).phases)

const tick = (page: Page, text: string, done = false) =>
  island(page, 'Reminders').getByRole('button', { name: `Mark "${text}" as ${done ? 'not done' : 'done'}` })

/**
 * Ticks a row and waits for the backend's answer: the tick shows at once, before the
 * answer, so the row's own label no longer says it was answered.
 */
async function tickAnswered(page: Page, text: string, done = false) {
  const answered = page.waitForResponse(
    (response) => response.request().method() === 'POST' && /\/view$/.test(response.url()),
  )
  await tick(page, text, done).click()
  await answered
}

test('Apps lists the four apps; each opens in the island with its name, its close button and its rows', async ({ page }) => {
  await openNewChat(page)
  await page.getByRole('button', { name: 'Apps' }).click()
  await expect(page.getByRole('menuitem')).toHaveText(['Mail', 'Reminders', 'Calendar', 'Clock'])
  await page.keyboard.press('Escape')

  for (const [name, row] of [
    ['Reminders', 'Call the dentist'],
    ['Calendar', 'Dentist'],
    ['Clock', 'Submit the receipt'],
  ] as const) {
    await openNewChat(page)
    await openApp(page, name)
    await grown(page)
    const app = island(page, name)
    await expect(app.getByRole('heading', { level: 2 })).toHaveText(name)
    await expect(app.getByRole('button', { name: `Close ${name}` })).toBeVisible()
    await expect(app.getByText(row, { exact: true })).toBeVisible()
  }
})

test('Reminders: its tabs, an overdue row said in words, and the tick, done at once', async ({ page }) => {
  await openNewChat(page)
  const sent = clicksSent(page)
  await openApp(page, 'Reminders')
  await grown(page)
  const app = island(page, 'Reminders')
  await expect(app.getByRole('group', { name: 'Lists' }).getByRole('button')).toHaveText([
    'Today',
    'This week',
    'Later',
    'Done',
  ])
  await expect(app.getByRole('button', { name: 'Today', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(app.getByRole('listitem').first()).toContainText('Return the library book')
  await expect(app.getByRole('listitem').first()).toContainText('Overdue · ')
  await expect(app.getByRole('listitem').nth(1)).not.toContainText('Overdue')

  // A tick is done at once: no question; the row leaves Today, and the focus goes to the
  // tick of the row that took its number.
  await tickAnswered(page, 'Call the dentist')
  await expect(tick(page, 'Call the dentist')).toHaveCount(0)
  expect(sent.at(-1)).toMatchObject({ action: 'done', row: 2 })
  await expect(page.getByRole('button', { name: 'No', exact: true })).toHaveCount(0)
  await expect(tick(page, 'Submit the receipt')).toBeFocused()

  // It is under Done, its tick filled; ticked again, it leaves Done.
  await app.getByRole('button', { name: 'Done', exact: true }).click()
  await expect(tick(page, 'Call the dentist', true)).toBeVisible()
  await tickAnswered(page, 'Call the dentist', true)
  await expect(tick(page, 'Call the dentist', true)).toHaveCount(0)
  expect(sent.at(-1)).toMatchObject({ action: 'undone', row: 3 })
  await app.getByRole('button', { name: 'Today', exact: true }).click()
  await expect(tick(page, 'Call the dentist')).toBeVisible()
})

test('a row the assistant asks about is marked, and no tick or tab can be pressed until it is answered', async ({ page }) => {
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await grown(page)
  await say(page, 'Please delete reminder 2', "This can't be undone.")
  const app = island(page, 'Reminders')
  const rows = app.getByRole('listitem')
  await expect(rows.nth(1)).toContainText('Splash is asking about this one')
  await expect(app.getByText('Splash is asking about this one')).toHaveCount(1)
  for (const text of ['Return the library book', 'Call the dentist', 'Submit the receipt']) {
    await expect(tick(page, text)).toHaveAttribute('aria-disabled', 'true')
  }
  await expect(app.getByRole('button', { name: 'Done', exact: true })).toHaveAttribute('aria-disabled', 'true')

  await page.locator('main').getByRole('button', { name: 'No' }).click()
  await expect(page.locator('main').getByText("Okay, I'll keep it.")).toBeVisible()
  await expect(app.getByText('Splash is asking about this one')).toHaveCount(0)
  await expect(tick(page, 'Call the dentist')).not.toHaveAttribute('aria-disabled')
})

test('another app from the Apps menu takes the open one’s place through the pill, with no close; the open one again sends nothing', async ({ page }) => {
  const id = await openNewChat(page)
  const sent = clicksSent(page)
  await openApp(page, 'Mail')
  await grown(page)
  await watchPhases(page)

  await openApp(page, 'Reminders')
  await expect(island(page, 'Reminders')).toBeVisible()
  await expect(island(page, 'Reminders').getByRole('heading', { level: 2 })).toHaveText('Reminders')
  await grown(page)
  expect(await phasesSeen(page)).toEqual(['open', 'pill', 'open'])
  expect(sent).toEqual([{ action: 'start', app: 'mail' }, { action: 'start', app: 'reminders' }])
  const read = await page.request.get(`/v0/threads/${id}`)
  expect(((await read.json()) as { view: { app: string } }).view.app).toBe('reminders')
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')

  // Reminders again: it is open already, so nothing is sent and nothing moves.
  await openApp(page, 'Reminders')
  await page.waitForTimeout(400)
  expect(sent).toHaveLength(2)
  expect(await phasesSeen(page)).toEqual(['open', 'pill', 'open'])
})

test('the assistant opens Reminders out of Splash, then Calendar in its place, through the pill', async ({ page }) => {
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await grown(page)
  await expect(island(page, 'Reminders').getByText('Submit the receipt')).toBeVisible()
  await watchPhases(page)
  await say(page, "What's on tomorrow?", 'You have 3 events tomorrow.')
  const app = island(page, 'Calendar')
  await expect(app.getByRole('button', { name: 'Tomorrow', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(app.getByRole('listitem')).toHaveCount(3)
  await expect(app.getByRole('listitem').nth(1)).toContainText('11:30 AM–12:30 PM')
  await expect(app.getByRole('listitem').nth(1)).toContainText('The Thai place near the office')
  await grown(page)
  expect(await phasesSeen(page)).toEqual(['open', 'pill', 'open'])

  // Its tabs list again; the rows are not controls.
  await app.getByRole('button', { name: 'This week', exact: true }).click()
  await expect(app.getByRole('listitem')).toHaveCount(6)
  await expect(app.getByRole('listitem').getByRole('button')).toHaveCount(0)
})

test('Calendar’s times at 640 and 390: a day’s are a column, each on one line, the titles lined up; a week’s go under their titles, which keep the width', async ({ page }) => {
  const box = async (locator: ReturnType<Page['locator']>) => {
    const { x, y, width, height } = (await locator.boundingBox())!
    const line = await locator.evaluate((element) => parseFloat(getComputedStyle(element).lineHeight))
    return { x, y, right: x + width, bottom: y + height, lines: Math.round(height / line) }
  }
  const time = /\d:\d{2}/
  for (const width of [640, 390]) {
    await page.setViewportSize({ width, height: 820 })
    await openNewChat(page)
    await openAppFromChats(page, 'Calendar')
    await grown(page)
    const app = island(page, 'Calendar')
    const rows = app.getByRole('listitem')

    await app.getByRole('button', { name: 'Tomorrow', exact: true }).click()
    await expect(rows).toHaveCount(3)
    const day = []
    for (const [n, title] of ['Team stand-up', 'Lunch with Sarah', 'Happy hour'].entries()) {
      const row = rows.nth(n)
      day.push({ when: await box(row.getByText(time)), title: await box(row.getByText(title, { exact: true })) })
    }
    for (const { when, title } of day) {
      expect(when.lines, `${width}: one line`).toBe(1)
      expect(Math.abs(when.x - day[0].when.x), `${width}: the times line up`).toBeLessThan(0.5)
      expect(Math.abs(title.x - day[0].title.x), `${width}: the titles line up`).toBeLessThan(0.5)
      expect(title.x, `${width}: the title is after the widest time`).toBeGreaterThan(
        Math.max(...day.map((other) => other.when.right)),
      )
    }

    await app.getByRole('button', { name: 'This week', exact: true }).click()
    await expect(rows).toHaveCount(6)
    const titles = ['Dentist', 'Team stand-up', 'Lunch with Sarah', 'Happy hour', 'Pottery class with Maya', 'Board game night']
    for (const [n, name] of titles.entries()) {
      const row = rows.nth(n)
      await expect(row.getByText(time)).toHaveText(/^[A-Z][a-z]+day, [A-Z][a-z]+ \d{1,2}, /)
      const when = await box(row.getByText(time))
      const title = await box(row.getByText(name, { exact: true }))
      const edge = await box(row)
      expect(when.y, `${width}, ${name}: under its title`).toBeGreaterThanOrEqual(title.bottom - 0.5)
      expect(Math.abs(when.x - title.x), `${width}, ${name}: lined up with its title`).toBeLessThan(0.5)
      expect(when.right, `${width}, ${name}: inside the row`).toBeLessThanOrEqual(edge.right)
      expect(when.lines, `${width}, ${name}: two lines at most`).toBeLessThanOrEqual(2)
      expect(title.lines, `${width}, ${name}: the title is not squeezed`).toBe(1)
    }
  }
})

test('an app the backend does not have says it could not be reached, by name', async ({ page }) => {
  await openNewChat(page)
  await page.route('**/v0/threads/*/view', async (route) => {
    const body = route.request().postDataJSON() as { action: string; app?: string }
    if (body.action === 'start' && body.app === 'calendar') {
      await route.fulfill({ status: 422, json: { error: 'app' } })
    } else {
      await route.fallback()
    }
  })
  await openApp(page, 'Calendar')
  await expect(page.getByRole('status').filter({ hasText: 'Could not reach Calendar.' })).toBeVisible()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
})

test('an app the page does not know shows its name and one line, never a crash', async ({ page }) => {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.route(`**/v0/threads/${id}`, async (route) => {
    const response = await route.fetch()
    const thread = (await response.json()) as object
    await route.fulfill({
      response,
      json: { ...thread, view: { app: 'notes', version: 3, title: 'Recent', tabs: [], rows: [] } },
    })
  })
  await page.goto(`/c/${id}`)
  const app = island(page, 'Notes')
  await expect(app.getByRole('heading', { level: 2 })).toHaveText('Notes')
  await expect(app.getByText('Nothing to show.')).toBeVisible()
  await expect(app.getByRole('button', { name: 'Close Notes' })).toBeVisible()
})

test.describe('the Clock', () => {
  test.use({ locale: 'en-US', timezoneId: 'America/New_York' })

  test('shows the page’s own time and date, not the one the backend wrote, and turns with the page’s clock', async ({ page }) => {
    // Years from the backend's own time, early in a minute, so no minute turns before the
    // two moved on by hand: 3:07:05 AM on Monday, January 6, 2031, in New York.
    await page.clock.install({ time: new Date('2031-01-06T08:07:05Z') })
    await openNewChat(page)
    // The view carries the backend's own time and date ("Sunday, December 6 at 2:30 PM").
    await say(page, 'What time is it?', /^It's \d{1,2}:\d{2} [AP]M\.$/)
    const app = island(page, 'Clock')
    await expect(app.getByText('Still to come today')).toBeVisible()
    const time = app.locator('p.font-display')
    await expect(time).toHaveText('3:07 AM')
    await expect(app.getByText('Monday, January 6', { exact: true })).toBeVisible()
    await page.clock.fastForward('02:00')
    await expect(time).toHaveText('3:09 AM')
  })
})

/** The button at the head of the island that switches app, `name` being the open one. */
const switcher = (page: Page, name: string) =>
  island(page, name).getByRole('button', { name: `Switch app, current: ${name}` })

/** The view the stand-in has for the chat `id`. */
async function viewOf(page: Page, id: string): Promise<{ app: string; open?: unknown } | null> {
  const read = await page.request.get(`/v0/threads/${id}`)
  return ((await read.json()) as { view: { app: string; open?: unknown } | null }).view
}

test('the app’s name switches app: its menu lists the four, the open one ticked; another takes its place in the island, the open one only closes the menu', async ({ page }) => {
  const id = await openNewChat(page)
  const sent = clicksSent(page)
  await openApp(page, 'Mail')
  await grown(page)
  await watchPhases(page)

  await switcher(page, 'Mail').click()
  const items = page.getByRole('menuitemradio')
  await expect(items).toHaveText(['Mail', 'Reminders', 'Calendar', 'Clock'])
  expect(await items.evaluateAll((all) => all.map((item) => item.getAttribute('aria-checked')))).toEqual([
    'true',
    'false',
    'false',
    'false',
  ])
  // The open one: the menu closes and nothing is sent.
  await items.filter({ hasText: 'Mail' }).click()
  await expect(items).toHaveCount(0)
  await page.waitForTimeout(300)
  expect(sent).toEqual([{ action: 'start', app: 'mail' }])

  // Another: sent as the chats panel's Apps menu sends it, with no close; the island folds
  // into the pill and opens out of it with the new app.
  await switcher(page, 'Mail').click()
  await page.getByRole('menuitemradio', { name: 'Reminders' }).click()
  await expect(island(page, 'Reminders').getByText('Call the dentist', { exact: true })).toBeVisible()
  await grown(page)
  expect(sent).toEqual([
    { action: 'start', app: 'mail' },
    { action: 'start', app: 'reminders' },
  ])
  expect(await phasesSeen(page)).toEqual(['open', 'pill', 'open'])
  expect((await viewOf(page, id))?.app).toBe('reminders')
  await expect(switcher(page, 'Reminders')).toBeVisible()
})

test('a press in the switcher’s menu is not a press outside the island; a press anywhere else while it is open closes the menu alone', async ({ page }) => {
  const id = await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)

  // Its group label, inside the menu: nothing closes.
  await switcher(page, 'Mail').click()
  await page.getByRole('menu').getByText('Apps', { exact: true }).click()
  await expect(page.getByRole('menuitemradio')).toHaveCount(4)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  // The empty conversation, under the island: the menu closes, the island stays.
  await page.mouse.click(700, 560)
  await expect(page.getByRole('menuitemradio')).toHaveCount(0)
  await page.waitForTimeout(400)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  expect(await viewOf(page, id)).not.toBeNull()

  // The island's own rows, while the menu is open: the menu closes, nothing opens.
  await switcher(page, 'Mail').click()
  await expect(page.getByRole('menuitemradio')).toHaveCount(4)
  // At its start: the menu hangs over the middle of the first rows.
  await island(page, 'Mail')
    .getByRole('button', { name: /Mark Davies/ })
    .click({ force: true, position: { x: 16, y: 16 } })
  await expect(page.getByRole('menuitemradio')).toHaveCount(0)
  await page.waitForTimeout(400)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  expect((await viewOf(page, id))?.open).toBeNull()

  // With the menu closed, a press outside closes the island.
  await page.mouse.click(700, 560)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await expect.poll(() => viewOf(page, id)).toBeNull()
})

test('Escape closes the switcher’s menu first and the island second, by mouse and by keyboard', async ({ page }) => {
  const id = await openNewChat(page)
  for (const how of ['mouse', 'keyboard'] as const) {
    await openApp(page, 'Mail')
    await grown(page)
    if (how === 'mouse') {
      await switcher(page, 'Mail').click()
    } else {
      await switcher(page, 'Mail').focus()
      await page.keyboard.press('Enter')
    }
    await expect(page.getByRole('menuitemradio')).toHaveCount(4)

    await page.keyboard.press('Escape')
    await expect(page.getByRole('menuitemradio')).toHaveCount(0)
    await page.waitForTimeout(400)
    await expect(page.locator('.island-wrap'), how).toHaveAttribute('data-phase', 'open')
    await expect(switcher(page, 'Mail')).toBeFocused()

    await page.keyboard.press('Escape')
    await expect(page.locator('.island-wrap')).toHaveCount(0)
    await expect.poll(() => viewOf(page, id)).toBeNull()
    await expect(page.getByLabel('Message Splash')).toBeFocused()
  }
})

test('the switcher waits as the tabs do while a question waits or a turn runs, and its menu does not open', async ({ page }) => {
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await grown(page)
  await say(page, 'Please delete reminder 2', "This can't be undone.")
  await expect(switcher(page, 'Reminders')).toHaveAttribute('aria-disabled', 'true')
  await switcher(page, 'Reminders').click({ force: true })
  await switcher(page, 'Reminders').focus()
  await page.keyboard.press('Enter')
  await page.keyboard.press('ArrowDown')
  await page.waitForTimeout(300)
  await expect(page.getByRole('menuitemradio')).toHaveCount(0)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  await page.locator('main').getByRole('button', { name: 'No' }).click()
  await expect(page.locator('main').getByText("Okay, I'll keep it.")).toBeVisible()
  await expect(switcher(page, 'Reminders')).not.toHaveAttribute('aria-disabled')

  // A turn: off while it runs.
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type('Write me something slow')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  await expect(switcher(page, 'Reminders')).toHaveAttribute('aria-disabled', 'true')
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(switcher(page, 'Reminders')).not.toHaveAttribute('aria-disabled')
})

test('an open switcher menu closes when the chat starts answering', async ({ page }) => {
  const id = await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  await switcher(page, 'Mail').focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('menuitemradio')).toHaveCount(4)
  // A message sent from elsewhere (another window): the page finds the turn when it reads
  // the chat again, as it does when the window comes back into view.
  const answer = page.request.post(`/v0/threads/${id}/messages`, {
    data: { text: 'Write me something slow', client_id: 'elsewhere' },
  })
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange', { bubbles: true })))
  await expect(switcher(page, 'Mail')).toHaveAttribute('aria-disabled', 'true')
  await expect(page.getByRole('menuitemradio')).toHaveCount(0)
  await page.request.post(`/v0/threads/${id}/stop`)
  await answer
})

/** The new chats made from now on: their ids, in order. */
function chatsMade(page: Page): Promise<string>[] {
  const made: Promise<string>[] = []
  page.on('request', (request) => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === '/v0/threads') {
      made.push(
        request.response().then(async (response) => ((await response!.json()) as { thread_id: string }).thread_id),
      )
    }
  })
  return made
}

/** The chats the page's clicks on an island go to from now on, as the clicks name them. */
function clickedChats(page: Page): string[] {
  const ids: string[] = []
  page.on('request', (request) => {
    const match = /\/v0\/threads\/([^/]+)\/view$/.exec(new URL(request.url()).pathname)
    if (request.method() === 'POST' && match) ids.push(decodeURIComponent(match[1]))
  })
  return ids
}

const listedIds = async (page: Page) =>
  ((await (await page.request.get('/v0/threads')).json()) as { threads: { thread_id: string }[] }).threads.map(
    (thread) => thread.thread_id,
  )

const panel = (page: Page) => page.getByRole('navigation', { name: 'Conversations' })

test('on the new-chat screen every app opens in one quiet draft chat, which no list shows', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  const rows = await panel(page).locator('.chat-row').count()
  const made = chatsMade(page)
  const chats = clickedChats(page)

  await openApp(page, 'Mail')
  await grown(page)
  await island(page, 'Mail').getByRole('button', { name: 'Close Mail' }).click()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await openApp(page, 'Reminders')
  await grown(page)
  await switcher(page, 'Reminders').click()
  await page.getByRole('menuitemradio', { name: 'Calendar' }).click()
  await expect(island(page, 'Calendar').getByRole('listitem').first()).toBeVisible()

  await expect(page).toHaveURL(/\/$/)
  expect(made).toHaveLength(1)
  const draft = await made[0]
  expect(new Set(chats)).toEqual(new Set([draft]))
  expect(chats.length).toBeGreaterThanOrEqual(4) // start, close, start, start
  expect(await listedIds(page)).not.toContain(draft)
  await expect(panel(page).locator('.chat-row')).toHaveCount(rows)
  await expect(panel(page).locator(`a[href="/c/${draft}"]`)).toHaveCount(0)
})

/** An app from the Apps menu: of the docked panel, or, where it is not docked, of the chats sheet. */
async function openAppFromChats(page: Page, name: string) {
  const sheet = page.getByRole('button', { name: 'Chats', exact: true })
  if (await sheet.isVisible()) {
    await sheet.click()
    await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: 'Apps' }).click()
  } else {
    await page.getByRole('button', { name: 'Apps' }).click()
  }
  await page.getByRole('menuitem', { name }).click()
}

/** How visible `locator` is: its opacity times its ancestors'. */
const seen = (locator: ReturnType<Page['locator']>) =>
  locator.evaluate((element) => {
    let opacity = 1
    for (let at: Element | null = element; at; at = at.parentElement) opacity *= Number(getComputedStyle(at).opacity)
    return opacity
  })

/** The message box's form. */
const messageBox = (page: Page) => page.getByLabel('Message Splash').locator('xpath=ancestor::form')

test('with an app open on the new-chat screen the message box is in view where a chat has it, at 640, 390 and 1280; a press on it keeps the app open, and the message typed and sent goes into the draft with the app', async ({ page }) => {
  test.setTimeout(90_000)
  const made = chatsMade(page)
  const sent = clicksSent(page)
  for (const [index, width] of WIDTHS.entries()) {
    await page.setViewportSize({ width, height: HEIGHT })
    await page.goto('/')
    const heading = page.getByRole('heading', { level: 1 })
    await expect(heading).toHaveText(/^Good /)
    await openAppFromChats(page, 'Mail')
    await grown(page)
    const draft = await made[index]

    // Under the island, whole, where a chat puts it.
    const shownBottom = await page
      .locator('.island')
      .evaluate((element) => element.getBoundingClientRect().top + parseFloat(getComputedStyle(element).getPropertyValue('--island-h')))
    const box = (await messageBox(page).boundingBox())!
    expect(box.y, `at ${width}`).toBeGreaterThan(shownBottom)
    expect(box.y + box.height, `at ${width}`).toBeLessThanOrEqual(HEIGHT)
    await expect.poll(() => seen(heading)).toBe(0)

    // A press on it lands on it (nothing covers it): the field takes the focus, the app
    // stays open, and so does the chat's layout.
    await page.getByLabel('Message Splash').click()
    await expect(page.getByLabel('Message Splash')).toBeFocused()
    await page.keyboard.type('Summarize the second one')
    await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
    expect(await seen(heading), `at ${width}`).toBe(0)
    expect(Math.abs((await messageBox(page).boundingBox())!.y - box.y), `at ${width}`).toBeLessThan(1)
    // Sent by its button, it goes into the draft, and the app comes along into the chat.
    await page.getByRole('button', { name: 'Send' }).click()
    await expect(page).toHaveURL(new RegExp(`/c/${draft}$`))
    await expect(page.locator('main').getByText('Summarize the second one')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible() // the answer is in
    await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
    expect((await viewOf(page, draft))?.app).toBe('mail')
    expect(sent.filter((click) => (click as { action: string }).action === 'close'), `at ${width}`).toEqual([])
    expect(made).toHaveLength(index + 1)

    // The chat's message box is exactly where the new-chat screen had it under the app.
    const there = (await messageBox(page).boundingBox())!
    for (const side of ['x', 'y', 'width'] as const) {
      expect(Math.abs(there[side] - box[side]), `${side} at ${width}`).toBeLessThan(1)
    }
  }
})

test('while an app is open on the new-chat screen the greeting and the suggestions step out of the way; closed, the screen is centred again', async ({ page }) => {
  await page.goto('/')
  const heading = page.getByRole('heading', { level: 1 })
  await expect(heading).toHaveText(/^Good /)
  // By its text: stepped away, it is out of reach for presses, the keyboard and the roles.
  const suggestion = page.locator('button', { hasText: "What's due this week?" })
  const centred = (await messageBox(page).boundingBox())!
  const made = chatsMade(page)
  await openApp(page, 'Mail')
  await grown(page)
  const draft = await made[0]
  for (const part of [heading, suggestion]) {
    await expect.poll(() => seen(part)).toBe(0)
    await expect(part.locator('xpath=ancestor::*[@inert]')).toHaveCount(1)
  }
  expect((await messageBox(page).boundingBox())!.y).toBeGreaterThan(centred.y + 100)

  await island(page, 'Mail').getByRole('button', { name: 'Close Mail' }).click()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  for (const part of [heading, suggestion]) {
    await expect.poll(() => seen(part)).toBe(1)
    await expect(part.locator('xpath=ancestor::*[@inert]')).toHaveCount(0)
  }
  await expect.poll(async () => Math.abs((await messageBox(page).boundingBox())!.y - centred.y)).toBeLessThan(1)
  // And a suggestion is pressed as before: its message goes into the draft.
  await page.getByRole('button', { name: "What's due this week?" }).click()
  await expect(page).toHaveURL(new RegExp(`/c/${draft}$`))
  await expect(page.locator('main').getByText("What's due this week?")).toBeVisible()
})

test('a first message typed from the keyboard with an app open goes into the draft, and the app comes along into the chat', async ({ page }) => {
  await page.goto('/')
  const made = chatsMade(page)
  const sent = clicksSent(page)
  await openApp(page, 'Mail')
  await grown(page)
  const draft = await made[0]

  // The focus reaches the field with no press, so the app stays open.
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type('Show me my latest email')
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(new RegExp(`/c/${draft}$`))
  await expect(page.locator('main').getByText('Here are your 5 latest emails.')).toBeVisible()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  expect(made).toHaveLength(1)
  expect(sent.filter((click) => (click as { action: string }).action === 'close')).toEqual([])
  await expect(panel(page).locator(`a[href="/c/${draft}"]`)).toBeVisible()
  expect(await listedIds(page)).toContain(draft)

  // The next visit to the new-chat screen starts clean: an app opened there makes a new draft.
  await panel(page).getByRole('button', { name: 'New chat' }).focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/$/)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await openApp(page, 'Clock')
  await grown(page)
  expect(made).toHaveLength(2)
  expect(await made[1]).not.toBe(draft)
})

test('leaving the new-chat screen for a chat closes the draft’s app and keeps the draft', async ({ page }) => {
  await page.goto('/')
  const made = chatsMade(page)
  const chats = clickedChats(page)
  await openApp(page, 'Mail')
  await grown(page)
  const draft = await made[0]
  await panel(page).getByRole('link', { name: 'Travel policy changes' }).focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect.poll(() => viewOf(page, draft)).toBeNull()

  await panel(page).getByRole('button', { name: 'New chat' }).focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/$/)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await openApp(page, 'Reminders')
  await grown(page)
  expect(made).toHaveLength(1)
  expect(chats.at(-1)).toBe(draft)
})

test('a reload keeps the draft: an app opened after it, even at once, grows out of Splash in the same chat', async ({ page }) => {
  await page.goto('/')
  const made = chatsMade(page)
  const chats = clickedChats(page)
  await openApp(page, 'Mail')
  await grown(page)
  const draft = await made[0]
  await island(page, 'Mail').getByRole('button', { name: 'Close Mail' }).click()
  await expect(page.locator('.island-wrap')).toHaveCount(0)

  await page.reload()
  await openApp(page, 'Reminders')
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations()
      .some((animation) => animation instanceof CSSTransition && animation.transitionProperty === 'transform'),
  )
  await grown(page)
  await page.waitForTimeout(800)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  expect(made).toHaveLength(1)
  expect(chats.at(-1)).toBe(draft)
  expect((await viewOf(page, draft))?.app).toBe('reminders')

  // Reloaded with its app open, the new-chat screen draws it open at once, with no morph.
  await page.reload()
  await expect(island(page, 'Reminders')).toBeVisible()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  expect(await listedIds(page)).not.toContain(draft)
})

test('a draft that has since had a message is not used again after a reload', async ({ page }) => {
  await page.goto('/')
  const made = chatsMade(page)
  await openApp(page, 'Mail')
  await grown(page)
  const draft = await made[0]
  // A message sent in it from elsewhere (another window).
  const answered = await page.request.post(`/v0/threads/${draft}/messages`, {
    data: { text: 'hello', client_id: 'elsewhere' },
  })
  expect(answered.status()).toBe(200)

  await page.reload()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await openApp(page, 'Mail')
  await grown(page)
  expect(made).toHaveLength(2)
  expect(await made[1]).not.toBe(draft)
})

test.describe('Reminders on a touch phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

  test('each tick is at least 44 by 44, and a long time goes under its text', async ({ page }) => {
    await page.goto('/')
    await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
    await grown(page)
    for (const text of ['Return the library book', 'Call the dentist', 'Submit the receipt']) {
      const box = (await tick(page, text).boundingBox())!
      expect(box.width, text).toBeGreaterThanOrEqual(44)
      expect(box.height, text).toBeGreaterThanOrEqual(44)
    }
    const target = (await switcher(page, 'Reminders').boundingBox())!
    expect(target.width, 'the switcher').toBeGreaterThanOrEqual(44)
    expect(target.height, 'the switcher').toBeGreaterThanOrEqual(44)
    const row = island(page, 'Reminders').getByRole('listitem').nth(2)
    const words = (await row.getByText('Submit the receipt', { exact: true }).boundingBox())!
    const when = (await row.getByText(/at 5:00 PM$/).boundingBox())!
    expect(when.y).toBeGreaterThan(words.y + words.height / 2)
  })
})

const WIDTHS = [640, 390, 1280]
const HEIGHT = 820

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

test('screenshots: each app at 640, 390 and 1280, with nothing scrolling sideways down to 320; one dark set; the Apps menu open', async ({ page }) => {
  test.setTimeout(180_000)
  const screens = join(test.info().project.outputDir, 'apps-island-apps')

  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  const reminders = page.url()

  await openNewChat(page)
  await openApp(page, 'Reminders')
  await grown(page)
  await tickAnswered(page, 'Submit the receipt')
  await expect(tick(page, 'Submit the receipt')).toHaveCount(0)
  await island(page, 'Reminders').getByRole('button', { name: 'Done', exact: true }).click()
  await expect(tick(page, 'Submit the receipt', true)).toBeVisible()
  await say(page, 'Please delete reminder 2', "This can't be undone.")
  await expect(island(page, 'Reminders').getByText('Splash is asking about this one')).toBeVisible()
  const asked = page.url()

  await openNewChat(page)
  await say(page, "What's on tomorrow?", 'You have 3 events tomorrow.')
  const calendar = page.url()

  await openNewChat(page)
  await say(page, 'What time is it?', /^It's /)
  const clock = page.url()

  const states = {
    'reminders-list': reminders,
    'reminders-done-asked': asked,
    'calendar-list': calendar,
    clock,
  }
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    // 320, the narrowest width a screen is checked at, for the sideways check alone.
    for (const width of scheme === 'light' ? [...WIDTHS, 320] : [640]) {
      await page.setViewportSize({ width, height: HEIGHT })
      for (const [name, address] of Object.entries(states)) {
        await page.goto(address)
        await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
        await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
        await still(page)
        // Nothing in the page or the island scrolls sideways (but a narrow island's tabs).
        const sideways = await page.evaluate(() =>
          [document.documentElement, ...document.querySelectorAll('.island-scroll, .island-content')]
            .filter((element) => element.scrollWidth > element.clientWidth + 1)
            .map((element) => element.className),
        )
        expect(sideways, `${name} at ${width}`).toEqual([])
        if (width !== 320) await page.screenshot({ path: join(screens, `${name}-${width}-${scheme}.png`) })
      }
    }
  }

  await page.emulateMedia({ colorScheme: 'light' })
  for (const width of [640, 1280]) {
    await page.setViewportSize({ width, height: HEIGHT })
    await page.goto('/')
    if (width === 640) await page.getByRole('button', { name: 'Chats', exact: true }).click()
    await page.getByRole('button', { name: 'Apps' }).click()
    await expect(page.getByRole('menuitem', { name: 'Clock' })).toBeVisible()
    await still(page)
    await page.screenshot({ path: join(screens, `apps-menu-${width}-light.png`) })
  }
})

test('screenshots: an app open on the new-chat screen, and the menu under its name open, at 640, 390 and 1280', async ({ page }) => {
  test.setTimeout(120_000)
  // Beside the other screenshots of the web app, not in this run's own output folder.
  const screens = join(test.info().project.testDir, '..', 'test-results', 'apps-switcher')
  await page.emulateMedia({ colorScheme: 'light' })
  await page.goto('/')
  await openApp(page, 'Mail')
  await grown(page)
  for (const [index, width] of WIDTHS.entries()) {
    await page.setViewportSize({ width, height: HEIGHT })
    // Read again: the new-chat screen keeps its draft, and draws its app open.
    await page.goto('/')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
    await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
    await expect(island(page, 'Mail').getByRole('button', { name: /Mark Davies/ })).toBeVisible()
    await still(page)
    const sideways = await page.evaluate(() =>
      [document.documentElement, ...document.querySelectorAll('.island-scroll, .island-content')]
        .filter((element) => element.scrollWidth > element.clientWidth + 1)
        .map((element) => element.className),
    )
    expect(sideways, `at ${width}`).toEqual([])
    await page.screenshot({ path: join(screens, `${index + 1}-new-chat-mail-${width}.png`) })

    await switcher(page, 'Mail').click()
    await expect(page.getByRole('menuitemradio', { name: 'Clock' })).toBeVisible()
    // Faded in: its fade may not have begun when the menu is first there.
    await expect(page.getByRole('menu')).toHaveCSS('opacity', '1')
    await still(page)
    await page.screenshot({ path: join(screens, `${index + 1}-switcher-menu-${width}.png`) })
    await page.keyboard.press('Escape')
    await expect(page.getByRole('menuitemradio')).toHaveCount(0)
  }
})
