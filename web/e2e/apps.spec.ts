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

/** The bodies of the clicks the page sends from now on. */
function clicksSent(page: Page): unknown[] {
  const sent: unknown[] = []
  page.on('request', (request: Request) => {
    if (request.method() === 'POST' && /\/v0\/threads\/[^/]+\/view$/.test(request.url())) {
      sent.push(request.postDataJSON())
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
  await tick(page, 'Call the dentist').click()
  await expect(tick(page, 'Call the dentist')).toHaveCount(0)
  expect(sent.at(-1)).toMatchObject({ action: 'done', row: 2 })
  await expect(page.getByRole('button', { name: 'No', exact: true })).toHaveCount(0)
  await expect(tick(page, 'Submit the receipt')).toBeFocused()

  // It is under Done, its tick filled; ticked again, it leaves Done.
  await app.getByRole('button', { name: 'Done', exact: true }).click()
  await expect(tick(page, 'Call the dentist', true)).toBeVisible()
  await tick(page, 'Call the dentist', true).click()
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

test('another app from the Apps menu takes the open one’s place, with no close and no morph; the open one again sends nothing', async ({ page }) => {
  const id = await openNewChat(page)
  const sent = clicksSent(page)
  await openApp(page, 'Mail')
  await grown(page)
  await watchPhases(page)

  await openApp(page, 'Reminders')
  await expect(island(page, 'Reminders')).toBeVisible()
  await expect(island(page, 'Reminders').getByRole('heading', { level: 2 })).toHaveText('Reminders')
  await grown(page)
  expect(await phasesSeen(page)).toEqual(['open'])
  expect(sent).toEqual([{ action: 'start', app: 'mail' }, { action: 'start', app: 'reminders' }])
  const read = await page.request.get(`/v0/threads/${id}`)
  expect(((await read.json()) as { view: { app: string } }).view.app).toBe('reminders')
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')

  // Reminders again: it is open already, so nothing is sent and nothing moves.
  await openApp(page, 'Reminders')
  await page.waitForTimeout(400)
  expect(sent).toHaveLength(2)
  expect(await phasesSeen(page)).toEqual(['open'])
})

test('the assistant opens Reminders out of Splash, then Calendar in its place', async ({ page }) => {
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await grown(page)
  await expect(island(page, 'Reminders').getByText('Submit the receipt')).toBeVisible()
  await watchPhases(page)
  await say(page, "What's on tomorrow?", 'You have 3 events tomorrow.')
  const app = island(page, 'Calendar')
  await expect(app.getByRole('button', { name: 'Tomorrow', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(app.getByRole('listitem')).toHaveCount(3)
  await expect(app.getByRole('listitem').nth(1)).toContainText('12:30 PM')
  await expect(app.getByRole('listitem').nth(1)).toContainText('The Thai place near the office')
  expect(await phasesSeen(page)).toEqual(['open'])

  // Its tabs list again; the rows are not controls.
  await app.getByRole('button', { name: 'This week', exact: true }).click()
  await expect(app.getByRole('listitem')).toHaveCount(6)
  await expect(app.getByRole('listitem').getByRole('button')).toHaveCount(0)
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

test('the Clock shows the time it was sent, and keeps it going by the page’s own clock', async ({ page }) => {
  // The page's clock starts early in this minute, so no minute of its own turns before the
  // two moved on by hand.
  const start = new Date()
  start.setSeconds(5, 0)
  await page.clock.install({ time: start })
  await openNewChat(page)
  await say(page, 'What time is it?', /^It's \d{1,2}:\d{2} [AP]M\.$/)
  const app = island(page, 'Clock')
  await expect(app.getByText('Still to come today')).toBeVisible()
  const time = app.locator('p.font-display')
  const first = (await time.innerText()).replace(/\s+/g, ' ')
  const said = await page.locator('main').getByText(/^It's /).innerText()
  expect(said).toBe(`It's ${first}.`)
  await page.clock.fastForward('02:00')
  const minutes = (text: string) => {
    const [, h, m, half] = /^(\d{1,2}):(\d{2}) ([AP]M)$/.exec(text)!
    return ((Number(h) % 12) + (half === 'PM' ? 12 : 0)) * 60 + Number(m)
  }
  await expect
    .poll(async () => (minutes((await time.innerText()).replace(/\s+/g, ' ')) - minutes(first) + 1440) % 1440)
    .toBe(2)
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
  await tick(page, 'Submit the receipt').click()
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
