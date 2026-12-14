import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// Mail's island and the Splash character, against the stand-in backend (mock/server.mjs).
// The island is the page's: what is open in each chat's island is kept by the page alone,
// and a list the assistant shows opens in it only when it arrives live for the chat on the
// screen. The fixture fails any test whose page asked another origin. The stand-in's
// Starred tab holds two emails, its Unread tab enough to scroll, and a search for "policy"
// finds a long email.

/** A new, empty chat, opened. Returns its id. */
async function openNewChat(page: Page): Promise<string> {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  await expect(page.getByLabel('Message Splash')).toBeVisible()
  return id
}

/** Every call the page makes from now on that is not a read: method and path. */
function writesSent(page: Page): string[] {
  const sent: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (request.method() !== 'GET' && url.pathname.startsWith('/v0/')) sent.push(`${request.method()} ${url.pathname}`)
  })
  return sent
}

const island = (page: Page) => page.getByRole('region', { name: 'Mail' })

/** Mail from the Apps menu of the docked panel. */
async function openMail(page: Page) {
  await page.getByRole('button', { name: 'Apps' }).click()
  await page.getByRole('menuitem', { name: 'Mail' }).click()
  await expect(island(page)).toBeVisible()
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

/** The island is gone; Splash is home. */
async function closed(page: Page) {
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await expect(page.locator('.splash')).not.toHaveAttribute('data-away', '')
}

test('Splash is no launcher: a press on it opens nothing', async ({ page }) => {
  await openNewChat(page)
  await page.locator('.splash').click()
  await page.waitForTimeout(600)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await expect(page.locator('.splash')).not.toHaveAttribute('role', /./)
})

test('Apps → Mail opens the island from Splash, with each sender by name; its close button closes it; nothing is sent', async ({ page }) => {
  await openNewChat(page)
  const sent = writesSent(page)
  await openMail(page)
  await grown(page)
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')
  await expect(island(page).getByRole('heading', { name: 'Mail' })).toBeVisible()
  await expect(island(page)).not.toContainText('as of')
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()
  await expect(island(page)).not.toContainText('mark.davies@example.com')
  await expect(island(page).getByRole('button', { name: /billing@acme-accounting\.example/ })).toBeVisible()

  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await closed(page)
  await expect(page.getByLabel('Message Splash')).toBeFocused()
  expect(sent).toEqual([])
})

test('a press on the message box keeps it open: the field takes the focus, and a message is typed and sent with the app in view', async ({ page }) => {
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  const field = page.getByLabel('Message Splash')
  await field.click()
  await expect(field).toBeFocused()
  await page.keyboard.type('Summarize the second one')
  // Splash is the island while it is open: your typing does not bring it back.
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible() // the answer is in
  await page.waitForTimeout(400)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')
})

test('a press outside closes it, and so does Escape inside it', async ({ page }) => {
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  // The empty conversation, under the island and over the message box.
  await page.mouse.click(700, 560)
  await closed(page)

  await openMail(page)
  await grown(page)
  await island(page).getByLabel('Search mail').focus()
  await page.keyboard.press('Escape')
  await closed(page)
  await expect(page.getByLabel('Message Splash')).toBeFocused()
})

test('a press on the chat keeps it open: a card answered beside it, and the answer; a press on the page around them closes it', async ({ page }) => {
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  // The stand-in asks before adding this reminder.
  await page.getByLabel('Message Splash').fill('Remind me Thursday at four to submit the receipt.')
  await page.getByLabel('Message Splash').press('Enter')
  const card = page.locator('main').getByRole('group', { name: 'Add this reminder?' })
  await expect(card).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()

  await card.getByRole('button', { name: 'Add reminder' }).click()
  await expect(page.locator('main').locator('.answer')).toHaveText(
    "Done. I'll remind you on Thursday at four to submit the receipt.",
  )
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
  await page.waitForTimeout(400)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()

  // The answer, pressed: still open.
  await page.locator('main .answer').click()
  await page.waitForTimeout(400)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  // The page beside the turn: closed.
  const turn = (await page.locator('main .turn').boundingBox())!
  const beside = { x: turn.x - 12, y: turn.y + turn.height / 2 }
  expect(
    await page.evaluate(({ x, y }) => {
      const there = document.elementFromPoint(x, y)
      return there !== null && there.closest('.turn, .island-wrap, form') === null
    }, beside),
  ).toBe(true)
  await page.mouse.click(beside.x, beside.y)
  await closed(page)
})

test('a conversation opens newest first, its older read messages folded to one line; one opens on a press, and from the keyboard', async ({ page }) => {
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  // Its row says how many messages it has.
  const row = island(page).getByRole('button', { name: /Mark Davies.*3 messages\./ })
  await expect(row).toBeVisible()
  await expect(island(page).getByRole('button', { name: /Amazon.*messages\./ })).toHaveCount(0)
  await row.click()
  await expect(island(page).getByRole('heading', { name: 'Re: Hiking trip Saturday' })).toBeVisible()

  const messages = island(page).locator('.island-scroll .divide-y > div')
  await expect(messages).toHaveCount(3)
  const heads = await messages.evaluateAll((each) =>
    each.map((message) => [...message.querySelectorAll('span')].slice(0, 2).map((span) => span.textContent)),
  )
  expect(heads).toEqual([
    ['Mark Davies', 'Today, 9:27 AM'],
    ['You', 'Yesterday, 8:15 PM'],
    ['Mark Davies', 'Mon, 7:48 PM'],
  ])
  // The newest, unread, is open.
  await expect(messages.nth(0).getByText('The forecast looks clear.', { exact: false })).toBeVisible()
  await expect(messages.nth(0).getByRole('button')).toHaveCount(0)

  const you = island(page).getByRole('button', { name: /^You Yesterday, 8:15 PM/ })
  const ridge = island(page).getByRole('button', { name: /^Mark Davies Mon, 7:48 PM/ })
  await expect(you).toHaveAttribute('aria-expanded', 'false')
  await expect(ridge).toHaveAttribute('aria-expanded', 'false')
  // Folded: one line, its first line only.
  await expect(ridge).toContainText('Want to do the ridge loop on Saturday?')
  await expect(messages.nth(2).locator('p')).toHaveCount(0)
  const line = (await ridge.boundingBox())!
  expect(line.height).toBeLessThan(56)

  await ridge.click()
  await expect(ridge).toHaveAttribute('aria-expanded', 'true')
  await expect(messages.nth(2).locator('p')).toHaveText(
    'Want to do the ridge loop on Saturday? It is about four hours, so we would be back by lunch.\n\nMark',
  )
  await expect(you).toHaveAttribute('aria-expanded', 'false')

  // From the keyboard: Enter opens it, Space folds it again; the focus stays on it.
  await you.focus()
  await page.keyboard.press('Enter')
  await expect(you).toHaveAttribute('aria-expanded', 'true')
  await expect(messages.nth(1).locator('p')).toHaveText('Still on for Saturday? What time should we meet?')
  await page.keyboard.press('Space')
  await expect(you).toHaveAttribute('aria-expanded', 'false')
  await expect(messages.nth(1).locator('p')).toHaveCount(0)
  await expect(you).toBeFocused()
})

test('read again, an open conversation keeps what was opened and folded; a message that arrived is open on top', async ({ page }) => {
  // The second read of the conversation: every message read now, and Sarah's reply on top.
  let reads = 0
  await page.route('**/v0/apps/mail/items/*', async (route) => {
    reads += 1
    const response = await route.fetch()
    if (reads === 1) return route.fulfill({ response })
    const email = (await response.json()) as { messages: { unread: boolean }[] }
    const messages = [
      { who: 'Sarah Chen', when: 'Today, 10:02 AM', text: 'Can I come too?', unread: true },
      ...email.messages.map((message) => ({ ...message, unread: false })),
    ]
    await route.fulfill({ response, json: { ...email, messages } })
  })
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  await island(page).getByRole('button', { name: /Mark Davies.*3 messages\./ }).click()
  const you = island(page).getByRole('button', { name: /^You Yesterday, 8:15 PM/ })
  const ridge = island(page).getByRole('button', { name: /^Mark Davies Mon, 7:48 PM/ })
  await ridge.click()
  await expect(ridge).toHaveAttribute('aria-expanded', 'true')
  expect(reads).toBe(1)

  // Back to the window: the open email is read again.
  await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')))
  const messages = island(page).locator('.island-scroll .divide-y > div')
  await expect(messages).toHaveCount(4)
  expect(reads).toBe(2)
  await expect(messages.nth(0)).toContainText('Can I come too?')
  await expect(messages.nth(0).getByRole('button')).toHaveCount(0)
  // The newest when it opened, read now: still open, never a fold.
  await expect(messages.nth(1)).toContainText('The forecast looks clear.')
  await expect(messages.nth(1).getByRole('button')).toHaveCount(0)
  await expect(you).toHaveAttribute('aria-expanded', 'false')
  await expect(ridge).toHaveAttribute('aria-expanded', 'true')
  await expect(messages.nth(3).locator('p')).toContainText('Want to do the ridge loop on Saturday?')
})

test.describe('in a short window', () => {
  test.use({ viewport: { width: 1280, height: 600 } })

  test('a folded message opened is brought into sight in the island; folded again, nothing scrolls', async ({ page }) => {
    await openNewChat(page)
    await openMail(page)
    await grown(page)
    await island(page).getByRole('button', { name: /Mark Davies.*3 messages\./ }).click()
    await expect(island(page).getByRole('heading', { name: 'Re: Hiking trip Saturday' })).toBeVisible()
    await settled(page)
    const scroller = island(page).locator('.island-scroll')
    const ridge = island(page).getByRole('button', { name: /^Mark Davies Mon, 7:48 PM/ })
    await ridge.click()
    await expect(ridge).toHaveAttribute('aria-expanded', 'true')
    const text = island(page).locator('.island-scroll .divide-y > div').nth(2).locator('p')
    await expect(text).toContainText('Mark')
    const inSight = () =>
      text.evaluate((p) => {
        const box = p.closest('.island-scroll')!.getBoundingClientRect()
        // Its box, not where its fade starts it.
        const end = p.parentElement!.getBoundingClientRect().bottom
        return end <= box.bottom + 1
      })
    expect(await inSight()).toBe(true)
    // It had to scroll to show it: the end of the text was below the edge.
    expect(await scroller.evaluate((el) => el.scrollTop)).toBeGreaterThan(0)

    const before = await scroller.evaluate((el) => el.scrollTop)
    await ridge.click()
    await expect(ridge).toHaveAttribute('aria-expanded', 'false')
    expect(await scroller.evaluate((el) => el.scrollTop)).toBeLessThanOrEqual(before)
  })
})

test('a press while it grows turns it back home', async ({ page }) => {
  await openNewChat(page)
  await openMail(page)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await page.mouse.click(700, 400)
  await closed(page)
})

test('Mail the assistant opens grows out of Splash, and closes', async ({ page }) => {
  // The chat is reached in the app: its first message is sent from the new-chat screen.
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type('Show me my latest email')
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  // The island moves as it opens: the list came live while you were in the chat.
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations()
      .some((animation) => animation instanceof CSSTransition),
  )
  await expect(page.getByText('Here are your 5 latest emails.')).toBeVisible()
  await grown(page)
  // Open is on the turn's line all the same, so it reads the same read back.
  await expect(page.locator('main').getByRole('button', { name: 'Open latest emails' })).toBeVisible()
  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await closed(page)
})

const panel = (page: Page) => page.getByRole('navigation', { name: 'Conversations' })

/** How many transitions run on the island and on Splash. */
const moving = (page: Page) =>
  page.evaluate(
    () =>
      [...document.querySelectorAll('.island-wrap, .splash')]
        .flatMap((element) => element.getAnimations({ subtree: true }))
        .filter((animation) => animation instanceof CSSTransition).length,
  )

test('coming back to a chat draws its island as it was left, at once and with no motion; the new-chat screen keeps its own', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await grown(page)
  await tab(page, 'Starred').click()
  await island(page).getByRole('button', { name: /People Team/ }).click()
  await expect(island(page).getByRole('heading', { name: 'The new travel policy, in full' })).toBeVisible()

  // Left from the keyboard, so no press lands outside the island first.
  await panel(page).getByRole('link', { name: 'Travel policy changes' }).focus()
  await page.keyboard.press('Enter')
  await expect(page).not.toHaveURL(new RegExp(`/c/${id}$`))
  await expect(page.locator('.island-wrap')).toHaveCount(0)

  // The new-chat screen: an island of its own, closed.
  await panel(page).getByRole('button', { name: 'New chat' }).focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/$/)
  await expect(page.locator('.island-wrap')).toHaveCount(0)

  await page.goBack()
  await page.goBack()
  await expect(page).toHaveURL(new RegExp(`/c/${id}$`))
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  expect(await moving(page)).toBe(0)
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')
  await expect(island(page).getByRole('heading', { name: 'The new travel policy, in full' })).toBeVisible()
  await page.locator('#mail-back').click()
  await expect(tab(page, 'Starred')).toHaveAttribute('aria-pressed', 'true')
})

test('a list the assistant shows for a chat not on the screen is only offered: Open opens it in that chat', async ({ page }) => {
  const id = await openNewChat(page)
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type('Show me my latest email')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  // Away before its list comes (the look-up takes about two seconds).
  await panel(page).getByRole('link', { name: 'Travel policy changes' }).focus()
  await page.keyboard.press('Enter')
  await expect(page).not.toHaveURL(new RegExp(`/c/${id}$`))
  await page.waitForTimeout(3000)
  await expect(page.locator('.island-wrap')).toHaveCount(0)

  await page.goBack()
  await expect(page).toHaveURL(new RegExp(`/c/${id}$`))
  await expect(page.locator('main').getByText('Here are your 5 latest emails.')).toBeVisible()
  await page.waitForTimeout(400)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await page.locator('main').getByRole('button', { name: 'Open latest emails' }).click()
  await grown(page)
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()
})

test('Open pressed puts the focus on the app’s name in the island once it is open; closing gives it back to Open', async ({ page }) => {
  await openNewChat(page)
  await page.getByLabel('Message Splash').focus()
  await page.keyboard.type('Show me my latest email')
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText('Here are your 5 latest emails.')).toBeVisible()
  await grown(page)
  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await closed(page)

  const offer = page.locator('main').getByRole('button', { name: 'Open latest emails' })
  await offer.focus()
  await page.keyboard.press('Enter')
  await grown(page)
  await expect(island(page).getByRole('button', { name: 'Switch app, current: Mail' })).toBeFocused()
  await page.keyboard.press('Escape')
  await closed(page)
  await expect(offer).toBeFocused()
})

test('asked, Splash goes back from the open email to its list, and closes the island; the next message says nothing is open', async ({ page }) => {
  await openNewChat(page)
  const screens: unknown[] = []
  page.on('request', (request) => {
    if (request.method() === 'POST' && /\/v0\/threads\/[^/]+\/messages$/.test(new URL(request.url()).pathname)) {
      screens.push((request.postDataJSON() as { screen: unknown }).screen)
    }
  })
  await openMail(page)
  await grown(page)
  await tab(page, 'Starred').click()
  await island(page).getByRole('button', { name: /People Team/ }).click()
  await expect(island(page).getByRole('heading', { name: 'The new travel policy, in full' })).toBeVisible()

  const field = page.getByLabel('Message Splash')
  await field.click()
  await page.keyboard.type('go back')
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText('Back to the list.')).toBeVisible()
  // The list the email is on, as the page holds it; the focus stays in the message field.
  await expect(page.locator('#mail-back')).toHaveCount(0)
  await expect(tab(page, 'Starred')).toHaveAttribute('aria-pressed', 'true')
  await expect(island(page).getByRole('button', { name: /People Team/ })).toBeVisible()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await expect(field).toBeFocused()
  expect(screens[0]).toMatchObject({ app: 'mail', what: { tab: 'starred' }, rows: [], open: { kind: 'mail' } })

  await page.keyboard.type('close it')
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText('Closed Mail.')).toBeVisible()
  await closed(page)
  await expect(field).toBeFocused()
  expect(screens[1]).toMatchObject({ app: 'mail', what: { tab: 'starred' }, open: null })

  await page.keyboard.type('thanks')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
  await expect.poll(() => screens.length).toBe(3)
  expect(screens[2]).toBeNull()
})

test('asked, Splash opens the Clock with nothing open, and a day with nothing on opens Calendar on its empty line', async ({ page }) => {
  await openNewChat(page)
  const screens: unknown[] = []
  page.on('request', (request) => {
    if (request.method() === 'POST' && /\/v0\/threads\/[^/]+\/messages$/.test(new URL(request.url()).pathname)) {
      screens.push((request.postDataJSON() as { screen: unknown }).screen)
    }
  })
  const field = page.getByLabel('Message Splash')
  await field.click()
  await page.keyboard.type('open the clock')
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText('Opened Clock.')).toBeVisible()
  const clock = page.getByRole('region', { name: 'Clock' })
  await expect(clock.locator('p.font-display')).toBeVisible()
  await expect(clock.locator('[data-row]')).toHaveCount(0)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  await page.keyboard.type('open my calendar on the day after tomorrow')
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText(/^Nothing is on for /)).toBeVisible()
  // The Clock draws none of its list, so the message says no row of it is in sight.
  expect(screens[1]).toMatchObject({ app: 'clock', rows: [], open: null })
  const calendar = page.getByRole('region', { name: 'Calendar' })
  await expect(calendar.getByText('Nothing on.')).toBeVisible()
  await expect(calendar.locator('[data-row]')).toHaveCount(0)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
})

test('after a reload a list the assistant showed is only offered, also on a turn joined while it runs', async ({ page }) => {
  // A turn running when the page loads is joined from its start: its list is history.
  const id = await openNewChat(page)
  await page.request.post(`/v0/threads/${id}/messages`, { data: { text: 'hello', client_id: 'first' } })
  const running = page.request.post(`/v0/threads/${id}/messages`, {
    data: { text: 'Show me my latest email', client_id: 'elsewhere' },
  })
  await page.reload()
  await expect(page.locator('main').getByText('Here are your 5 latest emails.')).toBeVisible()
  await page.waitForTimeout(400)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await running

  // Read back after it ended: the same.
  await page.reload()
  await expect(page.locator('main').getByRole('button', { name: 'Open latest emails' })).toBeVisible()
  await page.waitForTimeout(400)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await page.locator('main').getByRole('button', { name: 'Open latest emails' }).click()
  await grown(page)
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()
})

/** The island's size now: shown (its clip), laid out (always the cap), its content's, and the floor. */
async function sizeOf(page: Page) {
  return page.locator('.island').evaluate((el: HTMLElement) => {
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
    const content = el.querySelector<HTMLElement>('.island-content')!
    return {
      shown: parseFloat(el.style.getPropertyValue('--island-h')),
      box: el.offsetHeight,
      content: content.offsetHeight,
      floor: 20 * rem,
      cap: Math.min(0.62 * innerHeight, innerHeight - 14 * rem),
      top: el.getBoundingClientRect().top,
    }
  })
}

const tab = (page: Page, name: string) => island(page).getByRole('button', { name, exact: true })

/** Waits until no transition of the island's clip runs. */
async function settled(page: Page) {
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations()
      .every((animation) => !(animation instanceof CSSTransition) || animation.playState !== 'running'),
  )
}

test('the island is as high as its content, between the floor and the cap', async ({ page }) => {
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  const five = await sizeOf(page)
  expect(five.box).toBeCloseTo(five.cap, 0)
  expect(five.shown).toBe(five.content)
  expect(five.shown).toBeGreaterThan(five.floor)
  expect(five.shown).toBeLessThan(five.cap)

  // Two rows: the floor holds it, so it never looks like a stub.
  await tab(page, 'Starred').click()
  await expect(island(page).getByRole('button', { name: /People Team/ })).toBeVisible()
  await settled(page)
  const two = await sizeOf(page)
  expect(two.shown).toBeCloseTo(two.floor, 0)
  expect(two.box).toBe(five.box)

  // Many rows: the cap holds it, and the rows scroll inside under the pinned head.
  await tab(page, 'Unread').click()
  await expect(island(page).getByRole('button', { name: /Insurance Desk/ })).toBeAttached()
  await settled(page)
  const many = await sizeOf(page)
  expect(many.shown).toBeCloseTo(many.cap, 0)
  const rows = island(page).locator('.island-scroll')
  expect(await rows.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true)
  await expect(rows).toHaveAttribute('data-below', '')
  await expect(rows).not.toHaveAttribute('data-above')
  const search = island(page).getByLabel('Search mail')
  const before = (await search.boundingBox())!.y
  await rows.evaluate((el) => el.scrollTo(0, el.scrollHeight))
  await expect(rows).toHaveAttribute('data-above', '')
  await expect(rows).not.toHaveAttribute('data-below')
  expect((await search.boundingBox())!.y).toBe(before)
  await expect(tab(page, 'Unread')).toBeInViewport()
  const last = (await island(page).getByRole('button', { name: /Insurance Desk/ }).boundingBox())!
  expect(last.y + last.height).toBeLessThanOrEqual(many.top + many.shown)
})

test('another list starts at its top, not where the last one was scrolled to', async ({ page }) => {
  // A window low enough that the five latest scroll too.
  await page.setViewportSize({ width: 1280, height: 560 })
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  await tab(page, 'Unread').click()
  await expect(island(page).getByRole('button', { name: /Insurance Desk/ })).toBeAttached()
  const rows = island(page).locator('.island-scroll')
  await rows.evaluate((el) => el.scrollTo(0, el.scrollHeight))
  await tab(page, 'All').click()
  await expect(island(page).getByRole('button', { name: /Insurance Desk/ })).toHaveCount(0)
  expect(await rows.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true)
  expect(await rows.evaluate((el) => el.scrollTop)).toBe(0)
  await expect(rows).not.toHaveAttribute('data-above')
})

test('a long email scrolls under its pinned subject', async ({ page }) => {
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  await island(page).getByLabel('Search mail').fill('policy')
  await island(page).getByLabel('Search mail').press('Enter')
  await island(page).getByRole('button', { name: /The new travel policy, in full/ }).click()
  const subject = island(page).getByRole('heading', { name: 'The new travel policy, in full' })
  await expect(subject).toBeVisible()
  await settled(page)
  const size = await sizeOf(page)
  expect(size.shown).toBeCloseTo(size.cap, 0)
  const body = island(page).locator('.island-scroll')
  expect(await body.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true)
  const before = (await subject.boundingBox())!.y
  await body.evaluate((el) => el.scrollTo(0, el.scrollHeight))
  await expect(body).toHaveAttribute('data-above', '')
  expect((await subject.boundingBox())!.y).toBe(before)
  await expect(island(page).getByText('The People Team', { exact: false }).last()).toBeInViewport()
})

test('a change of height eases on the clip, from where it is; the box itself never changes height', async ({ page }) => {
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  await tab(page, 'Starred').click()
  await expect(island(page).getByRole('button', { name: /People Team/ })).toBeVisible()
  await settled(page)
  const from = await sizeOf(page)
  await island(page).getByRole('button', { name: /People Team/ }).click()
  // Halfway through, the shown edge is between the two heights; the box is the cap all along.
  const run = await page.locator('.island').evaluate(async (el: HTMLElement) => {
    const clip = () =>
      el.getAnimations().find((a) => a instanceof CSSTransition && a.transitionProperty === 'clip-path') as
        | CSSTransition
        | undefined
    let transition = clip()
    for (let frame = 0; !transition && frame < 120; frame++) {
      await new Promise(requestAnimationFrame)
      transition = clip()
    }
    if (!transition) return null
    const timing = transition.effect!.getTiming()
    transition.pause()
    transition.currentTime = Number(timing.duration) / 2
    const half = getComputedStyle(el).clipPath
    const box = el.offsetHeight
    transition.play()
    await transition.finished
    return { duration: timing.duration, easing: timing.easing, half, box }
  })
  expect(run).not.toBeNull()
  expect(run!.duration).toBe(400)
  expect(run!.easing?.replace(/\s/g, '')).toBe('cubic-bezier(0.32,0.72,0,1)')
  expect(run!.box).toBe(from.box)
  const to = await sizeOf(page)
  expect(to.shown).toBeGreaterThan(from.shown)
  const half = Number(/calc\(100% - ([\d.]+)px\)/.exec(run!.half)?.[1])
  expect(half).toBeGreaterThan(from.shown)
  expect(half).toBeLessThan(to.shown)
})

test('opening takes 680ms and closing 520ms, on the strong curves, the app fading in over the last third', async ({ page }) => {
  await openNewChat(page)
  /** The island's running transitions, by property, with their timing. */
  const timings = () =>
    page.locator('.island').evaluate((el) =>
      Object.fromEntries(
        el
          .getAnimations({ subtree: true })
          .filter((a): a is CSSTransition => a instanceof CSSTransition)
          .map((a) => {
            const timing = a.effect!.getTiming()
            const layer = (a.effect as KeyframeEffect).target as Element
            return [
              `${layer.className.split(' ')[0]} ${a.transitionProperty}`,
              {
                duration: Math.round(Number(timing.duration)),
                delay: Math.round(timing.delay ?? 0),
                easing: timing.easing?.replace(/\s/g, ''),
              },
            ]
          }),
      ),
    )
  const IN_OUT = 'cubic-bezier(0.77,0,0.175,1)'
  const DRAWER = 'cubic-bezier(0.32,0.72,0,1)'
  const EXPO = 'cubic-bezier(0.87,0,0.13,1)'
  await page.getByRole('button', { name: 'Apps' }).click()
  await page.getByRole('menuitem', { name: 'Mail' }).click()
  await page.waitForFunction(() =>
    document.querySelector('.island')?.getAnimations().some((a) => a instanceof CSSTransition),
  )
  const opening = await timings()
  expect(opening['island transform']).toEqual({ duration: 680, delay: 0, easing: DRAWER })
  expect(opening['island clip-path']).toEqual({ duration: 680, delay: 0, easing: EXPO })
  expect(opening['island-content opacity']).toMatchObject({ duration: 227, delay: 453 })
  await grown(page)

  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await page.waitForFunction(() =>
    document.querySelector('.island')?.getAnimations().some((a) => a instanceof CSSTransition),
  )
  const closing = await timings()
  expect(closing['island transform']).toEqual({ duration: 520, delay: 0, easing: IN_OUT })
  expect(closing['island clip-path']).toEqual({ duration: 520, delay: 0, easing: EXPO })
  await closed(page)
})

test('a press inside the island’s box but under its shown edge is a press outside', async ({ page }) => {
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  await tab(page, 'Starred').click()
  await expect(island(page).getByRole('button', { name: /People Team/ })).toBeVisible()
  await settled(page)
  const size = await sizeOf(page)
  const box = (await page.locator('.island').boundingBox())!
  expect(size.top + size.shown + 40).toBeLessThan(box.y + box.height)
  await page.mouse.click(box.x + box.width / 2, size.top + size.shown + 40)
  await closed(page)
})

/** A point on the screen. */
type Point = { x: number; y: number }

/** An animation started from code, as recorded: what it moves, how long, on what curve. */
interface Move {
  what: string[]
  duration: number
  easing: string
}

/**
 * Where Splash island and Splash at home were on one frame, and the new-chat screen's
 * message box: where it was, and its own animations then.
 */
interface Frame {
  /** The island's top centre, which is Splash's centre while it is Splash-sized. */
  island: Point
  /** The centre of Splash's body at home. */
  splash: Point
  /** The top of the message box. */
  box: number
  moves: Move[]
}

/**
 * Records, on the page, the frame Splash island is drawn at home on (`homeFrame`, once),
 * the first frame of its closing (`closingFrame`, once), and then every frame while it is
 * there (`lastFrame`, the newest).
 */
async function watchFrames(page: Page) {
  await page.evaluate(() => {
    const w = window as unknown as { homeFrame?: Frame; closingFrame?: Frame; lastFrame?: Frame }
    const frame = (): Frame | undefined => {
      const section = document.querySelector<HTMLElement>('.island')
      const body = document.querySelector('.splash:not([data-place]) .splash-hop')
      const field = document.getElementById('message')
      if (!section || !body || !field) return undefined
      // The island is moved and scaled about its top centre (index.css, theme/island.ts).
      const drawn = section.getBoundingClientRect()
      const scale = drawn.width / section.offsetWidth
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
      const splash = body.getBoundingClientRect()
      // The message box: the column's part that holds the message field.
      const box = field.closest('.max-w-column > *')!
      return {
        island: { x: drawn.left + drawn.width / 2, y: drawn.top + scale * 1.05 * rem },
        splash: { x: splash.left + splash.width / 2, y: splash.top + splash.height / 2 },
        box: field.closest('form')!.getBoundingClientRect().top,
        moves: box.getAnimations().map((animation) => {
          const effect = animation.effect as KeyframeEffect
          const timing = effect.getTiming()
          return {
            what: Object.keys(effect.getKeyframes()[0]).filter((key) => !['offset', 'easing', 'composite', 'computedOffset'].includes(key)),
            duration: Number(timing.duration),
            easing: String(timing.easing).replace(/\s/g, ''),
          }
        }),
      }
    }
    new MutationObserver(() => {
      const phase = document.querySelector('.island-wrap')?.getAttribute('data-phase')
      if (!w.homeFrame && phase === 'home') w.homeFrame = frame()
      if (!w.closingFrame && phase === 'closing') w.closingFrame = frame()
    }).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['data-phase'] })
    const loop = () => {
      w.lastFrame = frame() ?? w.lastFrame
      requestAnimationFrame(loop)
    }
    requestAnimationFrame(loop)
  })
}

const frameOf = (page: Page, which: 'homeFrame' | 'closingFrame' | 'lastFrame') =>
  page.evaluate((key) => (window as unknown as Record<string, Frame>)[key], which)

/** How visible `locator` is: its opacity times its ancestors'. */
const seen = (locator: ReturnType<Page['locator']>) =>
  locator.evaluate((element) => {
    let opacity = 1
    for (let at: Element | null = element; at; at = at.parentElement) opacity *= Number(getComputedStyle(at).opacity)
    return opacity
  })

const EXPO = 'cubic-bezier(0.87,0,0.13,1)'

test('on the new-chat screen Apps → Mail opens Splash island over it in a chat’s layout: it grows out of Splash at home on the message box as the box glides down, and folds back onto it as the box glides back to the middle', async ({ page }) => {
  await page.goto('/')
  const heading = page.getByRole('heading', { level: 1 })
  await expect(heading).toHaveText(/^Good /)
  const form = page.getByLabel('Message Splash').locator('xpath=ancestor::form')
  const centred = (await form.boundingBox())!
  const sent = writesSent(page)
  await watchFrames(page)
  await openMail(page)
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations()
      .some((animation) => animation instanceof CSSTransition && animation.transitionProperty === 'transform'),
  )
  await grown(page)
  await expect(page).toHaveURL(/\/$/)

  // It grows from Splash at home, on the message box's top edge, as the box starts down
  // from the middle, over the island's opening and on its curve.
  const start = await frameOf(page, 'homeFrame')
  expect(Math.abs(start.island.x - start.splash.x)).toBeLessThan(1)
  expect(Math.abs(start.island.y - start.splash.y)).toBeLessThan(1)
  expect(Math.abs(start.box - centred.y)).toBeLessThan(1)
  expect(start.splash.y).toBeLessThan(start.box)
  expect(start.box - start.splash.y).toBeLessThan(30)
  expect(start.moves).toEqual([{ what: ['transform'], duration: 680, easing: EXPO }])

  // Open: the greeting has stepped away, the box is at the bottom under the island, and
  // Splash is the island.
  await expect.poll(() => seen(heading)).toBe(0)
  const bottom = (await form.boundingBox())!
  expect(bottom.y).toBeGreaterThan(centred.y + 100)
  await expect(page.locator('.splash:not([data-place])')).toHaveAttribute('data-away', '')
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()
  // It stays open.
  await page.waitForTimeout(800)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  // Closed, the box glides back to the middle over the island's closing, and the island
  // folds onto Splash at home where the box arrives, with Splash beside the greeting again.
  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  const closing = await frameOf(page, 'closingFrame')
  expect(closing.moves).toEqual([{ what: ['transform'], duration: 520, easing: EXPO }])
  expect(Math.abs(closing.box - bottom.y)).toBeLessThan(1)
  const end = await frameOf(page, 'lastFrame')
  expect(Math.abs(end.island.x - end.splash.x)).toBeLessThan(4)
  expect(Math.abs(end.island.y - end.splash.y)).toBeLessThan(4)
  expect(Math.abs(end.box - centred.y)).toBeLessThan(4)
  await expect.poll(() => seen(heading)).toBe(1)
  await expect.poll(async () => Math.abs((await form.boundingBox())!.y - centred.y)).toBeLessThan(1)
  await expect(page.locator('.splash')).toHaveCount(1)
  await expect(page.locator('.splash[data-place="greeting"]')).not.toHaveAttribute('data-away', '')
  await expect(page.getByLabel('Message Splash')).toBeFocused()
  await expect(page).toHaveURL(/\/$/)
  expect(sent).toEqual([])
})

/**
 * On the new-chat screen: whether the message box's form is still the one marked on the
 * page, what the box's own animations move, and for the greeting, Splash beside it and the
 * suggestions their `display` and whether they animate.
 */
async function screenNow(page: Page) {
  return page.evaluate(() => {
    const w = window as unknown as { form?: Element }
    const form = document.getElementById('message')!.closest('form')!
    const box = form.closest('.max-w-column > *')!
    const steps = [
      document.querySelector('h1')!,
      document.querySelector('.splash[data-place="greeting"]')!.parentElement!,
      [...document.querySelectorAll('button')].find((button) => button.textContent === "What's due this week?")!.parentElement!,
    ]
    return {
      same: form === w.form,
      box: box.getAnimations().map((animation) => Object.keys((animation.effect as KeyframeEffect).getKeyframes()[0])),
      steps: steps.map((step) => ({ display: getComputedStyle(step).display, moving: step.getAnimations().length > 0 })),
    }
  })
}

test('on the new-chat screen the message box is one element throughout, moved by transform, keeping its words and caret; nothing steps away by `display`', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  const field = page.getByLabel('Message Splash')
  await field.fill('Remember the milk')
  await field.evaluate((element: HTMLTextAreaElement) => element.setSelectionRange(4, 4))
  await page.evaluate(() => {
    ;(window as unknown as { form: Element }).form = document.getElementById('message')!.closest('form')!
  })

  for (const step of ['open', 'close'] as const) {
    if (step === 'open') await openMail(page)
    else await island(page).getByRole('button', { name: 'Close Mail' }).click()
    // While it moves: the same box, moving by transform, and every part that steps away
    // or comes back is still laid out while it does.
    await page.waitForFunction(() =>
      document.getElementById('message')!.closest('.max-w-column > *')!.getAnimations().length > 0,
    )
    const moving = await screenNow(page)
    expect(moving.same, step).toBe(true)
    expect(moving.box, step).toEqual([expect.arrayContaining(['transform'])])
    expect(moving.steps.some((part) => part.moving), step).toBe(true)
    for (const part of moving.steps) expect(part.display, step).not.toBe('none')
    if (step === 'open') await grown(page)
    else await expect(page.locator('.island-wrap')).toHaveCount(0)
    const after = await screenNow(page)
    expect(after.same, step).toBe(true)
    for (const part of after.steps) expect(part.display, step).not.toBe('none')
  }
  await expect(field).toBeFocused()
  await expect(field).toHaveValue('Remember the milk')
  expect(await field.evaluate((element: HTMLTextAreaElement) => element.selectionStart)).toBe(4)
})

/**
 * Holds the welcome screen part way through a change of layout: the box's glide stopped at
 * `box` ms and the greeting's own animation at `words` ms, and the box's animation named
 * `name`, so the next one can be told from it. Returns what is seen then: where the box's
 * form is, and where the greeting is and how visible.
 */
async function holdAt(page: Page, box: number, words: number, name: string) {
  await page.waitForFunction(() =>
    document.getElementById('message')!.closest('.max-w-column > *')!.getAnimations().length > 0,
  )
  return page.evaluate(
    ([boxAt, wordsAt, id]) => {
      const form = document.getElementById('message')!.closest('form')!
      const moving = form.closest('.max-w-column > *')!
      const greeting = document.querySelector('h1')!
      moving.getAnimations()[0].id = id
      for (const [element, at] of [
        [moving, boxAt],
        [greeting, wordsAt],
      ] as const) {
        for (const animation of element.getAnimations()) {
          animation.pause()
          animation.currentTime = at
        }
      }
      return {
        box: form.getBoundingClientRect().top,
        words: greeting.getBoundingClientRect().top,
        opacity: Number(getComputedStyle(greeting).opacity),
      }
    },
    [box, words, name] as const,
  )
}

/** What is seen at the very start of the box's next animation, once it has one. */
async function nextStart(page: Page, previous: string) {
  await page.waitForFunction((id) => {
    const [move] = document.getElementById('message')!.closest('.max-w-column > *')!.getAnimations()
    return move !== undefined && move.id !== id
  }, previous)
  return page.evaluate(() => {
    const form = document.getElementById('message')!.closest('form')!
    const greeting = document.querySelector('h1')!
    const moving = [...form.closest('.max-w-column > *')!.getAnimations(), ...greeting.getAnimations()]
    for (const animation of moving) {
      animation.pause()
      animation.currentTime = 0
    }
    const seen = {
      box: form.getBoundingClientRect().top,
      words: greeting.getBoundingClientRect().top,
      opacity: Number(getComputedStyle(greeting).opacity),
    }
    for (const animation of moving) animation.play()
    return seen
  })
}

/** Waits until nothing on the new-chat screen moves but Splash's own endless motion. */
const screenStill = (page: Page) =>
  page.waitForFunction(() =>
    [...document.querySelectorAll('.max-w-column, .max-w-column *')].every((element) =>
      element.getAnimations().every((animation) => animation instanceof CSSAnimation || animation.playState !== 'running'),
    ),
  )

test('on the new-chat screen a change of mind part way through turns the box and the greeting back from where they are, with no jump', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)

  // Closed while it opens: the box half way down, the greeting part gone.
  await openMail(page)
  const opening = await holdAt(page, 340, 60, 'opening')
  expect(opening.opacity).toBeGreaterThan(0.05)
  expect(opening.opacity).toBeLessThan(0.95)
  await grown(page)
  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  const closing = await nextStart(page, 'opening')
  expect(Math.abs(closing.box - opening.box)).toBeLessThan(1)
  expect(Math.abs(closing.words - opening.words)).toBeLessThan(1)
  expect(Math.abs(closing.opacity - opening.opacity)).toBeLessThan(0.02)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await screenStill(page)

  // Opened again while it closes: the box half way up, the greeting coming back.
  await openMail(page)
  await grown(page)
  await screenStill(page)
  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  const back = await holdAt(page, 260, 260, 'closing')
  expect(back.opacity).toBeGreaterThan(0.05)
  expect(back.opacity).toBeLessThan(0.95)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await openMail(page)
  const again = await nextStart(page, 'closing')
  expect(Math.abs(again.box - back.box)).toBeLessThan(1)
  expect(Math.abs(again.words - back.words)).toBeLessThan(1)
  expect(Math.abs(again.opacity - back.opacity)).toBeLessThan(0.02)
})


test('where motion is reduced, the new-chat screen changes layout with a plain cross-fade, and nothing travels', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/')
  const heading = page.getByRole('heading', { level: 1 })
  await expect(heading).toHaveText(/^Good /)
  await watchFrames(page)
  /** What each animation started from code on the screen's parts moves, from now on. */
  await page.evaluate(() => {
    const w = window as unknown as { moved: string[][] }
    w.moved = []
    const loop = () => {
      for (const element of document.querySelectorAll('.max-w-column, .max-w-column *, .island-wrap')) {
        for (const animation of element.getAnimations()) {
          if (animation instanceof CSSTransition || animation instanceof CSSAnimation) continue
          const keys = Object.keys((animation.effect as KeyframeEffect).getKeyframes()[0])
          w.moved.push(keys.filter((key) => !['offset', 'easing', 'composite', 'computedOffset'].includes(key)))
        }
      }
      requestAnimationFrame(loop)
    }
    requestAnimationFrame(loop)
  })
  const moved = () => page.evaluate(() => (window as unknown as { moved: string[][] }).moved)

  await openMail(page)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  const start = await frameOf(page, 'homeFrame')
  expect(start.moves).toEqual([{ what: ['opacity'], duration: 140, easing: 'linear' }])
  await expect.poll(() => seen(heading)).toBe(0)
  const opened = (await moved()).length
  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await expect.poll(() => seen(heading)).toBe(1)
  const all = await moved()
  expect(all.length).toBeGreaterThan(opened)
  for (const what of all) expect(what).toEqual(['opacity'])
})

test('at 640 wide, Apps → Mail in the chats sheet of the new-chat screen opens Mail over it', async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 800 })
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  await page.getByRole('button', { name: 'Chats', exact: true }).click()
  const sheet = page.getByRole('dialog', { name: 'Chats' })
  await sheet.getByRole('button', { name: 'Apps' }).click()
  await page.getByRole('menuitem', { name: 'Mail' }).click()
  await expect(sheet).toHaveCount(0)
  await grown(page)
  await expect(page).toHaveURL(/\/$/)
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()
  await page.waitForTimeout(800)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
})

test('Splash greets on the new-chat screen at twice its size, looks around, and goes home with the first message', async ({ page }) => {
  await page.goto('/')
  const heading = page.getByRole('heading', { level: 1 })
  await expect(heading).toHaveText(/^Good /)
  const greeter = page.locator('.splash[data-place="greeting"]')
  const rem = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize))
  const body = (await greeter.locator('.splash-hop').boundingBox())!
  const words = (await heading.boundingBox())!
  expect(body.width).toBeCloseTo(4.2 * rem, 0)
  // Beside the greeting: after its words, level with them, and the greeting keeps its left edge.
  expect(body.x).toBeGreaterThan(words.x + words.width)
  expect(body.y + body.height / 2).toBeGreaterThan(words.y)
  expect(body.y + body.height / 2).toBeLessThan(words.y + words.height)
  const form = (await page.getByLabel('Message Splash').locator('xpath=ancestor::form').boundingBox())!
  expect(words.x).toBeCloseTo(form.x, 0)

  // Its eyes follow what you do.
  await page.mouse.move(5, 5)
  await expect
    .poll(() => greeter.locator('.splash-eyes').evaluate((el: HTMLElement) => el.style.transform))
    .toMatch(/translate/)

  const field = page.getByLabel('Message Splash')
  await field.fill('Hello there')
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  const home = page.locator('.splash').first()
  await expect(home).not.toHaveAttribute('data-place', /./)
  // It travels home from the greeting, then sits there at its own size (2.1rem, give or
  // take the squash of its hop while the turn runs).
  const travels = () =>
    home.evaluate(
      (el) => el.getAnimations().filter((a) => !(a instanceof CSSTransition) && !(a instanceof CSSAnimation)).length,
    )
  expect(await travels()).toBe(1)
  await expect.poll(travels).toBe(0)
  expect((await home.locator('.splash-hop').boundingBox())!.width).toBeLessThan(3 * rem)
})

for (const viewport of [
  { width: 640, height: 800 },
  { width: 390, height: 844 },
]) {
  test(`at ${viewport.width} wide, a long list keeps the newest reply and the message box in view`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await page.goto('/')
    const field = page.getByLabel('Message Splash')
    await field.fill('Show me my latest email')
    await field.press('Enter')
    const reply = page.getByText('Here are your 5 latest emails.')
    await expect(reply).toBeVisible({ timeout: 15_000 })
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
    await grown(page)
    await tab(page, 'Unread').click()
    await expect(island(page).getByRole('button', { name: /Insurance Desk/ })).toBeAttached()
    await settled(page)
    const size = await sizeOf(page)
    expect(size.shown).toBeCloseTo(size.cap, 0)
    const bottom = size.top + size.shown
    expect((await reply.boundingBox())!.y).toBeGreaterThan(bottom)
    expect((await field.boundingBox())!.y).toBeGreaterThan(bottom)
  })
}

test('where motion is reduced, the island fades in its place and does not travel', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await openNewChat(page)
  await openMail(page)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  const transform = await page.locator('.island').evaluate((el) => getComputedStyle(el).transform)
  expect(transform).toBe('none')
  // It fades out in its place too, and Splash is home again.
  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await closed(page)
})

/** A colour written in hex, as the page computes it. */
const rgb = (hex: string) => `rgb(${hex.match(/[0-9a-f]{2}/gi)!.map((pair) => parseInt(pair, 16)).join(', ')})`

/** The contrast of two colours the page computed (`rgb(…)`), as WCAG 2 defines it. */
function contrast(one: string, other: string): number {
  const luminance = (colour: string) => {
    const [r, g, b] = colour
      .match(/[\d.]+/g)!
      .slice(0, 3)
      .map((value) => {
        const channel = Number(value) / 255
        return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
      })
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
  }
  const [light, dark] = [luminance(one), luminance(other)].sort((a, b) => b - a)
  return (light + 0.05) / (dark + 0.05)
}

for (const [scheme, set, ground] of [
  [
    'light',
    { surface: '#34322E', ink: '#F3F0EA', muted: '#B9B4AB', rule: '#4B4844', tint: '#423F3B' },
    { bone: '#F0EEEA', paper: '#FBFAF8', rule: '#DFDCD6', ink: '#1A1A1A' },
  ],
  [
    'dark',
    { surface: '#605D58', ink: '#F3F0EA', muted: '#D9D6D0', rule: '#75726C', tint: '#55524D' },
    { bone: '#1C1B19', paper: '#262522', rule: '#3B3936', ink: '#EDE8DF' },
  ],
] as const) {
  test(`in the ${scheme} theme Splash island is a soft grey with light text, at least 4.5:1, standing off the page; Splash and the page keep the page's colours`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme })
    await openNewChat(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)

    // Splash at rest above the message box: the page's material, its edge and its ink.
    const splash = await page.locator('.splash').evaluate((element) => ({
      fill: getComputedStyle(element.querySelector('.splash-fill')!).backgroundColor,
      edge: getComputedStyle(element.querySelector('.splash-edge')!).backgroundColor,
      eye: getComputedStyle(element.querySelector('.splash-eye')!).backgroundColor,
    }))
    expect(splash).toEqual({ fill: rgb(ground.paper), edge: rgb(ground.rule), eye: rgb(ground.ink) })

    await openMail(page)
    await grown(page)
    const seen = await page.locator('.island').evaluate((section) => {
      const style = (selector: string, pseudo?: string) => getComputedStyle(section.querySelector(selector)!, pseudo)
      const row = section.querySelector('button[id^="mail-row"]')!
      const spans = row.querySelectorAll(':scope > span')
      return {
        edge: getComputedStyle(section).backgroundColor,
        surface: style('.island-face').backgroundColor,
        text: getComputedStyle(spans[2]).color,
        muted: getComputedStyle(spans[4]).color,
        number: getComputedStyle(spans[0]).color,
        search: style('form[role="search"]').backgroundColor,
        placeholder: style('input[type="search"]', '::placeholder').color,
        pill: style('[data-island-title]').backgroundColor,
        onPill: style('[data-island-title]').color,
      }
    })
    expect(seen).toEqual({
      edge: rgb(set.rule),
      surface: rgb(set.surface),
      text: rgb(set.ink),
      muted: rgb(set.muted),
      number: rgb(set.muted),
      search: rgb(set.tint),
      placeholder: rgb(set.muted),
      pill: rgb(set.ink),
      onPill: rgb(set.surface),
    })
    expect(contrast(seen.text, seen.surface)).toBeGreaterThanOrEqual(4.5)
    expect(contrast(seen.muted, seen.surface)).toBeGreaterThanOrEqual(4.5)
    expect(contrast(seen.text, seen.search)).toBeGreaterThanOrEqual(4.5)
    expect(contrast(seen.placeholder, seen.search)).toBeGreaterThanOrEqual(4.5)
    expect(contrast(seen.onPill, seen.pill)).toBeGreaterThanOrEqual(4.5)
    expect(contrast(seen.surface, rgb(ground.bone))).toBeGreaterThanOrEqual(2.5)

    // The page around it keeps the page's own colours.
    expect(await page.locator('body').evaluate((body) => getComputedStyle(body).backgroundColor)).toBe(rgb(ground.bone))
    expect(
      await page.getByLabel('Message Splash').locator('xpath=ancestor::form').evaluate((form) => getComputedStyle(form).backgroundColor),
    ).toBe(rgb(ground.paper))
  })
}
