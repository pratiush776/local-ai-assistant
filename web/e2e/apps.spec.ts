import { join } from 'node:path'
import type { Page, Request } from '@playwright/test'
import { expect, openChatWithEmail, test } from './fixtures'

// The island holds any app: Mail, Reminders, Calendar and Clock, against the stand-in
// backend (mock/server.mjs), which starts each test afresh. Today lists "Return the library
// book" (overdue), "Call the dentist" and "Submit the receipt"; Done lists "Water the
// plants" and "Send the photos to Tom". The island is the page's: opening, closing, a tab
// and switching app send nothing; a tick is the one change, sent by hand (`…/act`).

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
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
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

/** Every call the page makes from now on that is not a read: method and path. */
function writesSent(page: Page): string[] {
  const sent: string[] = []
  page.on('request', (request: Request) => {
    const url = new URL(request.url())
    if (request.method() !== 'GET' && url.pathname.startsWith('/v0/')) sent.push(`${request.method()} ${url.pathname}`)
  })
  return sent
}

/** The ticks the page sends from now on: the item, and the body. */
function ticksSent(page: Page): { id: string; body: unknown }[] {
  const sent: { id: string; body: unknown }[] = []
  page.on('request', (request: Request) => {
    const match = /\/v0\/apps\/[^/]+\/items\/([^/]+)\/act$/.exec(new URL(request.url()).pathname)
    if (request.method() === 'POST' && match) sent.push({ id: decodeURIComponent(match[1]), body: request.postDataJSON() })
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
    (response) => response.request().method() === 'POST' && /\/act$/.test(response.url()),
  )
  await tick(page, text, done).click()
  await answered
}

test('Apps lists the five apps; each opens in the island with its name, its close button and its rows (the Clock its time)', async ({ page }) => {
  await openNewChat(page)
  const apps = page.getByRole('button', { name: 'Apps', exact: true })
  await apps.click()
  const drawer = island(page, 'Apps').getByRole('menu', { name: 'Apps' })
  await expect(drawer.getByRole('menuitem')).toHaveText(['Mail', 'Reminders', 'Calendar', 'Clock', 'Knowledge'])
  await expect(drawer.getByRole('menuitem').first()).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(drawer).toBeHidden()
  await expect(apps).toBeFocused()

  for (const [name, row] of [
    ['Reminders', 'Call the dentist'],
    ['Calendar', 'Dentist'],
    ['Clock', null],
  ] as const) {
    await openNewChat(page)
    await openApp(page, name)
    await grown(page)
    const app = island(page, name)
    await expect(app.getByRole('heading', { level: 2 })).toHaveText(name)
    await expect(app.getByRole('button', { name: `Close ${name}` })).toBeVisible()
    if (row === null) await expect(app.locator('p.font-display')).toBeVisible()
    else await expect(app.getByText(row, { exact: true })).toBeVisible()
  }
})

test('Reminders: its tabs, an overdue row said in words, and the tick, done at once', async ({ page }) => {
  const id = await openNewChat(page)
  const sent = ticksSent(page)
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
  expect(sent.at(-1)).toEqual({ id: 'reminder-2', body: { action: 'done', thread_id: id } })
  await expect(page.getByRole('button', { name: 'No', exact: true })).toHaveCount(0)
  await expect(tick(page, 'Submit the receipt')).toBeFocused()

  // It is under Done, its tick filled; ticked again, it leaves Done.
  await app.getByRole('button', { name: 'Done', exact: true }).click()
  await expect(tick(page, 'Call the dentist', true)).toBeVisible()
  await tickAnswered(page, 'Call the dentist', true)
  await expect(tick(page, 'Call the dentist', true)).toHaveCount(0)
  expect(sent.at(-1)).toEqual({ id: 'reminder-2', body: { action: 'undone', thread_id: id } })
  await app.getByRole('button', { name: 'Today', exact: true }).click()
  await expect(tick(page, 'Call the dentist')).toBeVisible()
})

test('a row the assistant asks about is locked with its line until it is answered; the other rows, the tabs and the switcher are not', async ({ page }) => {
  await openChatWithEmail(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await grown(page)
  await say(page, 'Please delete reminder 2', 'Delete this reminder?')
  const app = island(page, 'Reminders')
  const rows = app.getByRole('listitem')
  await expect(rows.nth(1)).toContainText('Splash is asking about this one')
  await expect(app.getByText('Splash is asking about this one')).toHaveCount(1)
  // The question waits in this chat: no way to another.
  await expect(app.getByRole('button', { name: 'Go to the chat' })).toHaveCount(0)
  await expect(tick(page, 'Call the dentist')).toHaveAttribute('aria-disabled', 'true')
  for (const text of ['Return the library book', 'Submit the receipt']) {
    await expect(tick(page, text)).not.toHaveAttribute('aria-disabled')
  }
  await expect(app.getByRole('button', { name: 'Done', exact: true })).not.toHaveAttribute('aria-disabled')
  await expect(switcher(page, 'Reminders')).not.toHaveAttribute('aria-disabled')

  // Answered from the keyboard: a press on the card would be a press outside the island.
  await page.locator('main').getByRole('button', { name: 'No' }).focus()
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText("Okay, I'll keep it.")).toBeVisible()
  await expect(app.getByText('Splash is asking about this one')).toHaveCount(0)
  await expect(tick(page, 'Call the dentist')).not.toHaveAttribute('aria-disabled')
})

test('the sidebar drawer switches apps in the same island and preserves the current tab when reselected', async ({ page }) => {
  await openNewChat(page)
  const sent = writesSent(page)
  await openApp(page, 'Mail')
  await grown(page)
  const shell = await page.locator('.island-wrap').elementHandle()
  await watchPhases(page)

  await openApp(page, 'Reminders')
  const reminders = island(page, 'Reminders')
  await expect(reminders.getByRole('heading', { level: 2 })).toHaveText('Reminders')
  await grown(page)
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')
  const done = reminders.getByRole('button', { name: 'Done', exact: true })
  await done.click()

  // The grid is always a launcher. Only the app title's popup marks the current app.
  const titleStyle = () => page.locator('.island [data-island-title]:visible').evaluate((title) => {
    const style = getComputedStyle(title)
    return [style.fontFamily, style.fontSize, style.fontWeight, style.color, style.backgroundColor]
  })
  const remindersTitle = await titleStyle()
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
  const drawer = page.locator('.island-wrap').getByRole('menu', { name: 'Apps' })
  const tiles = drawer.getByRole('menuitem')
  await expect(tiles).toHaveCount(5)
  const tops = await tiles.evaluateAll((items) => items.map((item) => item.getBoundingClientRect().top))
  expect(Math.max(...tops) - Math.min(...tops)).toBeLessThan(1)
  await expect(drawer.locator('[aria-checked], [aria-current], [aria-pressed], [aria-selected]')).toHaveCount(0)
  await expect(tiles.locator('svg')).toHaveCount(5)
  const icon = await tiles.first().locator('svg').boundingBox()
  expect(icon!.width).toBeLessThanOrEqual(20)
  expect((await tiles.first().boundingBox())!.height).toBeGreaterThanOrEqual(44)
  await expect(page.locator('.island-wrap').getByRole('heading', { name: 'Apps' })).toBeVisible()
  expect(await titleStyle()).toEqual(remindersTitle)
  await drawer.getByRole('menuitem', { name: 'Reminders' }).click()
  await expect(done).toHaveAttribute('aria-pressed', 'true')
  expect(await shell!.evaluate(element => element.isConnected)).toBe(true)
  const phases = await phasesSeen(page)
  expect(phases).toContain('pill')
  expect(phases).not.toContain('closing')
  expect(sent).toEqual([])
})

test('hovering an Apps tile inverts only its icon', async ({ page }) => {
  await openNewChat(page)
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
  await grown(page)
  const tile = island(page, 'Apps').getByRole('menuitem', { name: 'Mail' })
  const icon = tile.locator('span')
  const background = await tile.evaluate(el => getComputedStyle(el).backgroundColor)
  const ink = await icon.evaluate(el => getComputedStyle(el).color)
  await tile.hover()
  await expect(icon).toHaveCSS('background-color', ink)
  await expect(icon).not.toHaveCSS('color', ink)
  await expect(tile).toHaveCSS('background-color', background)
  await expect(tile).toHaveCSS('color', ink)
})

test('the narrow Apps grid follows its visual rows and columns from the keyboard', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 760 })
  await openNewChat(page)
  const launcher = page.getByRole('button', { name: 'Open apps' })
  await launcher.press('Enter')
  const items = page.locator('.island-wrap').getByRole('menu', { name: 'Apps' }).getByRole('menuitem')
  await expect(items).toHaveCount(5)
  await grown(page)
  const boxes = await items.evaluateAll(tiles => tiles.map(tile => {
    const { left, right, top, width, height } = tile.getBoundingClientRect()
    return { left, right, top, width, height }
  }))
  const columns = boxes.findIndex(box => box.top > boxes[0].top + 1)
  expect(columns).toBe(3)
  for (const box of boxes) {
    expect(box.left).toBeGreaterThanOrEqual(0)
    expect(box.right).toBeLessThanOrEqual(375)
    expect(box.height).toBeGreaterThanOrEqual(44)
    expect(box.width).toBeGreaterThanOrEqual(44)
  }
  await expect(items.first()).toBeFocused()
  for (const [key, index] of [
    ['ArrowRight', 1], ['ArrowLeft', 0], ['ArrowDown', columns], ['ArrowUp', 0],
    ['End', 4], ['Home', 0],
  ] as const) {
    await page.keyboard.press(key)
    await expect(items.nth(index), key).toBeFocused()
  }
  await page.keyboard.press('Enter')
  await expect(island(page, 'Mail').getByRole('button', { name: 'Close Mail' })).toBeVisible()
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
  await expect(app.getByRole('listitem')).toHaveCount(10) // six events, four reminders
  await expect(app.getByRole('listitem').getByRole('button')).toHaveCount(24) // each: Edit and Delete; a reminder's tick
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
    await expect(rows).toHaveCount(10) // the reminders stand among the events
    const titles = ['Dentist', 'Team stand-up', 'Lunch with Sarah', 'Happy hour', 'Pottery class with Maya', 'Board game night']
    for (const name of titles) {
      const row = rows.filter({ has: page.getByText(name, { exact: true }) })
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

test('Calendar at 720 and 320: an invitation says who invited under it, a long address wrapping inside the row; an own event says nothing', async ({ page }) => {
  const inviter = 'northwindengineeringstandups@calendarinvitations.example.com'
  for (const width of [720, 320]) {
    await page.setViewportSize({ width, height: 820 })
    await openNewChat(page)
    await openAppFromChats(page, 'Calendar')
    await grown(page)
    const app = island(page, 'Calendar')
    const rows = app.getByRole('listitem')

    await app.getByRole('button', { name: 'Tomorrow', exact: true }).click()
    await expect(rows).toHaveCount(3)
    const invited = rows.nth(0).getByText(`Invited by ${inviter}`, { exact: true })
    await expect(invited).toBeVisible()
    await expect(rows.nth(1).getByText(/^Invited by/)).toHaveCount(0)
    await expect(rows.nth(2).getByText(/^Invited by/)).toHaveCount(0)

    const line = (await invited.boundingBox())!
    const row = (await rows.nth(0).boundingBox())!
    const height = await invited.evaluate((element) => parseFloat(getComputedStyle(element).lineHeight))
    expect(line.x + line.width, `${width}: inside the row`).toBeLessThanOrEqual(row.x + row.width + 0.5)
    if (width === 320) expect(Math.round(line.height / height), `${width}: the address wraps`).toBeGreaterThan(1)
    const wide = await page.evaluate(() =>
      [document.documentElement, ...document.querySelectorAll('[data-row]')].filter(
        (element) => element.scrollWidth > element.clientWidth + 1,
      ).length,
    )
    expect(wide, `${width}: nothing scrolls sideways`).toBe(0)
  }
})

test('Calendar draws no number before its rows at every check width: a day’s lead with the time, a week’s with the title, and each row fits', async ({ page }) => {
  for (const width of [320, 390, 720, 864, 1024, 1440, 1920]) {
    await page.setViewportSize({ width, height: 820 })
    await openNewChat(page)
    await openAppFromChats(page, 'Calendar')
    await grown(page)
    const app = island(page, 'Calendar')
    const rows = app.getByRole('listitem')
    for (const [tab, count, lead] of [
      ['Tomorrow', 3, /^\d{1,2}:\d{2}/],
      ['This week', 10, /^[A-Z]/],
    ] as const) {
      await app.getByRole('button', { name: tab, exact: true }).click()
      await expect(rows).toHaveCount(count)
      const drawn = await rows.evaluateAll((items) =>
        items.map((item) => {
          const texts: { text: string; left: number }[] = []
          const walker = document.createTreeWalker(item, NodeFilter.SHOW_TEXT)
          for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            const range = document.createRange()
            range.selectNodeContents(node)
            const box = range.getBoundingClientRect()
            if (node.textContent?.trim() && box.width > 0) texts.push({ text: node.textContent.trim(), left: box.left })
          }
          const { left, right } = item.getBoundingClientRect()
          const first = texts.reduce((a, b) => (b.left < a.left ? b : a))
          return {
            pos: item.getAttribute('data-row'),
            first: first.text,
            ticked: item.querySelector('[id^="reminder-tick-"]') !== null,
            indent: first.left - left - parseFloat(getComputedStyle(item).paddingLeft),
            fits: item.scrollWidth <= item.clientWidth + 1 && Math.max(...texts.map((t) => t.left)) < right,
          }
        }),
      )
      expect(drawn.map((row) => row.pos), `${width}, ${tab}: marked by position`).toEqual(
        drawn.map((_, i) => String(i + 1)),
      )
      for (const row of drawn) {
        expect(row.first, `${width}, ${tab}: no number drawn`).not.toMatch(/^\d+$/)
        expect(row.first, `${width}, ${tab}: what leads`).toMatch(lead)
        // A reminder's words come after its tick.
        if (!row.ticked) expect(Math.abs(row.indent), `${width}, ${tab}: no empty column before it`).toBeLessThan(0.5)
        expect(row.fits, `${width}, ${tab}: the row fits`).toBe(true)
      }
    }
    const wide = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth)
    expect(wide, `${width}: nothing scrolls sideways`).toBe(false)
  }
})

test('an app whose list can not be read says it could not be reached, by name, in the island', async ({ page }) => {
  await openNewChat(page)
  await page.route('**/v0/apps/calendar/items*', (route) => route.fulfill({ status: 502, json: { error: 'unreachable' } }))
  await openApp(page, 'Calendar')
  await grown(page)
  // A failure is read again a few times before it is said.
  await expect(island(page, 'Calendar').getByText('Could not reach Calendar.')).toBeVisible({ timeout: 15_000 })
})

test('an app the page does not know shows its name and one line, never a crash', async ({ page }) => {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.request.post(`/v0/threads/${id}/messages`, { data: { text: 'hello', client_id: `${id}-1` } })
  // The assistant showed a list of an app this page has never heard of.
  const notes = { id: 's_note', app: 'notes', what: { tab: null, q: null, label: 'recent notes' }, rows: [], next: null, open: null }
  await page.route(`**/v0/threads/${id}`, async (route) => {
    const response = await route.fetch()
    const thread = (await response.json()) as { turns: { parts: unknown[] }[] }
    thread.turns[0]!.parts.push({ type: 'shown', show: notes, count: 0 })
    await route.fulfill({ response, json: thread })
  })
  await page.goto(`/c/${id}`)
  await page.locator('main').getByRole('button', { name: 'Open recent notes' }).click()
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
    const time = app.locator('p.font-display')
    await expect(time).toBeVisible()
    // The time only: none of today's reminders is drawn.
    await expect(app.getByText('Still to come today')).toHaveCount(0)
    await expect(app.locator('[data-row]')).toHaveCount(0)
    await expect(time).toHaveText('3:07 AM')
    await expect(app.getByText('Monday, January 6', { exact: true })).toBeVisible()
    await page.clock.fastForward('02:00')
    await expect(time).toHaveText('3:09 AM')
  })

  test('the island fits the Clock: the date above the time, no floor, no empty area under the time; the time on one line, inside the island, at every check width', async ({ page }) => {
    // 12:58 PM: the widest time of a 12-hour clock, on a Wednesday in September.
    await page.clock.install({ time: new Date('2031-09-17T16:58:05Z') })
    await openNewChat(page)
    await openApp(page, 'Clock')
    await grown(page)
    const app = island(page, 'Clock')
    const time = app.locator('p.font-display')
    await expect(time).toHaveText('12:58 PM')
    for (const width of [320, 390, 720, 1440]) {
      await page.setViewportSize({ width, height: HEIGHT })
      await still(page)
      const fit = await page.evaluate(() => {
        const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
        const section = document.querySelector<HTMLElement>('.island')!
        const content = document.querySelector<HTMLElement>('.island-content')!
        const clock = document.querySelector<HTMLElement>('.island-content p.font-display')!
        const date = clock.previousElementSibling as HTMLElement
        const shown = parseFloat(section.style.getPropertyValue('--island-h'))
        return {
          shown,
          floor: 20 * rem,
          // What is under the time, to the island's shown edge.
          under: content.getBoundingClientRect().top + shown - clock.getBoundingClientRect().bottom,
          dateAbove: date.textContent === 'Wednesday, September 17' && date.getBoundingClientRect().bottom <= clock.getBoundingClientRect().top,
          rem,
          lines: Math.round(clock.getBoundingClientRect().height / parseFloat(getComputedStyle(clock).lineHeight)),
          inside: clock.getBoundingClientRect().right <= content.getBoundingClientRect().right,
          clipped: clock.scrollWidth > clock.clientWidth,
        }
      })
      expect(fit.shown, `at ${width}`).toBeLessThan(fit.floor)
      expect(fit.under, `at ${width}`).toBeLessThanOrEqual(2 * fit.rem)
      expect(fit, `at ${width}`).toMatchObject({ lines: 1, inside: true, clipped: false, dateAbove: true })
      if (width === 720 || width === 390) {
        await page.screenshot({ path: join(test.info().project.outputDir, 'clock', `clock-${width}-light.png`) })
      }
    }
  })
})

/** The button at the head of the island that switches app, `name` being the open one. */
const switcher = (page: Page, name: string) =>
  island(page, name).getByRole('button', { name: `Switch app, current: ${name}` })

test('the app’s name switches app: its menu lists the five, the open one ticked; another takes its place in the island, the open one only closes the menu', async ({ page }) => {
  await openNewChat(page)
  const sent = writesSent(page)
  await openApp(page, 'Mail')
  await grown(page)
  await watchPhases(page)

  const title = switcher(page, 'Mail')
  const button = (await title.boundingBox())!
  await title.click()
  const popup = page.getByRole('menu')
  const items = popup.getByRole('menuitemradio')
  await expect(popup).toHaveCSS('opacity', '1')
  const menu = (await popup.boundingBox())!
  expect(menu.y).toBeGreaterThanOrEqual(button.y + button.height - 1)
  expect(Math.abs(menu.x + menu.width / 2 - button.x - button.width / 2)).toBeLessThan(2)
  await expect(page.locator('.island-wrap [role="menu"]')).toHaveCount(0)
  await expect(page.getByRole('menuitem')).toHaveCount(0)
  await expect(items).toHaveText(['Mail', 'Reminders', 'Calendar', 'Clock', 'Knowledge'])
  expect(await items.evaluateAll((all) => all.map((item) => item.getAttribute('aria-checked')))).toEqual([
    'true',
    'false',
    'false',
    'false',
    'false',
  ])
  // The open one: the menu closes, and the island stays as it is.
  await items.filter({ hasText: 'Mail' }).click()
  await expect(items).toHaveCount(0)
  await expect(switcher(page, 'Mail')).toBeFocused()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  // A different choice folds the existing island into its title and opens the next app.
  await switcher(page, 'Mail').click()
  await page.getByRole('menuitemradio', { name: 'Reminders' }).click()
  await expect(island(page, 'Reminders').getByText('Call the dentist', { exact: true })).toBeVisible()
  await grown(page)
  expect(await phasesSeen(page)).toEqual(['open', 'pill', 'open'])
  await expect(switcher(page, 'Reminders')).toBeVisible()
  expect(sent).toEqual([])
})

test('outside the switcher the first press keeps the same app and the second closes the island', async ({ page }) => {
  await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  // The first press on an underlying row dismisses the popup without opening the message.
  const row = island(page, 'Mail').getByRole('button', { name: /Mark Davies/ })
  const box = (await row.boundingBox())!
  await switcher(page, 'Mail').click()
  await expect(page.getByRole('menuitemradio')).toHaveCount(5)
  await page.mouse.click(box.x + 16, box.y + 16)
  await expect(page.getByRole('menuitemradio')).toHaveCount(0)
  await expect(row).toBeVisible()
  await expect(page.locator('#mail-back')).toHaveCount(0)

  const tab = island(page, 'Mail').getByRole('button', { name: 'Starred', exact: true })
  await tab.click()
  await switcher(page, 'Mail').click()
  const popup = page.getByRole('menu')
  await popup.getByText('Apps', { exact: true }).click()
  await expect(popup.getByRole('menuitemradio')).toHaveCount(5)
  await page.mouse.click(700, 560)
  await expect(popup).toBeHidden()
  await expect(tab).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator('#mail-back')).toHaveCount(0)
  await page.mouse.click(700, 560)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
})

test('Escape closes the switcher’s menu first and the island second, by mouse and by keyboard', async ({ page }) => {
  await openNewChat(page)
  for (const how of ['mouse', 'keyboard'] as const) {
    await openApp(page, 'Mail')
    await grown(page)
    if (how === 'mouse') {
      await switcher(page, 'Mail').click()
    } else {
      await switcher(page, 'Mail').focus()
      await page.keyboard.press('Enter')
    }
    await expect(page.getByRole('menuitemradio')).toHaveCount(5)
    if (how === 'keyboard') await expect(page.getByRole('menuitemradio', { name: 'Mail' })).toBeFocused()

    await page.keyboard.press('Escape')
    await expect(page.getByRole('menuitemradio')).toHaveCount(0)
    await page.waitForTimeout(400)
    await expect(page.locator('.island-wrap'), how).toHaveAttribute('data-phase', 'open')
    await expect(switcher(page, 'Mail')).toBeFocused()

    await page.keyboard.press('Escape')
    await expect(page.locator('.island-wrap')).toHaveCount(0)
    await expect(page.getByLabel('Message Splash')).toBeFocused()
  }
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

const listedIds = async (page: Page) =>
  ((await (await page.request.get('/v0/threads')).json()) as { threads: { thread_id: string }[] }).threads.map(
    (thread) => thread.thread_id,
  )

const panel = (page: Page) => page.getByRole('navigation', { name: 'Conversations' })

test('on Today an app opens, changes tab, opens an email, goes back, closes and switches with no chat made and nothing sent', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  const sent = writesSent(page)

  await openApp(page, 'Mail')
  await grown(page)
  await island(page, 'Mail').getByRole('button', { name: 'Unread', exact: true }).click()
  await island(page, 'Mail').getByRole('button', { name: /Mark Davies/ }).click()
  await expect(page.locator('#mail-back')).toBeVisible()
  await page.locator('#mail-back').click()
  await island(page, 'Mail').getByRole('button', { name: 'Close Mail' }).click()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await openApp(page, 'Reminders')
  await grown(page)
  await switcher(page, 'Reminders').click()
  await page.getByRole('menuitemradio', { name: 'Calendar' }).click()
  await expect(island(page, 'Calendar').getByRole('listitem').first()).toBeVisible()

  await expect(page).toHaveURL('/today')
  expect(sent).toEqual([])
})

/** An app from the Apps menu: of the docked panel, or, where it is not docked, of the chats sheet. */
async function openAppFromChats(page: Page, name: string) {
  const sheet = page.getByRole('button', { name: 'Chats', exact: true })
  if (await sheet.isVisible()) {
    await sheet.click()
    await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: 'Apps', exact: true }).click()
  } else {
    await page.getByRole('button', { name: 'Apps', exact: true }).click()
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

test('with an app open on Today the message box is in view where a chat has it, at 640, 390 and 1280; a press on it keeps the app open, and the message typed and sent makes the chat, the app coming along', async ({ page }) => {
  test.setTimeout(90_000)
  const made = chatsMade(page)
  for (const [index, width] of WIDTHS.entries()) {
    await page.setViewportSize({ width, height: HEIGHT })
    await page.goto('/')
    const heading = page.getByRole('heading', { level: 1 })
    await expect(heading).toHaveText(/^Good /)
    await openAppFromChats(page, 'Mail')
    await grown(page)
    expect(made, `at ${width}: no chat yet`).toHaveLength(index)

    // Under the island, whole, where a chat puts it.
    const shownBottom = await page
      .locator('.island')
      .evaluate((element) => element.getBoundingClientRect().top + parseFloat(getComputedStyle(element).getPropertyValue('--island-h')))
    const box = (await messageBox(page).boundingBox())!
    expect(box.y, `at ${width}`).toBeGreaterThan(shownBottom)
    expect(box.y + box.height, `at ${width}`).toBeLessThanOrEqual(HEIGHT)
    await expect.poll(() => seen(heading)).toBe(1)

    // A press on it lands on it (nothing covers it): the field takes the focus, the app
    // stays open, and so does the chat's layout.
    await page.getByLabel('Message Splash').click()
    await expect(page.getByLabel('Message Splash')).toBeFocused()
    await page.keyboard.type('Summarize the second one')
    await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
    expect(await seen(heading), `at ${width}`).toBe(1)
    expect(Math.abs((await messageBox(page).boundingBox())!.y - box.y), `at ${width}`).toBeLessThan(1)
    // Sent by its button, it makes the chat, and the app comes along into it.
    await page.getByRole('button', { name: 'Send' }).click()
    await expect.poll(() => made.length).toBe(index + 1)
    const chat = await made[index]
    await expect(page).toHaveURL(new RegExp(`/c/${chat}$`))
    await expect(page.locator('main').getByText('Summarize the second one')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible() // the answer is in
    await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
    await expect(island(page, 'Mail')).toBeVisible()

    // The chat's message box is exactly where Today had it under the app.
    const there = (await messageBox(page).boundingBox())!
    for (const side of ['x', 'y', 'width'] as const) {
      expect(Math.abs(there[side] - box[side]), `${side} at ${width}`).toBeLessThan(1)
    }
  }
})

test('opening and closing Mail on Today leaves the brief, draft and composer in place', async ({ page }) => {
  await page.goto('/')
  const heading = page.getByRole('heading', { level: 1 })
  await expect(heading).toHaveText(/^Good /)
  const field = page.getByLabel('Message Splash')
  await field.fill('A draft')
  const before = await messageBox(page).boundingBox()
  const made = chatsMade(page)
  await openApp(page, 'Mail')
  await grown(page)
  await expect(heading).toBeVisible()
  expect(await messageBox(page).boundingBox()).toEqual(before)
  await island(page, 'Mail').getByRole('button', { name: 'Close Mail' }).click()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await expect(field).toBeFocused()
  await expect(field).toHaveValue('A draft')
  expect(await messageBox(page).boundingBox()).toEqual(before)
  expect(made).toHaveLength(0)
})

test('a first message typed from the keyboard with an app open makes the chat, and the app comes along into it; Today is then clean', async ({ page }) => {
  await page.goto('/')
  const made = chatsMade(page)
  await openApp(page, 'Mail')
  await grown(page)

  // The focus reaches the field with no press, so the app stays open.
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type('Show me my latest email')
  await page.keyboard.press('Enter')
  await expect.poll(() => made.length).toBe(1)
  const chat = await made[0]
  await expect(page).toHaveURL(new RegExp(`/c/${chat}$`))
  await expect(page.locator('main').getByText('Here are your 5 latest emails.')).toBeVisible()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await expect(island(page, 'Mail')).toBeVisible()
  await expect(panel(page).locator(`a[href="/c/${chat}"]`)).toBeVisible()
  expect(await listedIds(page)).toContain(chat)

  // The next visit to Today starts clean, and an app opened there makes no chat.
  await panel(page).getByRole('link', { name: 'Today' }).focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL('/today')
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await openApp(page, 'Clock')
  await grown(page)
  expect(made).toHaveLength(1)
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

test('screenshots: each app at 640, 390 and 1280, with nothing scrolling sideways down to 320; one dark set; the Apps drawer open', async ({ page }) => {
  test.setTimeout(180_000)
  const screens = join(test.info().project.outputDir, 'apps-island-apps')

  // Each state is taken as it is made, in each theme and at each width: a reload would close
  // the island (the page keeps how a chat's island looks in memory only).
  const shoot = async (name: string) => {
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme })
      // 320, the narrowest width a screen is checked at, for the sideways check alone.
      for (const width of scheme === 'light' ? [...WIDTHS, 320] : [640]) {
        await page.setViewportSize({ width, height: HEIGHT })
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
    await page.emulateMedia({ colorScheme: 'light' })
    await page.setViewportSize({ width: 1280, height: HEIGHT })
  }

  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await shoot('reminders-list')

  await openChatWithEmail(page)
  await openApp(page, 'Reminders')
  await grown(page)
  await tickAnswered(page, 'Submit the receipt')
  await expect(tick(page, 'Submit the receipt')).toHaveCount(0)
  await island(page, 'Reminders').getByRole('button', { name: 'Done', exact: true }).click()
  await expect(tick(page, 'Submit the receipt', true)).toBeVisible()
  await say(page, 'Please delete reminder 2', 'Delete this reminder?')
  await expect(island(page, 'Reminders').getByText('Splash is asking about this one')).toBeVisible()
  await shoot('reminders-done-asked')

  await openNewChat(page)
  await say(page, "What's on tomorrow?", 'You have 3 events tomorrow.')
  await shoot('calendar-list')

  await openNewChat(page)
  await say(page, 'What time is it?', /^It's /)
  await shoot('clock')

  await page.emulateMedia({ colorScheme: 'light' })
  for (const width of [640, 1280]) {
    await page.setViewportSize({ width, height: HEIGHT })
    await page.goto('/')
    if (width === 640) await page.getByRole('button', { name: 'Chats', exact: true }).click()
    await page.getByRole('button', { name: 'Apps', exact: true }).click()
    await expect(page.getByRole('menuitem', { name: 'Clock' })).toBeVisible()
    await still(page)
    await page.screenshot({ path: join(screens, `apps-menu-${width}-light.png`) })
  }
})

test('screenshots: an app open on Today, and the popup below its name, at 640, 390 and 1280', async ({ page }) => {
  test.setTimeout(120_000)
  // Beside the other screenshots of the web app, not in this run's own output folder.
  const screens = join(test.info().project.testDir, '..', 'test-results', 'apps-switcher')
  await page.emulateMedia({ colorScheme: 'light' })
  await page.goto('/')
  await openApp(page, 'Mail')
  await grown(page)
  for (const [index, width] of WIDTHS.entries()) {
    await page.setViewportSize({ width, height: HEIGHT })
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
    await expect(page.getByRole('menu')).toHaveCSS('opacity', '1')
    await still(page)
    await page.screenshot({ path: join(screens, `${index + 1}-switcher-menu-${width}.png`) })
    await page.keyboard.press('Escape')
    await expect(page.getByRole('menuitemradio')).toHaveCount(0)
  }
})


test('Calendar labels only known samples and explains the local list', async ({ page }) => {
  await page.route('**/v0/apps/calendar/items*', async (route) => {
    const response = await route.fetch()
    const data = await response.json()
    data.rows.find((row: { ref: { kind: string } }) => row.ref.kind === 'event').origin = 'demo'
    await route.fulfill({ response, json: data })
  })
  await openNewChat(page)
  await openApp(page, 'Calendar')
  const calendar = island(page, 'Calendar')
  await expect(calendar.getByText('Saved in Splash. No external calendar sync.')).toBeVisible()
  await expect(calendar.getByText('Sample event')).toHaveCount(1)
  await expect(calendar.getByRole('listitem').filter({ hasText: 'Sample event' })).toContainText('Dentist')
})

for (const [alerts, line] of [
  [true, 'Timed reminders use Mac notifications while Splash runs.'],
  [false, 'Mac alerts are off. Reminders stay in this list.'],
  [undefined, 'Mac alert status unavailable.'],
] as const) {
  test(`Reminders show the Mac alert configuration (${alerts})`, async ({ page }) => {
    await page.route('**/v0/status', async (route) => {
      const response = await route.fetch()
      await route.fulfill({ response, json: { ...(await response.json()), reminder_alerts: alerts } })
    })
    await openNewChat(page)
    await openApp(page, 'Reminders')
    await expect(island(page, 'Reminders').getByText(line)).toBeVisible()
  })
}
