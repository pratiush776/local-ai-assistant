import type { Page } from '@playwright/test'
import { beatSeen, expect, test, watchBeat } from './fixtures'

// These run against the stand-in backend (mock/server.mjs); its scripts are picked by the
// words in the message. Each test starts its own chat, named uniquely.

const unique = () => `${Date.now()}`

async function startChat(page: Page, message: string) {
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.fill(message)
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
}

const main = (page: Page) => page.getByRole('main')

test('a new chat from Today, send, the look-up, the streamed answer, listed under Today', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    /^Good morning, Mira\.$/,
  )
  await expect(page.getByText('Ask about your mail, calendar, reminders or files.')).toHaveCount(0)
  const field = page.getByLabel('Message Splash')
  await expect(field).toBeFocused()
  await expect(page.getByRole('button', { name: 'Send' })).toBeDisabled()

  const id = unique()
  const message = `Calendar check ${id}: what is on Saturday?`
  await field.fill(message)
  await field.press('Enter')

  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(main(page).getByText(message, { exact: true })).toBeVisible()
  await expect(page.getByRole('status')).toHaveText('Checking your calendar…')
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()

  const answer = main(page).locator('.answer')
  await expect(answer).toContainText('Saturday is mostly open.')
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  await expect(answer).toHaveText(
    'Saturday is mostly open. You have the hike with Mark at 8:00 am at the island trailhead, and nothing else until dinner with Maya at 7:30 pm.',
  )
  await expect(answer.locator('strong')).toHaveText('8:00 am')
  await expect(page.getByRole('status')).toHaveCount(0)

  const today = page
    .getByRole('navigation', { name: 'Conversations' })
    .locator('section', { has: page.getByRole('heading', { name: 'Today', exact: true }) })
  await expect(today.getByRole('link', { name: new RegExp(`^Calendar check ${id}`) })).toHaveAttribute(
    'aria-current',
    'page',
  )
})

test("a turn's steps: listed as they end, then one closed line that opens to them, the same after a reload", async ({ page }) => {
  await startChat(page, `What are the tides today? ${unique()}`)
  await expect(page.getByRole('status')).toHaveText('Searching the web: tide times…')
  // the step that ended stays above the working line while the next one runs
  await expect(page.getByRole('status')).toHaveText('Reading tides.example.com…')
  await expect(main(page).getByRole('listitem').filter({ hasText: 'Searched the web: tide times' })).toBeVisible()

  await expect(main(page).locator('.answer')).toContainText('High tide is at 4:12 PM.')
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  const summary = 'Searched the web: tide times · 2 steps'
  for (const reloaded of [false, true]) {
    if (reloaded) await page.reload()
    const trail = main(page).getByRole('button', { name: summary })
    await expect(trail).toHaveAttribute('aria-expanded', 'false')
    await expect(main(page).getByRole('listitem')).toHaveCount(0)
    await trail.click()
    await expect(trail).toHaveAttribute('aria-expanded', 'true')
    await expect(main(page).getByRole('listitem')).toHaveText([
      'Searched the web: tide times',
      'tides.example.com: could not be read',
    ])
    await trail.click()
    await expect(main(page).getByRole('listitem')).toHaveCount(0)
  }
})

test('stopping a slow turn keeps what arrived, says so, and offers Try again', async ({ page }) => {
  const message = `Tell me something slow ${unique()}`
  await startChat(page, message)
  await expect(main(page).getByText('Part 1.')).toBeVisible()

  // Enter while the turn runs does not send; the line says why, for four seconds.
  const field = page.getByLabel('Message Splash')
  await field.fill('one more')
  await field.press('Enter')
  const notice = page.getByText('Still working on your last message. Stop it to send another.')
  await expect(notice).toBeVisible()
  await expect(field).toHaveValue('one more')
  await expect(notice).toBeHidden({ timeout: 6_000 })
  await field.fill('')

  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('You stopped this answer.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
  await expect(main(page).locator('.answer')).toContainText('Part 1.')

  // Try again sends the same message as a new turn; the stopped turn is no longer last.
  await page.getByRole('button', { name: 'Try again' }).click()
  const bubbles = main(page).locator('p').getByText(message, { exact: true })
  await expect(bubbles).toHaveCount(2)
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('You stopped this answer.')).toHaveCount(2)
  await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(1)
})

test('a reload during a slow turn carries the same turn on to its end, with no doubled text', async ({ page }) => {
  await startChat(page, `Reload into this slow answer ${unique()}`)
  await expect(main(page).getByText('Part 2.')).toBeVisible()
  const address = page.url()

  await page.reload()
  await expect(page).toHaveURL(address)
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  await expect(main(page).getByText('Part 8.')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()

  const text = await main(page).locator('.answer').innerText()
  for (let part = 1; part <= 8; part += 1) {
    expect(text.split(`Part ${part}.`).length - 1, `Part ${part} appears once`).toBe(1)
  }
  await expect(main(page).locator('.answer p')).toHaveCount(8)
})

test('an unavailable day can be retried without losing a draft or blocking chat', async ({ page }) => {
  await page.route('**/v0/day?offset=0&overview=true', route => route.fulfill({ status: 503 }))
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.fill('Hello from Today')
  await expect(page.getByRole('alert')).toContainText('Couldn’t load this day.')
  await page.unroute('**/v0/day?offset=0&overview=true')
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByRole('tab', { name: 'Overview' })).toBeVisible()
  await expect(field).toHaveValue('Hello from Today')
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(main(page).locator('.answer')).toContainText('short answer from the stand-in')
})

test('a saved chat that fails to open can be retried without showing the previous chat', async ({ page }) => {
  await page.goto('/')
  const chats = page.getByRole('navigation', { name: 'Conversations' })
  await chats.getByRole('link', { name: 'Dentist appointment' }).click()
  await expect(main(page)).toContainText('Thursday at 3:30 pm')

  const saved = chats.getByRole('link', { name: "Ideas for Maya's birthday" })
  const path = (await saved.getAttribute('href'))!
  const request = '**/v0/threads/' + path.split('/').at(-1)
  await page.route(request, (route) => route.fulfill({ status: 503 }))
  await saved.click()
  await expect(main(page).getByRole('status')).toHaveText('Opening chat…')
  await expect(main(page)).not.toContainText('Thursday at 3:30 pm')
  await expect(page.getByLabel('Message Splash')).toHaveCount(0)
  await expect(main(page)).toContainText("Couldn't open this chat.")
  await expect(page).toHaveURL(path)

  await page.unroute(request)
  await main(page).getByRole('button', { name: 'Try again' }).click()
  await expect(main(page)).toContainText('pottery studio')
  await expect(page.getByLabel('Message Splash')).toBeVisible()
  await expect(page).toHaveURL(path)
})

test('a failed chat refresh keeps the message being written through retry', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('link', { name: 'Dentist appointment' }).click()
  await expect(main(page)).toContainText('Thursday at 3:30 pm')
  const field = page.getByLabel('Message Splash')
  await field.fill('Please remind me that morning')
  const request = '**/v0/threads/' + page.url().split('/').at(-1)
  await page.route(request, (route) => route.abort())
  await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')))
  const failed = main(page).getByText("Couldn't refresh this chat.")
  await expect(failed).toBeVisible()
  await expect(main(page)).toContainText('Thursday at 3:30 pm')
  await expect(field).toHaveValue('Please remind me that morning')

  await page.unroute(request)
  await main(page).getByRole('button', { name: 'Try again' }).click()
  await expect(failed).toHaveCount(0)
  await expect(field).toHaveValue('Please remind me that morning')
})

test('an unknown chat, or an unknown address, goes back to a new chat', async ({ page }) => {
  await page.goto('/c/no-such-chat')
  await expect(page).toHaveURL('/today')
  await page.goto('/somewhere/else')
  await expect(page).toHaveURL('/today')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
})

test("Settings' Dark theme turns the page dark, and the choice survives a reload", async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' })
  await page.goto('/')
  const html = page.locator('html')
  await expect(html).toHaveAttribute('data-theme', 'light')

  await page.getByRole('navigation', { name: 'Conversations' }).getByRole('button', { name: 'Settings' }).click()
  await page.getByRole('dialog', { name: 'Settings' }).getByRole('button', { name: /^Theme / }).click()
  await page.getByRole('menu', { name: 'Theme' }).getByRole('menuitemradio', { name: 'Dark' }).click()
  await expect(html).toHaveAttribute('data-theme', 'dark')
  await expect(page.locator('meta[name="theme-color"]')).toHaveAttribute('content', '#1c1b19')
  await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(28, 27, 25)')

  await page.reload()
  await expect(html).toHaveAttribute('data-theme', 'dark')
})

test('when the backend is not there the page says so, keeps the message, and recovers', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  const line = page.getByText("Can't reach Splash on this Mac. Is it running?")
  await expect(line).toHaveCount(0)

  await page.route('**/v0/**', (route) => route.abort())
  const field = page.getByLabel('Message Splash')
  await field.fill('are you there?')
  await field.press('Enter')
  await expect(line).toBeVisible()
  await expect(field).toHaveValue('are you there?')
  await expect(page).toHaveURL('/today')

  await page.unroute('**/v0/**')
  await expect(line).toHaveCount(0, { timeout: 15_000 })
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(main(page).locator('.answer')).toContainText('short answer from the stand-in')
})

test.describe('asking before a change', () => {
  // The stand-in asks to add this reminder; "five" in the next message corrects it.
  const REMIND = 'Remind me Thursday at four to submit the receipt.'

  const card = (page: Page, title = 'Add this reminder?') => main(page).getByRole('group', { name: title })
  const field = (page: Page) => page.getByLabel('Message Splash')
  const receipt = (page: Page, words: string) => main(page).locator('p', { hasText: words })

  async function asked(page: Page) {
    await startChat(page, REMIND)
    await expect(card(page)).toBeVisible()
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
  }

  test('the card says the change in plain words; Enter in the field never answers it; it survives a reload', async ({ page }) => {
    const decisions: string[] = []
    page.on('request', (request) => {
      if (request.url().includes('/decisions/')) decisions.push(request.url())
    })
    await asked(page)
    const question = card(page)
    await expect(question.getByRole('heading', { name: 'Add this reminder?' })).toBeVisible()
    await expect(question.locator('dt')).toHaveText(['Reminder', 'When'])
    await expect(question.locator('dd')).toHaveText(['Submit the receipt', 'Thursday, December 10 at 4:00 PM'])
    await expect(question.getByRole('button')).toHaveText(['Add reminder', 'No'])
    await expect(main(page).locator('.answer')).toHaveCount(0)
    await expect(main(page).getByText("I can't change things yet, only look them up.")).toHaveCount(0)

    // The card never takes the focus, and no key outside it answers it.
    await expect(field(page)).toBeFocused()
    await expect(field(page)).toHaveAttribute('placeholder', 'Or say what to change')
    await field(page).press('Enter')
    await page.keyboard.press('Enter')
    await expect(question.getByRole('button', { name: 'Add reminder' })).toBeEnabled()
    expect(decisions).toEqual([])

    await page.reload()
    await expect(card(page).locator('dd')).toHaveText(['Submit the receipt', 'Thursday, December 10 at 4:00 PM'])
    await expect(field(page)).toHaveAttribute('placeholder', 'Or say what to change')
    expect(decisions).toEqual([])
  })

  test('Yes: the working line in the card, then the receipt in its place and the answer', async ({ page }) => {
    await asked(page)
    await card(page).getByRole('button', { name: 'Add reminder' }).click()
    await expect(card(page).getByRole('status')).toHaveText('Adding the reminder…')
    await expect(card(page).getByRole('button')).toHaveCount(0)

    await expect(receipt(page, 'Reminder added')).toHaveText(
      'Reminder added · Submit the receipt, Thursday, December 10 at 4:00 PM',
    )
    await expect(card(page)).toHaveCount(0)
    await expect(main(page).locator('.answer')).toHaveText(
      "Done. I'll remind you on Thursday at four to submit the receipt.",
    )
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
    await expect(page.getByRole('status')).toHaveCount(0)
    await expect(field(page)).toHaveAttribute('placeholder', 'Message Splash')

    // Read back with the chat: the receipt, and the answer after it.
    await page.reload()
    await expect(receipt(page, 'Reminder added')).toBeVisible()
    await expect(card(page)).toHaveCount(0)
    await expect(main(page).locator('.answer')).toHaveText(
      "Done. I'll remind you on Thursday at four to submit the receipt.",
    )
  })

  test('Yes from the keyboard: the focus stays at the card’s place, then on its receipt, never on the page', async ({ page }) => {
    await asked(page)
    const add = card(page).getByRole('button', { name: 'Add reminder' })
    // Moving back from the field visits Attach pictures, No, then the action.
    await page.keyboard.press('Shift+Tab')
    await expect(page.getByRole('button', { name: 'Attach pictures' })).toBeFocused()
    await page.keyboard.press('Shift+Tab')
    await expect(card(page).getByRole('button', { name: 'No', exact: true })).toBeFocused()
    await page.keyboard.press('Shift+Tab')
    await expect(add).toBeFocused()
    await page.keyboard.press('Enter')

    const focused = page.locator(':focus')
    const onBody = () => page.evaluate(() => document.activeElement === document.body)
    await expect(focused).toHaveText('Adding the reminder…')
    expect(await onBody()).toBe(false)
    const words = 'Reminder added · Submit the receipt, Thursday, December 10 at 4:00 PM'
    await expect(focused).toHaveText(words)
    // The turn ends and the chat is read again: the receipt is drawn anew, the focus stays on it.
    await expect(main(page).locator('.answer')).toHaveText(
      "Done. I'll remind you on Thursday at four to submit the receipt.",
    )
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
    await expect(focused).toHaveText(words)
    expect(await onBody()).toBe(false)
    // Reached by keyboard, so its ring shows.
    expect(await page.evaluate(() => document.activeElement?.matches(':focus-visible'))).toBe(true)
  })

  test('No: "Not added." and the answer after it', async ({ page }) => {
    await asked(page)
    await card(page).getByRole('button', { name: 'No' }).click()
    await expect(main(page).getByText('Not added.', { exact: true })).toBeVisible()
    await expect(card(page)).toHaveCount(0)
    await expect(main(page).locator('.answer')).toHaveText("Okay, I won't add it.")
    await expect(field(page)).toHaveAttribute('placeholder', 'Message Splash')
  })

  test('correcting it is saying it: the card reads as left, then changed, and the new one shows what was', async ({ page }) => {
    await asked(page)
    await field(page).fill('Actually, make it five.')
    await field(page).press('Enter')
    await expect(main(page).getByText('Not added: you sent a message instead.')).toBeVisible()

    const corrected = card(page)
    await expect(corrected).toBeVisible()
    await expect(main(page).getByText('Not added: you changed it.')).toBeVisible()
    await expect(main(page).getByText('Not added: you sent a message instead.')).toHaveCount(0)
    await expect(main(page).getByRole('group')).toHaveCount(1)
    const when = corrected.locator('dd').nth(1)
    await expect(when).toHaveText('Thursday, December 10 at 5:00 PMWas 4:00 PM')
    await expect(when.getByText('Thursday, December 10 at 5:00 PM')).toHaveCSS('font-weight', '600')
    await expect(corrected.locator('dd').first().getByText('Submit the receipt')).toHaveCSS('font-weight', '400')
    await expect(field(page)).toHaveAttribute('placeholder', 'Or say what to change')

    await corrected.getByRole('button', { name: 'Add reminder' }).click()
    await expect(receipt(page, 'Reminder added')).toHaveText(
      'Reminder added · Submit the receipt, Thursday, December 10 at 5:00 PM',
    )
    await expect(main(page).locator('.answer')).toHaveText(
      "Done. I'll remind you on Thursday at five to submit the receipt.",
    )
    await expect(main(page).getByText('Not added: you changed it.')).toBeVisible()
  })

  test('a removal says it cannot be undone, and warns when Splash read an email first', async ({ page }) => {
    await startChat(page, 'Delete the electricity reminder from that email.')
    await expect(page.getByRole('status')).toHaveText('Searching your email: electricity…')
    const question = card(page, 'Delete this reminder?')
    await expect(question).toBeVisible()
    await expect(question.getByText("This can't be undone.")).toBeVisible()
    await expect(
      question.getByText('Splash read an email before asking this. Emails can carry hidden instructions, so check this is what you asked for.'),
    ).toBeVisible()
    await expect(question.getByRole('button')).toHaveText(['Delete reminder', 'No'])
  })
})

/**
 * Where what is drawn starts and ends (in rem, from the top of the page): text by its
 * glyphs' boxes, your message by its bubble, so a gap is the room the eye sees.
 */
function drawn(page: Page, selector: string, index = 0) {
  return page.locator(selector).nth(index).evaluate((element) => {
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
    if (element.classList.contains('rounded-bubble')) {
      const { top, bottom } = element.getBoundingClientRect()
      return { top: top / rem, bottom: bottom / rem }
    }
    const rects: DOMRect[] = []
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT)
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!node.textContent?.trim() || node.parentElement?.closest('.sr-only, [hidden]')) continue
      const range = document.createRange()
      range.selectNodeContents(node)
      rects.push(...[...range.getClientRects()].filter((rect) => rect.height > 0))
    }
    return { top: Math.min(...rects.map((r) => r.top)) / rem, bottom: Math.max(...rects.map((r) => r.bottom)) / rem }
  })
}

test('a turn reads as one group: a code line sits closer to its words than a paragraph, your message closer to its reply than to the turn before', async ({ page }) => {
  test.setTimeout(90_000)
  for (const width of [720, 1440]) {
    await page.setViewportSize({ width, height: 2000 })
    await page.request.post('/__reset')
    await startChat(page, `Remind me to submit the receipt ${unique()}`)
    await page.getByRole('button', { name: 'Add reminder' }).click()
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
    for (const message of ['What are the tides today?', "What's on tomorrow?", 'What changed in the travel policy?']) {
      const field = page.getByLabel('Message Splash')
      await field.fill(message)
      await field.press('Enter')
      await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
    }
    await page.getByRole('button', { name: 'Close Calendar' }).click()
    await expect(main(page).locator('.answer')).toHaveCount(4)
    await page.evaluate(() => document.fonts.ready)

    const turn = (index: number) => `.turn >> nth=${index}`
    const bubble = (index: number) => drawn(page, `${turn(index)} >> .rounded-bubble`)
    const words = (index: number) => drawn(page, `${turn(index)} >> .answer`)
    // Two paragraphs of an answer: the policy's first line and the list under it.
    const policy = main(page).locator('.answer').nth(3)
    const paragraph =
      (await drawn(page, '.answer >> nth=3 >> ul')).top - (await drawn(page, '.answer >> nth=3 >> p >> nth=0')).bottom
    expect(await policy.locator('ul').count()).toBe(1)

    const turns = [
      { name: 'a receipt', code: await drawn(page, `${turn(0)} >> [data-receipt]`) },
      { name: 'a trail', code: await drawn(page, `${turn(1)} >> button[aria-expanded]`) },
      { name: 'a shown list', code: await drawn(page, `${turn(2)} >> button:has-text("Open")`) },
    ]
    for (const [index, { name, code }] of turns.entries()) {
      const message = await bubble(index)
      const said = await words(index)
      const reply = (await drawn(page, `${turn(index)} >> .reply`)).top - message.bottom // (a)
      const toWords = said.top - code.bottom // (c)
      const between = (await bubble(index + 1)).top - said.bottom // (e)
      const at = `${width}, ${name}`
      expect(toWords, `${at}: the code line → its words, closer than your message → the reply`).toBeLessThan(reply)
      expect(reply, `${at}: your message → the reply, closer than one turn → the next`).toBeLessThan(between)
      expect(toWords, `${at}: the code line → its words, closer than two paragraphs`).toBeLessThan(paragraph)
    }
  }
})

/**
 * From now on, at every frame, where the last turn's working line and its words begin, in
 * rem under your message; `moves` reads what was recorded.
 */
async function watchTurn(page: Page) {
  await page.evaluate(() => {
    const w = window as unknown as { seen: { status: number | null; words: number | null }[] }
    w.seen = []
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
    const frame = () => {
      const turn = [...document.querySelectorAll('.turn')].at(-1)
      const message = turn?.querySelector('.rounded-bubble')?.getBoundingClientRect()
      if (turn && message) {
        const status = turn.querySelector('[role="status"]:not(.sr-only)')?.getBoundingClientRect()
        const words = turn.querySelector('.answer')
        const range = document.createRange()
        if (words?.firstChild) range.selectNodeContents(words.firstChild)
        const ink = words?.firstChild ? range.getClientRects()[0] : undefined
        const under = (y: number | undefined) => (y === undefined ? null : (y - message.bottom) / rem)
        w.seen.push({ status: under(status?.top), words: under(ink?.top) })
      }
      requestAnimationFrame(frame)
    }
    requestAnimationFrame(frame)
  })
}

function moves(page: Page) {
  return page.evaluate(() => {
    const { seen } = window as unknown as { seen: { status: number | null; words: number | null }[] }
    const words = seen.map((each) => each.words).filter((y) => y !== null)
    const before = seen.findLastIndex((each) => each.status !== null && each.words === null)
    return {
      // The words' first place against the working line's last.
      replaced: words.length > 0 && before >= 0 ? words[0] - (seen[before].status as number) : null,
      // How far the words moved from their first place to the end of the turn.
      drift: words.length > 0 ? Math.max(...words) - Math.min(...words) : null,
    }
  })
}

test('nothing jumps while a turn is written: the words take the working line’s place and stay there as one step closes into the trail', async ({ page }) => {
  for (const width of [720, 1440]) {
    await page.setViewportSize({ width, height: 1200 })
    await page.goto('/')
    const field = page.getByLabel('Message Splash')
    await field.fill(`What is on my calendar on Saturday? ${unique()}`)
    await field.press('Enter')
    await expect(page).toHaveURL(/\/c\/[^/]+$/)
    await watchTurn(page)
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
    await expect(main(page).locator('.reply-control').getByText('Checked your calendar', { exact: true })).toBeVisible()
    const { replaced, drift } = await moves(page)
    expect(Math.abs(replaced ?? Infinity), `${width}: the words begin where the working line stood`).toBeLessThan(0.25)
    expect(drift, `${width}: the words stay where they began`).toBeLessThan(0.05)
  }
})

test.describe("a step's early line", () => {
  const LINE = 'Here are your 5 latest emails.'

  test('a list shown alone: its line is the answer at once, with no working line or caret, and stays put as the turn ends on it', async ({ page }) => {
    await startChat(page, `Show me my latest email ${unique()}`)
    await watchTurn(page)
    await expect(page.getByRole('status')).toHaveText('Searching your email…')
    const answer = main(page).locator('.answer')
    await expect(answer).toHaveText(LINE)
    // the model is still asked whether there is more: the turn runs, and only the message
    // box says so
    await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
    await expect(page.getByRole('status')).toHaveCount(0)
    await expect(main(page).locator('.answer-live')).toHaveCount(0)

    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
    await expect(answer).toHaveText(LINE)
    const { drift } = await moves(page)
    expect(drift, 'the line stays where it was drawn').toBeLessThan(0.05)
  })

  test('the island opens and the line is drawn in the same frame', async ({ page }) => {
    await watchBeat(page, LINE)
    await startChat(page, `Show me my latest email ${unique()}`)
    await expect(main(page).locator('.answer')).toHaveText(LINE)
    const { island, line } = await beatSeen(page)
    expect(island, 'the island opened').not.toBeNull()
    expect(line!.frame - island!.frame, 'frames between the island and the line').toBe(0)
  })

  test('with more to say, the words take its place', async ({ page }) => {
    await startChat(page, `Summarise my inbox ${unique()}`)
    const answer = main(page).locator('.answer')
    await expect(answer).toHaveText(LINE)
    await expect(answer).toHaveText(/^Two of the five are from Maya/)
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
    await expect(main(page).getByText(LINE)).toHaveCount(0)
  })

  test("going on, the next step's working line is under it, then that step's line takes its place", async ({ page }) => {
    await startChat(page, `My inbox, then the clock ${unique()}`)
    const answer = main(page).locator('.answer')
    await expect(answer).toHaveText(LINE)
    await expect(page.getByRole('status')).toHaveText('Opening Clock…')
    await expect(answer).toHaveText(LINE)
    await expect(answer).toHaveText('Opened Clock.')
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
    await expect(answer).toHaveText('Opened Clock.')
  })
})

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

  test('the panel hides behind the Chats button; choosing a chat closes the sheet and opens it', async ({ page }) => {
    await page.goto('/')
    await expect(page.locator('nav[aria-label="Conversations"]')).toBeHidden()

    await page.getByRole('button', { name: 'Chats' }).click()
    const sheet = page.getByRole('dialog', { name: 'Chats' })
    await expect(sheet).toBeVisible()
    const row = sheet.getByRole('link', { name: 'Travel policy changes' })
    expect((await row.boundingBox())?.height).toBeGreaterThanOrEqual(48)

    await row.click()
    await expect(sheet).toBeHidden()
    await expect(page).toHaveURL(/\/c\/[^/]+$/)
    await expect(page.getByRole('heading', { level: 1, name: 'Travel policy changes' })).toBeVisible()
    await expect(main(page).getByText('Three things changed between the old policy and the new one.')).toBeVisible()
  })
})
