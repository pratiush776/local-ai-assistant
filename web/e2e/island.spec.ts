import type { Page } from '@playwright/test'
import { expect, openChatWithEmail, test } from './fixtures'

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
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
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

test('Splash opens Apps in the island, Escape returns focus and an outside press dismisses it', async ({ page }) => {
  await openNewChat(page)
  const sent = writesSent(page)
  const splash = page.getByRole('button', { name: 'Open apps' })
  const drawer = page.locator('.island-wrap').getByRole('menu', { name: 'Apps' })
  await splash.click()
  await expect(drawer.getByRole('menuitem')).toHaveCount(5)
  await grown(page)
  await page.keyboard.press('Escape')
  await closed(page)
  await expect(splash).toBeFocused()
  await splash.press('Enter')
  await expect(drawer).toBeVisible()
  await grown(page)
  await page.mouse.click(700, 560)
  await closed(page)
  expect(sent).toEqual([])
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
  await openChatWithEmail(page)
  await openMail(page)
  await grown(page)
  // With an email in view the stand-in asks before adding this reminder.
  await page.getByLabel('Message Splash').fill('Remind me Thursday at four to submit the receipt.')
  await page.getByLabel('Message Splash').press('Enter')
  const card = page.locator('main').getByRole('group', { name: 'Add this reminder?' })
  await expect(card).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()

  await card.getByRole('button', { name: 'Add reminder' }).click()
  await expect(page.locator('main').locator('.answer').last()).toHaveText(
    "Done. I'll remind you on Thursday at four to submit the receipt.",
  )
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
  await page.waitForTimeout(400)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()

  // The answer, pressed: still open.
  await page.locator('main .answer').last().click()
  await page.waitForTimeout(400)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  // The page beside the turn: closed.
  const turn = (await page.locator('main .turn').last().boundingBox())!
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
  await page.getByRole('button', { name: 'Open apps' }).click()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await page.mouse.click(700, 400)
  await closed(page)
})

test('Mail the assistant opens grows out of Splash, and closes', async ({ page }) => {
  // The first message starts the chat on Today.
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

test('coming back to a chat draws its island as it was left, at once and with no motion; Today keeps its own', async ({ page }) => {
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

  // Today has an island of its own, initially closed.
  await panel(page).getByRole('link', { name: 'Today', exact: true }).focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/today$/)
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

/** ResizeObserver writes the new height after layout. Before it runs the old
 * clip can look settled even though the list has already been replaced. */
async function settled(page: Page) {
  await page.waitForFunction(() => {
    const island = document.querySelector<HTMLElement>('.island')
    const content = island?.querySelector<HTMLElement>('.island-content')
    if (!island || !content || content.offsetHeight !== parseFloat(island.style.getPropertyValue('--island-h'))) return false
    return island.getAnimations({ subtree: true })
      .every(animation => !(animation instanceof CSSTransition) || animation.playState !== 'running')
  })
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
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
  await page.waitForFunction(() =>
    document.querySelector('.island')?.getAnimations().some((a) => a instanceof CSSTransition),
  )
  const opening = await timings()
  expect(opening['island transform']).toEqual({ duration: 680, delay: 0, easing: DRAWER })
  expect(opening['island clip-path']).toEqual({ duration: 680, delay: 0, easing: EXPO })
  expect(opening['island-content opacity']).toMatchObject({ duration: 227, delay: 453 })
  await grown(page)

  await page.getByRole('button', { name: 'Close apps' }).click()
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

async function openToday(page: Page) {
  await page.goto('/')
  await expect(page).toHaveURL(/\/today$/)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  await page.evaluate(() => document.fonts.ready)
}

/** The centre stays fixed even when Splash scales down for typing or hops at work. */
function layout(page: Page) {
  return page.evaluate(() => {
    const screen = document.querySelector('.chats-side')!.getBoundingClientRect()
    const body = document.querySelector('.splash')!.getBoundingClientRect()
    const form = document.getElementById('message')!.closest('form')!.getBoundingClientRect()
    return {
      centre: screen.left + screen.width / 2,
      splashX: body.left + body.width / 2,
      splashY: body.top + body.height / 2,
      composerX: form.left + form.width / 2,
      composerBottom: innerHeight - form.bottom,
    }
  })
}

test('The Apps drawer grows from Splash and hands off to Mail without moving the composer', async ({ page }) => {
  await openToday(page)
  const start = await layout(page)
  const sent = writesSent(page)
  const origin = await page.evaluateHandle(() => {
    const point = { x: NaN, y: NaN }
    const observer = new MutationObserver(() => {
      const island = document.querySelector('.island-wrap[data-phase="home"] .island')
      if (!island) return
      const rect = island.getBoundingClientRect()
      point.x = rect.left + rect.width / 2
      point.y = rect.top + parseFloat(getComputedStyle(island).transformOrigin.split(' ')[1])
      observer.disconnect()
    })
    observer.observe(document.body, { subtree: true, childList: true })
    return point
  })
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
  await grown(page)
  const header = page.locator('[data-day-scroll] header').first()
  await expect(header).not.toHaveAttribute('inert', '')
  await expect(header).toHaveCSS('opacity', '1')
  const drawer = (await page.locator('.island-content').boundingBox())!
  const welcome = (await header.getByRole('heading', { level: 1 }).boundingBox())!
  const tabs = (await header.getByRole('tablist').boundingBox())!
  expect(welcome.x + welcome.width).toBeLessThan(drawer.x)
  expect(tabs.x).toBeGreaterThan(drawer.x + drawer.width)
  const from = await origin.jsonValue()
  expect(from.x).toBeCloseTo(start.splashX, 0)
  expect(from.y).toBeCloseTo(start.splashY, 0)
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')
  expect(await layout(page)).toEqual(start)
  const shell = await page.locator('.island-wrap').elementHandle()
  await page.getByRole('menuitem', { name: 'Mail' }).click()
  await expect(island(page)).toBeVisible()
  await grown(page)
  expect(await shell!.evaluate((el) => el.isConnected)).toBe(true)
  expect(await layout(page)).toEqual(start)
  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await closed(page)
  await expect(header).not.toHaveAttribute('inert', '')
  await expect(header).toHaveCSS('opacity', '1')
  expect(await layout(page)).toEqual(start)
  await expect(page.getByLabel('Message Splash')).toBeFocused()
  await expect(page).toHaveURL(/\/today$/)
  expect(sent).toEqual([])
})

test('Today keeps the same draft and caret through Mail, including after an interrupted opening', async ({ page }) => {
  await openToday(page)
  const field = page.getByLabel('Message Splash')
  await field.fill('Remember the milk')
  await field.evaluate((el: HTMLTextAreaElement) => el.setSelectionRange(4, 4))
  const original = await field.elementHandle()
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await page.mouse.click(1240, 600)
  await closed(page)
  await openMail(page)
  await grown(page)
  await island(page).getByLabel('Search mail').press('Escape')
  await closed(page)
  await expect(field).toBeFocused()
  await expect(field).toHaveValue('Remember the milk')
  expect(await original!.evaluate((el) => el === document.activeElement)).toBe(true)
  expect(await field.evaluate((el: HTMLTextAreaElement) => el.selectionStart)).toBe(4)
})

test('with reduced motion Apps fades over Today while Splash and the composer stay put', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await openToday(page)
  const before = await layout(page)
  const transitions = await page.evaluateHandle(() => {
    const seen: string[] = []
    document.addEventListener('transitionend', (event) => {
      if (event.target instanceof Element && event.target.matches('.island')) seen.push(event.propertyName)
    })
    return seen
  })
  await page.getByRole('button', { name: 'Open apps' }).click()
  await grown(page)
  expect(await layout(page)).toEqual(before)
  await page.getByRole('button', { name: 'Close apps' }).click()
  await closed(page)
  expect(await transitions.jsonValue()).toEqual(['opacity', 'opacity'])
  expect(await layout(page)).toEqual(before)
})

test('at 640 wide the chats sheet opens Mail over Today', async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 800 })
  await openToday(page)
  await page.getByRole('button', { name: 'Chats', exact: true }).click()
  const sheet = page.getByRole('dialog', { name: 'Chats' })
  await sheet.getByRole('button', { name: 'Apps', exact: true }).click()
  await expect(sheet).toHaveCount(0)
  await page.locator('.island-wrap').getByRole('menuitem', { name: 'Mail' }).click()
  await expect(island(page)).toBeVisible()
  await grown(page)
  await expect(page).toHaveURL(/\/today$/)
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()
  await expect(page.getByLabel('Message Splash')).toBeInViewport()
})

for (const width of [1280, 390]) {
  test('Splash stays at the top and follows typing and work through the first message at width ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 820 })
    await openToday(page)
    const splash = page.locator('.splash')
    await expect(splash).toHaveAttribute('data-state', 'rest')
    const before = await layout(page)
    expect(before.splashX).toBeCloseTo(before.centre, 0)
    expect(before.splashY).toBeLessThan(60)
    expect(before.composerX).toBeCloseTo(before.centre, 0)
    expect(before.composerBottom).toBeGreaterThanOrEqual(0)
    expect(before.composerBottom).toBeLessThan(40)
    await page.mouse.move(5, 5)
    await expect.poll(() => splash.locator('.splash-eyes').evaluate((el: HTMLElement) => el.style.transform))
      .toMatch(/translate/)

    const field = page.getByLabel('Message Splash')
    await field.fill('Hello there')
    await expect(splash).toHaveAttribute('data-state', 'typing')
    await field.press('Enter')
    await expect(page).toHaveURL(/\/c\/[^/]+$/)
    await expect(splash).toHaveAttribute('data-state', 'working')
    await expect(splash).toHaveAttribute('data-state', 'rest')
    await expect(field).toHaveValue('')
    const after = await layout(page)
    expect(after.splashX).toBeCloseTo(before.splashX, 0)
    expect(after.splashY).toBeCloseTo(before.splashY, 0)
    expect(after.composerBottom).toBeCloseTo(before.composerBottom, 0)
  })
}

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

    // Splash at rest at the top of the screen: the page's material, its edge and its ink.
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
