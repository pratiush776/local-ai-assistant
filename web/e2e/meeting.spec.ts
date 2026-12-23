import type { Page, Request } from '@playwright/test'
import { expect, test, VOICE_ON, voiceOn } from './fixtures'

// The first meeting on a personal Mac against the stand-in backend, from the hello to the
// choice: by voice (a listener whose words the test speaks), by typing and by keyboard.

test.use({
  viewport: { width: 1440, height: 900 },
  permissions: ['microphone'],
  launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
})
test.afterEach(async ({ page }) => { await page.unrouteAll({ behavior: 'ignoreErrors' }) })

const HELLO = "Hi, I'm Splash. What should I call you?"
const ANSWERS = ['Mira', 'A half marathon in spring', 'Mornings are for running', 'Short and direct']
const STREAMING = { ...VOICE_ON, streaming: true }

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const chats = (page: Page) => page.getByRole('navigation', { name: 'Conversations' })
const paper = (page: Page) => page.getByRole('complementary', { name: 'About you' })
const field = (page: Page) => page.getByLabel('Message Splash')
const today = (page: Page) => page.getByRole('heading', { name: /^Good (morning|afternoon|evening)/ })
const inChat = (page: Page) => expect(page).toHaveURL(/\/c\/[^/]+$/)
const lines = (page: Page) => paper(page).locator('[data-line]:not([data-line="gone"]) p')

/** Opens the personal app; `sent` holds what the page asked of the meeting, in order. */
async function open(page: Page, path = '/today') {
  await page.addInitScript(() => Object.assign(window, { splashDesktop: true }))
  const sent: { what: string; body: Record<string, unknown> | null }[] = []
  const messages: string[] = []
  page.on('request', (request: Request) => {
    const { pathname } = new URL(request.url())
    if (pathname.startsWith('/v0/meeting')) {
      sent.push({ what: `${request.method()} ${pathname.slice('/v0/meeting'.length)}`.trim(), body: request.postDataJSON() })
    }
    if (request.method() === 'POST' && /\/messages$/.test(pathname)) messages.push(request.postDataJSON().text)
  })
  await page.goto(path)
  const asked = (line: string) => sent.filter(({ what, body }) => what === 'POST /speech' && body?.line === line).length
  return { sent, messages, asked, did: (what: string) => sent.filter((one) => one.what === what) }
}

/** A microphone that hears what the test says. */
async function listener(page: Page) {
  const quiet = { hearing: false, partial: '', certain: '', reopened: false }
  let now = quiet
  let final: object | null = null
  await page.route('**/v0/voice/listen/**', (route) => {
    if (route.request().method() === 'DELETE') return route.fulfill({ status: 204 })
    const given = final
    final = null
    return route.fulfill({ json: { candidate: false, pending: false, ...now, final: given } })
  })
  const dock = page.getByTestId('voice-session')
  const begin = async (words: string) => {
    now = { hearing: true, partial: words, certain: '', reopened: false }
    await expect(dock).toHaveAttribute('data-voice-state', 'hearing')
  }
  const end = async (words: string) => {
    now = quiet
    final = { text: words, reopened: false, clear: true, ms: 20, error: null, endpoint_ms: 448 }
    // An answer that ends the meeting takes the face away with it.
    await expect(page.locator('[data-voice-state="hearing"]')).toHaveCount(0)
  }
  return {
    dock, begin, end,
    listens: () => expect(dock).toHaveAttribute('data-voice-state', 'listening', { timeout: 15_000 }),
    say: async (words: string) => { await begin(words); await end(words) },
  }
}

/** Types `words` and waits for the whole answer. */
async function type(page: Page, words: string) {
  const answers = await button(page, 'Copy answer').count()
  await field(page).fill(words)
  await field(page).press('Enter')
  await expect(button(page, 'Copy answer')).toHaveCount(answers + 1, { timeout: 15_000 })
}

/** Begins by typing and tells `count` things, each noted before the next. */
async function talked(page: Page, count = ANSWERS.length) {
  const seen = await open(page)
  await button(page, 'Type').click()
  await inChat(page)
  for (const [at, words] of ANSWERS.slice(0, count).entries()) {
    await type(page, words)
    await noted(page, at + 1)
  }
  return seen
}

/** Begins by voice and tells everything the paper asks for. */
async function spoken(page: Page, mic: Awaited<ReturnType<typeof listener>>) {
  const seen = await open(page)
  await button(page, 'Talk').click()
  for (const [at, words] of ANSWERS.entries()) {
    await mic.listens()
    await mic.say(words)
    await noted(page, at + 1)
  }
  return seen
}

/** "Get to know me" in Knowledge, About me. */
async function getToKnow(page: Page) {
  await button(page, 'Open apps').click()
  await page.getByRole('menuitem', { name: 'Knowledge' }).click()
  await button(page, 'About me').click()
  return page.getByRole('region', { name: 'Get to know me' })
}

/** The paper holds `count` lines, and no more are being written. */
async function noted(page: Page, count: number) {
  await expect.poll(async () => {
    const meeting = await (await page.request.get('/v0/meeting')).json()
    return !meeting.writing && meeting.lines.length
  }, { timeout: 15_000 }).toBe(count)
}

test('by voice: hello, talk, a paper that fills, and a spoken yes', async ({ page }) => {
  await voiceOn(page, STREAMING)
  const mic = await listener(page)
  await page.addInitScript(() => {
    const { mediaDevices } = navigator
    const ask = mediaDevices.getUserMedia.bind(mediaDevices)
    Object.assign(window, { opened: 0 })
    mediaDevices.getUserMedia = (what) => {
      Object.assign(window, { opened: (window as unknown as { opened: number }).opened + 1 })
      return ask(what)
    }
  })
  const { sent, asked, did } = await open(page)
  await expect(page.getByRole('heading', { name: 'Hi, I’m Splash.' })).toBeVisible()
  await expect(page.locator('.hello-face .splash-fill').first()).toBeVisible()
  await expect(page.getByText('What should I call you?')).toBeVisible()
  await expect(chats(page)).toHaveCount(0)
  await expect(field(page)).toHaveCount(0)
  expect(sent).toEqual([])

  await button(page, 'Talk').click()
  await inChat(page)
  await expect(page.getByRole('main').getByText(HELLO)).toBeVisible()
  await expect(mic.dock).toBeVisible()
  await expect.poll(() => asked('hello')).toBe(1)
  await mic.listens()
  expect(await page.evaluate(() => (window as unknown as { opened: number }).opened), 'one microphone, from the press on').toBe(1)
  await expect(chats(page)).toHaveCount(0)
  await expect(paper(page)).toHaveCount(0)

  for (const [at, words] of ANSWERS.entries()) {
    await mic.say(words)
    await expect(lines(page)).toHaveText(ANSWERS.slice(0, at + 1), { timeout: 15_000 })
    await mic.listens()
  }
  await expect(paper(page).getByRole('heading')).toHaveText(['About you', 'On your mind', 'Your days', 'How to talk to you'])
  await expect(paper(page).getByText('Nothing is kept yet')).toBeVisible()
  await expect(button(page, 'Keep these')).toHaveCount(0)
  expect(asked('question')).toBe(0)

  await mic.say('That is all from me')
  await expect(button(page, 'Keep these')).toBeVisible({ timeout: 15_000 })
  await expect(button(page, 'Keep nothing')).toBeVisible()
  await expect.poll(() => asked('question')).toBe(1)
  await mic.listens()
  await page.waitForTimeout(600) // words begun sooner than half a second after the card are not said to it
  const { lines: standing } = await (await page.request.get('/v0/meeting')).json()
  await mic.say('Yes, keep them.')
  await expect(page).toHaveURL(/\/today$/)
  await expect(today(page)).toBeVisible()
  await expect(chats(page)).toBeVisible()
  await expect(paper(page)).toHaveCount(0)
  await expect(mic.dock).toHaveCount(0)
  expect(did('POST /keep').map(({ body }) => body)).toEqual([{ lines: standing.map(({ id }: { id: number }) => id) }])
  expect(asked('question')).toBe(1)
})

test('the question waits: for Splash’s own, for the person, and is asked again only about other lines', async ({ page }) => {
  await voiceOn(page, STREAMING)
  const mic = await listener(page)
  const { asked, did, messages } = await spoken(page, mic)
  // The closing answer asks something itself: a yes is said to that.
  await mic.listens()
  await mic.say('Offer me something')
  await expect(button(page, 'Keep these')).toBeVisible({ timeout: 15_000 })
  await mic.listens()
  await page.waitForTimeout(1500)
  expect(asked('question')).toBe(0)
  await mic.say('Yes.')
  await expect.poll(() => messages.at(-1)).toBe('Yes.')
  await expect.poll(() => asked('question'), { timeout: 15_000 }).toBe(1)
  // Something else is a message; the choice stays open, and the same lines are not asked about twice.
  await mic.listens()
  await mic.say('Tell me nothing more')
  await expect.poll(() => messages.at(-1)).toBe('Tell me nothing more')
  await expect(button(page, 'Keep these')).toBeVisible()
  await mic.listens()
  await page.waitForTimeout(2000)
  expect(asked('question')).toBe(1)
  // Other lines are another question. Begun before it was asked, the person is not spoken over.
  await mic.say('The last one is not true any more')
  await expect(lines(page)).toHaveCount(3, { timeout: 15_000 })
  await expect.poll(() => asked('question')).toBe(2)
  await mic.listens()
  await page.waitForTimeout(600)
  await mic.say('No.')
  await expect(page).toHaveURL(/\/today$/)
  expect(did('POST /keep').map(({ body }) => body)).toEqual([{ lines: [] }])
})

test('once asked, the question can be answered after something else was said', async ({ page }) => {
  await voiceOn(page, STREAMING)
  const mic = await listener(page)
  const { asked, did, messages } = await spoken(page, mic)
  await mic.listens()
  await mic.say('That is all from me')
  await expect.poll(() => asked('question'), { timeout: 15_000 }).toBe(1)
  await mic.listens()
  await page.waitForTimeout(600)
  // The notes of what is said next are still being written when the yes comes.
  await page.route('**/v0/meeting', async (route) =>
    route.fulfill({ json: { ...await (await route.fetch()).json(), writing: true } }))
  const answers = await button(page, 'Copy answer').count()
  await mic.say('Tell me nothing more')
  await expect(button(page, 'Copy answer')).toHaveCount(answers + 1, { timeout: 15_000 })
  await mic.say('Yes, keep them.')
  await expect(page).toHaveURL(/\/today$/)
  expect(did('POST /keep')).toHaveLength(1)
  expect(messages.at(-1)).toBe('Tell me nothing more')
  expect(asked('question')).toBe(1)
})

test('the person who speaks first is not spoken over', async ({ page }) => {
  await voiceOn(page, STREAMING)
  const mic = await listener(page)
  const { asked, messages } = await spoken(page, mic)
  await mic.listens()
  await mic.say('That is all from me')
  await expect(button(page, 'Keep these')).toBeVisible({ timeout: 15_000 })
  await mic.begin('One more')
  await page.waitForTimeout(2500)
  expect(asked('question')).toBe(0)
  await mic.end('One more thing about me')
  await expect.poll(() => messages.at(-1)).toBe('One more thing about me')
  await expect.poll(() => asked('question'), { timeout: 15_000 }).toBe(1)
})

test('an okay after something else was said is an answer to that: the question is asked again', async ({ page }) => {
  await voiceOn(page, STREAMING)
  const mic = await listener(page)
  const { asked, did, messages } = await spoken(page, mic)
  await mic.listens()
  await mic.say('That is all from me')
  await expect.poll(() => asked('question'), { timeout: 15_000 }).toBe(1)
  await mic.listens()
  const answers = await button(page, 'Copy answer').count()
  await mic.say('Tell me nothing more')
  await expect(button(page, 'Copy answer')).toHaveCount(answers + 1, { timeout: 15_000 })
  await expect(button(page, 'Keep these')).toBeVisible()
  await mic.listens()
  await page.waitForTimeout(600)
  await mic.say('Okay.')
  await expect.poll(() => asked('question')).toBe(2)
  expect(did('POST /keep')).toEqual([])
  await mic.listens()
  await page.waitForTimeout(600) // a word begun sooner is not said to the question
  await mic.say('Okay.')
  await expect(page).toHaveURL(/\/today$/)
  expect(did('POST /keep')).toHaveLength(1)
  expect(messages.at(-1)).toBe('Tell me nothing more')
})

test('notes that do not come hold the question for eight seconds at most', async ({ page }) => {
  await voiceOn(page, STREAMING)
  const mic = await listener(page)
  const { asked } = await spoken(page, mic)
  await page.route('**/v0/meeting', async (route) =>
    route.fulfill({ json: { ...await (await route.fetch()).json(), writing: true } }))
  await mic.listens()
  await mic.say('That is all from me')
  await expect(button(page, 'Keep these')).toBeVisible({ timeout: 15_000 })
  await mic.listens()
  const since = Date.now()
  expect(asked('question')).toBe(0)
  await expect.poll(() => asked('question'), { timeout: 12_000, intervals: [100] }).toBe(1)
  expect(Date.now() - since).toBeGreaterThan(6000)
  expect(Date.now() - since).toBeLessThan(9500)
})

test('by keyboard: Type, a paper finished by hand, a line taken off, and the rest kept', async ({ page }) => {
  const { sent, did } = await open(page)
  await expect(button(page, 'Talk')).toHaveCount(0)
  await page.keyboard.press('Tab')
  await expect(button(page, 'Type')).toBeFocused()
  await page.keyboard.press('Enter')
  await inChat(page)
  await expect(field(page)).toBeFocused()
  await expect(page.getByRole('main').getByText(HELLO)).toBeVisible()
  await expect(chats(page)).toHaveCount(0)
  for (const [at, words] of ANSWERS.slice(0, 3).entries()) {
    await page.keyboard.type(words)
    await page.keyboard.press('Enter')
    await expect(lines(page)).toHaveCount(at + 1, { timeout: 15_000 })
    await expect(field(page)).toBeFocused()
    await expect(page.getByRole('status').filter({ hasText: words })).toHaveCount(1)
    await expect(button(page, 'Send')).toBeVisible()
  }
  await button(page, 'Finish').focus()
  await page.keyboard.press('Enter')
  await expect(paper(page)).toBeFocused()
  await expect(button(page, 'Keep nothing')).toBeVisible()
  await button(page, `Remove: ${ANSWERS[1]}`).focus()
  await page.keyboard.press('Enter')
  await expect(lines(page)).toHaveText([ANSWERS[0], ANSWERS[2]])
  await expect(paper(page).getByRole('heading', { name: 'On your mind' })).toHaveCount(0)
  await expect.poll(() => sent.filter(({ what }) => what.startsWith('DELETE')).length).toBe(1)
  // The choice stays open while the talk goes on.
  await type(page, 'And one more thing')
  await expect(lines(page)).toHaveCount(3, { timeout: 15_000 })
  await expect(button(page, 'Keep these')).toBeVisible()
  await button(page, 'Keep these').press('Enter')
  await expect(page).toHaveURL(/\/today$/)
  await expect(page.getByRole('heading', { name: /Mira/ })).toBeVisible()
  expect(did('POST /keep')[0].body?.lines).toHaveLength(3)
})

test('typed too, what was saved opens by itself: the tour; it is gone when the meeting ends', async ({ page }) => {
  await talked(page, 1)
  const chat = page.url()
  const { rows } = await (await page.request.get('/v0/apps/reminders/items?tab=today')).json()
  const seed = await page.request.post(`/v0/threads/${chat.split('/').at(-1)}/messages`, { data: {
    text: 'Mark reminder 1 done', client_id: 'tour', voice_input: false, screen: {
      app: 'reminders', what: { tab: 'today' }, open: null,
      rows: rows.map(({ ref, pos }: { ref: object; pos: number }) => ({ ref, pos })),
    },
  } })
  expect(seed.ok()).toBe(true)
  await page.goto(chat)
  await button(page, 'Change reminder').click()
  const reminders = page.getByRole('region', { name: 'Reminders' })
  await expect(reminders.locator('[data-lit]')).toContainText(rows[0].text)
  await button(page, 'Finish').click()
  await button(page, 'Keep these').click()
  await expect(page).toHaveURL(/\/today$/)
  await page.goBack()
  await expect(page).toHaveURL(chat)
  await expect(page.getByRole('main').getByText(/Reminder changed/)).toBeVisible()
  await expect(reminders).toHaveCount(0)
})

test('a line that changed under the choice keeps nothing: the paper is read again', async ({ page }) => {
  await talked(page, 2)
  await button(page, 'Finish').click()
  const { lines: standing } = await (await page.request.get('/v0/meeting')).json()
  await page.request.delete(`/v0/meeting/lines/${standing[1].id}`)
  await button(page, 'Keep these').click()
  await expect(lines(page)).toHaveText([ANSWERS[0]])
  await inChat(page)
  await button(page, 'Keep these').click()
  await expect(page).toHaveURL(/\/today$/)
})

for (const width of [390, 756]) {
  test(`at ${width} the paper is a chip and a sheet, and comes up with its question`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 })
    await talked(page)
    await expect(paper(page)).toHaveCount(0)
    const chip = page.getByRole('button', { name: 'About you · 4' })
    await chip.click()
    const sheet = page.getByRole('dialog', { name: 'About you' })
    await expect(sheet.locator('[data-line] p')).toHaveText(ANSWERS)
    await expect(sheet.getByText('Nothing is kept yet')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(sheet).toHaveCount(0)
    await expect(chip).toBeFocused()
    await field(page).focus()
    await type(page, 'That is all from me')
    await expect(paper(page).getByRole('button', { name: 'Keep these' })).toBeVisible()
    await expect(field(page)).toBeFocused()
    await expect(field(page)).toBeInViewport()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'no sideways scroll').toBe(true)
    await paper(page).getByRole('button', { name: 'Close' }).click()
    await expect(paper(page)).toHaveCount(0)
    await field(page).fill('Yes')
    await field(page).press('Enter')
    await expect(page).toHaveURL(/\/today$/)
    await expect(today(page)).toBeVisible()
  })
}

test('look around: Today at once, and About me begins the meeting later', async ({ page }) => {
  const { sent } = await open(page)
  await button(page, 'Look around on my own').click()
  await expect(today(page)).toBeVisible()
  await expect(chats(page)).toBeVisible()
  await expect(page.getByText('What should I call you?')).toHaveCount(0)
  expect(sent.map(({ what }) => what)).toEqual(['POST /skip'])
  await page.reload()
  await expect(today(page)).toBeVisible()
  await (await getToKnow(page)).getByRole('button', { name: 'Type' }).click()
  await inChat(page)
  await expect(page.getByRole('main').getByText(HELLO)).toBeVisible()
  await expect(field(page)).toBeFocused()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
})

test('begun from About me by voice: the first line is spoken in its chat, and it listens', async ({ page }) => {
  await voiceOn(page, STREAMING)
  const mic = await listener(page)
  const { asked } = await open(page)
  await button(page, 'Look around on my own').click()
  await expect(today(page)).toBeVisible()
  await (await getToKnow(page)).getByRole('button', { name: 'Talk' }).click()
  await inChat(page)
  await expect(page.getByRole('main').getByText(HELLO)).toBeVisible()
  await expect.poll(() => asked('hello')).toBe(1)
  await mic.listens()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
})

test('nothing is locked, and the app opens on the open meeting with its paper', async ({ page }) => {
  const { thread_id: other } = await (await page.request.post('/v0/threads')).json()
  await open(page, `/c/${other}`)
  await expect(field(page)).toBeVisible()
  await expect(chats(page)).toBeVisible()
  await chats(page).getByRole('link', { name: 'Today' }).click()
  await button(page, 'Type').click()
  await inChat(page)
  await type(page, ANSWERS[0])
  await expect(lines(page)).toHaveCount(1)
  const chat = page.url()
  const again = await page.context().newPage()
  await open(again)
  await expect(again).toHaveURL(chat)
  await expect(lines(again)).toHaveText([ANSWERS[0]])
  await expect(again.getByRole('main').getByText(HELLO)).toBeVisible()
  await again.getByRole('link', { name: 'Today' }).click()
  await expect(today(again)).toBeVisible()
  await expect(chats(again)).toBeVisible()
  await expect(paper(again)).toHaveCount(0)
  await again.goBack()
  await expect(lines(again)).toHaveText([ANSWERS[0]])
  await again.close()
})

test('the microphone refused: the same chat, by typing', async ({ page }) => {
  await voiceOn(page, STREAMING)
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException('no', 'NotAllowedError'))
  })
  await open(page)
  await button(page, 'Talk').click()
  await inChat(page)
  await expect(page.getByRole('main').getByText(HELLO)).toBeVisible()
  await expect(field(page)).toBeFocused()
  await expect(page.getByTestId('voice-session')).toHaveCount(0)
})

test('voice still loads: the first line stands there, the face says so, then it speaks and listens', async ({ page }) => {
  let ready = false
  const state = () => (ready ? 'ready' : 'loading')
  await page.route('**/v0/voice', (route) => route.fulfill({ json: { ...STREAMING, listen: ready, speak: ready, state: state() } }))
  await page.route('**/v0/features', (route) => route.fulfill({
    json: { voice: { installed: true, on: true, state: state() }, pictures: { installed: true, on: true } },
  }))
  const mic = await listener(page)
  const { asked } = await open(page)
  await button(page, 'Talk').click()
  await inChat(page)
  await expect(page.getByRole('main').getByText(HELLO)).toBeVisible()
  await expect(mic.dock).toHaveAttribute('data-voice-state', 'loading')
  await expect(mic.dock.getByText('Loading…')).toBeVisible()
  expect(asked('hello')).toBe(0)
  ready = true
  await expect.poll(() => asked('hello'), { timeout: 10_000 }).toBe(1)
  await mic.listens()
})

test('the meeting is read as the page opens and after an answer, until its notes are through', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  const { did } = await talked(page, 1)
  await page.waitForTimeout(1500)
  const read = did('GET').length
  expect(read).toBeLessThanOrEqual(4)
  await page.waitForTimeout(2500)
  expect(did('GET').length).toBe(read)
  expect(await paper(page).locator('[data-line]').first().evaluate((line) => getComputedStyle(line).animationName)).toBe('none')
})
