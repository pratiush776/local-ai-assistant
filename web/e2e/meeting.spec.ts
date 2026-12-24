import type { Page, Request } from '@playwright/test'
import { expect, test, VOICE_ON, voiceOn } from './fixtures'

// The first meeting on a personal Mac against the stand-in backend, from the hello to the
// goodbye: by voice (a listener whose words the test speaks), by typing and by keyboard.

test.use({
  viewport: { width: 1440, height: 900 },
  permissions: ['microphone'],
  launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
})
test.afterEach(async ({ page }) => { await page.unrouteAll({ behavior: 'ignoreErrors' }) })

const HELLO = "Hi, I'm Splash. I just moved in on this Mac, so I'm new here. What should I call you?"
/** What is said, and the line each gives. */
const SAID = ['Mira', 'I want to run a half marathon', 'I got a new desk', 'I should redo the CV some day']
const LINES = ['Mira', 'Wants to run a half marathon', 'Got a new desk', 'Redo the CV']
const STREAMING = { ...VOICE_ON, streaming: true }

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const chats = (page: Page) => page.getByRole('navigation', { name: 'Conversations' })
const paper = (page: Page) => page.getByRole('complementary', { name: 'About you' })
const field = (page: Page) => page.getByLabel('Message Splash')
const today = (page: Page) => page.getByRole('heading', { name: /^Good (morning|afternoon|evening)/ })
const inChat = (page: Page) => expect(page).toHaveURL(/\/c\/[^/]+$/)
const lines = (page: Page) => paper(page).locator('[data-line]:not([data-line="gone"]) p')
const day = (page: Page) => button(page, 'See your day')
const rows = (page: Page) => page.getByRole('button', { name: /^Undo/ })
const talk = (page: Page) => chats(page).getByRole('link', { name: /^Getting to know you/ })
const state = async (page: Page) => (await (await page.request.get('/v0/meeting')).json()).state
/** "See your day" is quiet while they talk, and the filled button once it is over. */
const QUIET = 'rgb(239, 236, 230)', FILLED = 'rgb(26, 26, 26)'
/** The page reads that the talk is over. Asked for before what ends it. */
const ends = (page: Page) => page.waitForResponse(async (response) => response.request().method() === 'GET'
  && new URL(response.url()).pathname === '/v0/meeting' && (await response.json()).state === 'done', { timeout: 25_000 })

/** Opens the personal app; `sent` holds what the page asked of the meeting and changed in the notes, in order. */
async function open(page: Page, path = '/today') {
  await page.addInitScript(() => Object.assign(window, { splashDesktop: true }))
  const sent: { what: string; body: Record<string, unknown> | null }[] = []
  const messages: string[] = []
  page.on('request', (request: Request) => {
    const { pathname } = new URL(request.url())
    if (/^\/v0\/(meeting|owner\/)|\/unnote$/.test(pathname)) {
      sent.push({ what: `${request.method()} ${pathname.slice('/v0/'.length)}`, body: request.postDataJSON() })
    }
    if (request.method() === 'POST' && /\/messages$/.test(pathname)) messages.push(request.postDataJSON().text)
  })
  await page.goto(path)
  const did = (what: string) => sent.filter((one) => one.what === what)
  return { sent, messages, did, asked: () => did('POST meeting/speech').length }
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

/** Begins by typing and tells `count` things, each on the paper before the next. */
async function talked(page: Page, count = SAID.length) {
  const seen = await open(page)
  await button(page, 'Type').click()
  await inChat(page)
  for (const [at, words] of SAID.slice(0, count).entries()) {
    await type(page, words)
    await noted(page, at + 1)
  }
  return seen
}

/** Begins by voice and says the name and one thing. */
async function spoken(page: Page, mic: Awaited<ReturnType<typeof listener>>) {
  await voiceOn(page, STREAMING)
  const seen = await open(page)
  await button(page, 'Talk').click()
  for (const [at, words] of SAID.slice(0, 2).entries()) {
    await mic.listens()
    await mic.say(words)
    await expect(lines(page)).toHaveText(LINES.slice(0, at + 1), { timeout: 15_000 })
  }
  await mic.listens()
  return seen
}

/** The microphone goes on listening after the answer, and after the one to `words` too. */
async function staysOn(page: Page, mic: Awaited<ReturnType<typeof listener>>, words: string) {
  const answers = page.getByRole('main').locator('.answer').filter({ hasText: 'stand-in' })
  const stays = async (count: number) => {
    await expect(answers).toHaveCount(count, { timeout: 15_000 })
    await mic.listens()
    await page.waitForTimeout(1500)
    await mic.listens()
  }
  await stays(4) // to the two things told, the goodbye and what was said after it
  await mic.say(words)
  await stays(5)
}

/** Knowledge, About me. */
async function aboutMe(page: Page) {
  await button(page, 'Open apps').click()
  await page.getByRole('menuitem', { name: 'Knowledge' }).click()
  await button(page, 'About me').click()
  return page.getByRole('region', { name: 'About me' })
}

const SPEECH = /\/v0\/threads\/[^/]+\/speech\?/
/** Answers are spoken for about five seconds: the first piece of each comes eight times. */
async function longAnswer(page: Page) {
  await page.route(SPEECH, async (route) => {
    const response = await route.fetch()
    const [first, ...rest] = (await response.text()).split('\n\n')
    await route.fulfill({ response, body: [...Array<string>(8).fill(first), ...rest].join('\n\n') })
  })
}

/** `count` lines are noted and on the page: docked, or counted on the chip. */
async function noted(page: Page, count: number) {
  await expect(lines(page).or(page.getByText(`About you · ${count}`, { exact: true })).first()).toBeVisible({ timeout: 15_000 })
  if (await paper(page).count()) await expect(lines(page)).toHaveCount(count, { timeout: 15_000 })
}

test('by voice from the hello to Today: the paper fills, the goodbye is spoken, the microphone goes off', async ({ page }) => {
  await voiceOn(page, STREAMING)
  const mic = await listener(page)
  await page.addInitScript(() => {
    const ask = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    const seen = Object.assign(window, { opened: 0 })
    navigator.mediaDevices.getUserMedia = (what) => { seen.opened++; return ask(what) }
  })
  const { sent, asked, messages } = await open(page)
  await expect(page.getByRole('heading', { name: 'Hi, I’m Splash.' })).toBeVisible()
  await expect(page.locator('.hello-face .splash-fill').first()).toBeVisible()
  await expect(chats(page).or(field(page))).toHaveCount(0)
  expect(sent).toEqual([])

  await button(page, 'Talk').click()
  await inChat(page)
  await expect(page.getByRole('main').getByText(HELLO)).toBeVisible()
  await expect.poll(asked).toBe(1)
  await mic.listens()
  expect(await page.evaluate(() => (window as unknown as { opened: number }).opened), 'one microphone, from the press on').toBe(1)
  await expect(chats(page).or(paper(page))).toHaveCount(0)

  for (const [at, words] of SAID.entries()) {
    await mic.say(words)
    await expect(lines(page)).toHaveText(LINES.slice(0, at + 1), { timeout: 15_000 })
    await mic.listens()
  }
  await expect(paper(page).getByRole('heading')).toHaveText(['About you', 'Also', 'Still open'])
  await expect(rows(page)).toHaveCount(0)
  await expect(day(page)).toHaveCSS('background-color', QUIET)

  await longAnswer(page)
  await mic.say('Good night, Splash')
  await expect(day(page)).toHaveCSS('background-color', FILLED, { timeout: 15_000 })
  await expect(mic.dock, 'on while the goodbye is spoken').toHaveAttribute('data-voice-state', 'speaking')
  await expect(mic.dock).toHaveCount(0, { timeout: 10_000 })
  await expect(field(page)).toBeVisible()
  await expect(lines(page)).toHaveCount(4)
  await day(page).click()
  await expect(today(page)).toBeVisible()
  await expect(paper(page)).toHaveCount(0)
  expect(messages).toEqual([...SAID, 'Good night, Splash'])
  expect(sent.filter(({ what }) => !what.startsWith('GET')).map(({ what }) => what), 'nothing else changed a note')
    .toEqual(['POST meeting', 'POST meeting/speech'])
})

test('the person who speaks over the goodbye keeps the microphone, also after the next answer', async ({ page }) => {
  const mic = await listener(page)
  const { messages } = await spoken(page, mic)
  await longAnswer(page)
  const over = ends(page)
  await mic.say('Good night')
  await over
  await expect(mic.dock).toHaveAttribute('data-voice-state', 'speaking')
  await page.unroute(SPEECH)
  await mic.say('I got one more thing')
  await expect.poll(() => messages.at(-1)).toBe('I got one more thing')
  await staysOn(page, mic, 'I got a bike')
  await expect(lines(page), 'lines go on coming').toHaveText([...LINES.slice(0, 2), 'Got one more thing', 'Got a bike'], { timeout: 15_000 })
})

test('the person who speaks first, just after the goodbye, keeps the microphone', async ({ page }) => {
  const mic = await listener(page)
  const { messages } = await spoken(page, mic)
  await page.route('**/v0/meeting', async (route) => {
    const json = await (await route.fetch()).json()
    if (json.state === 'done') await page.waitForTimeout(1500)
    await route.fulfill({ json })
  })
  const over = ends(page)
  await mic.say('Good night')
  await expect.poll(() => state(page), { timeout: 15_000 }).toBe('done')
  await mic.listens()
  await mic.begin('One more')
  await over
  await page.waitForTimeout(500)
  await expect(mic.dock).toHaveAttribute('data-voice-state', 'hearing')
  await mic.end('One more thing')
  await expect.poll(() => messages.at(-1)).toBe('One more thing')
  await staysOn(page, mic, 'And another')
})

test('answers not spoken: the microphone goes off once the goodbye is there', async ({ page }) => {
  await page.request.put('/v0/settings', { data: { spoken_replies: 'never' } })
  const mic = await listener(page)
  await spoken(page, mic)
  const over = ends(page)
  await mic.say('Good night')
  await over
  await expect(mic.dock).toHaveCount(0)
})

test('the paper leads to Today at any time: the microphone goes off, and the talk stays open', async ({ page }) => {
  const mic = await listener(page)
  await spoken(page, mic)
  await day(page).click()
  await expect(today(page)).toBeVisible()
  await expect(mic.dock.or(paper(page))).toHaveCount(0)
  expect(await state(page)).toBe('talking')
  await talk(page).click()
  await expect(lines(page)).toHaveText(LINES.slice(0, 2))
})

test('a goodbye taken back takes the end back; the next one ends the talk', async ({ page }) => {
  const mic = await listener(page)
  const { messages } = await spoken(page, mic)
  const over = ends(page)
  await mic.say('Late voice, good night')
  await expect.poll(() => state(page), { timeout: 15_000, intervals: [100] }).toBe('done')
  await button(page, `Remove: ${LINES[1]}`).click() // the meeting is read with the notes
  await over
  await expect(day(page)).toHaveCSS('background-color', FILLED)
  await mic.begin('and one')
  await expect(day(page)).toHaveCSS('background-color', QUIET)
  expect(await state(page)).toBe('talking')
  const overAgain = ends(page)
  await mic.end('and one more thing')
  await expect.poll(() => messages.at(-1)).toBe('Late voice, good night and one more thing')
  await overAgain
  await expect(mic.dock).toHaveCount(0, { timeout: 10_000 })
})

test('by keyboard: the name, two lines, one and the name taken out, a goodbye, and Today without a name', async ({ page }) => {
  const { sent } = await open(page)
  await expect(button(page, 'Talk')).toHaveCount(0)
  await page.keyboard.press('Tab')
  await expect(button(page, 'Type')).toBeFocused()
  await page.keyboard.press('Enter')
  await inChat(page)
  await expect(field(page)).toBeFocused()
  await expect(page.getByRole('main').getByText(HELLO)).toBeVisible()
  await expect(chats(page)).toHaveCount(0)
  for (const [at, words] of SAID.slice(0, 3).entries()) {
    await page.keyboard.type(words)
    await page.keyboard.press('Enter')
    await expect(lines(page)).toHaveCount(at + 1, { timeout: 15_000 })
    await expect(field(page)).toBeFocused()
    await expect(page.getByRole('status').filter({ hasText: LINES[at] })).toHaveCount(1)
    await expect(button(page, 'Send')).toBeVisible()
  }
  await expect(rows(page)).toHaveCount(0)
  await expect(page.locator('[aria-live="polite"]').getByText(/^Noted/)).toHaveCount(0)
  for (const line of [LINES[1], LINES[0]]) {
    await button(page, `Remove: ${line}`).focus()
    await page.keyboard.press('Enter')
    await expect(lines(page).filter({ hasText: line })).toHaveCount(0)
    await expect(paper(page)).toBeFocused()
  }
  await expect(lines(page)).toHaveText([LINES[2]])
  // The name told again shows again, and is told again.
  await type(page, 'Call me June')
  await expect(lines(page)).toHaveText(['June', LINES[2]], { timeout: 15_000 })
  await expect(page.getByRole('status').filter({ hasText: 'About you: June' })).toHaveCount(1)
  await button(page, 'Remove: June').press('Enter')
  await expect(lines(page)).toHaveText([LINES[2]])
  await type(page, 'Good night')
  // The stand-in's day greets somebody without a name by one of its own.
  await page.route('**/v0/day?*', async (route) => {
    const json = await (await route.fetch()).json()
    json.morning.name = (await (await page.request.get('/v0/profile')).json()).name
    await route.fulfill({ json })
  })
  await day(page).focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: 'Good morning.', exact: true })).toBeVisible()
  expect((await (await page.request.get('/v0/owner')).json()).notes.map(({ text }: { text: string }) => text)).toEqual([LINES[2]])
  expect(sent.filter(({ what }) => what.startsWith('POST owner/')).map(({ body }) => body?.action)).toEqual(['forget', 'forget', 'forget'])
  await expect((await aboutMe(page)).getByLabel('Preferred name')).toHaveValue('')
})

test('a line is typed right where it stands: Enter or leaving it keeps the words, Escape and nothing typed do not', async ({ page }) => {
  const { sent } = await talked(page, 2)
  const change = (line: string) => page.getByRole('textbox', { name: `Change: ${line}`, exact: true })
  await button(page, 'Change: Mira').click()
  await expect(change('Mira')).toBeFocused()
  await page.keyboard.type('Mirabel') // in place of the old words, which are selected
  await page.keyboard.press('Enter')
  await expect(lines(page)).toHaveText(['Mirabel', LINES[1]])
  await expect(paper(page)).toBeFocused()
  await button(page, `Change: ${LINES[1]}`).click()
  await page.keyboard.type('Something else')
  await page.keyboard.press('Escape')
  await expect(paper(page)).toBeFocused()
  await button(page, `Change: ${LINES[1]}`).click()
  await change(LINES[1]).fill(' ')
  await field(page).click()
  await expect(lines(page)).toHaveText(['Mirabel', LINES[1]])
  await button(page, `Change: ${LINES[1]}`).click()
  await change(LINES[1]).fill('Wants to run a whole marathon')
  await field(page).click()
  await expect(lines(page)).toHaveText(['Mirabel', 'Wants to run a whole marathon'])
  await expect(field(page)).toBeFocused()
  await expect.poll(() => sent.filter(({ what }) => what.startsWith('POST owner/')).map(({ body }) => [body?.action, body?.text]))
    .toEqual([['edit', 'Mirabel'], ['edit', 'Wants to run a whole marathon']])
  await expect((await aboutMe(page)).getByLabel('Preferred name')).toHaveValue('Mirabel')
})

test('a line that could not be taken out comes back, and one that changed comes back as it is', async ({ page }) => {
  await talked(page, 2)
  await page.route('**/v0/owner/*', async (route) => { await page.waitForTimeout(400); await route.abort() }, { times: 1 })
  await page.route('**/v0/threads', (route) => route.abort())
  await button(page, `Remove: ${LINES[1]}`).click()
  await expect(lines(page)).toHaveText([LINES[0]])
  await expect(lines(page)).toHaveText(LINES.slice(0, 2))
  await expect(page.getByText("Can't reach Splash on this Mac. Is it running?")).toBeVisible()
  await page.unroute('**/v0/threads')
  // Changed in another window meanwhile.
  await page.request.put('/v0/profile', { data: { name: 'Mirabel' } })
  await button(page, 'Change: Mira').click()
  await page.keyboard.type('Mina')
  await page.keyboard.press('Enter')
  await expect(lines(page)).toHaveText(['Mirabel', LINES[1]])
  await button(page, 'Remove: Mirabel').click()
  await expect(lines(page)).toHaveText([LINES[1]])
})

test('typed too, what was saved opens by itself: the tour; it is gone when the talk is left', async ({ page }) => {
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
  await expect(button(page, 'Copy answer')).toHaveCount(2)
  const over = ends(page)
  await type(page, 'Good night')
  await over
  await day(page).click()
  await expect(page).toHaveURL(/\/today$/)
  await page.goBack()
  await expect(page).toHaveURL(chat)
  await expect(page.getByRole('main').getByText(/Reminder changed/)).toBeVisible()
  await expect(reminders).toHaveCount(0)
})

for (const width of [390, 756]) {
  test(`at ${width} the paper is a chip and a sheet, and comes up once after the goodbye`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 })
    await talked(page, 3)
    await expect(paper(page)).toHaveCount(0)
    await page.getByRole('button', { name: 'About you · 3' }).click()
    const sheet = page.getByRole('dialog', { name: 'About you' })
    await expect(sheet.locator('[data-line] p')).toHaveText(LINES.slice(0, 3))
    await sheet.getByRole('button', { name: `Remove: ${LINES[1]}` }).click()
    await expect(sheet.locator('[data-line] p')).toHaveText([LINES[0], LINES[2]])
    await expect(sheet.getByRole('button', { name: 'See your day' })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(sheet).toHaveCount(0)
    const chip = page.getByRole('button', { name: 'About you · 2' })
    await expect(chip).toBeFocused()
    const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)
    expect(await fits(), 'no sideways scroll').toBe(true)

    await field(page).focus()
    await type(page, 'Good night')
    await expect(paper(page).getByRole('button', { name: 'See your day' })).toBeVisible()
    await expect(field(page).and(page.locator(':focus'))).toBeInViewport()
    expect(await fits(), 'no sideways scroll').toBe(true)
    if (width === 390) await paper(page).getByRole('button', { name: 'Close' }).click()
    else await type(page, 'One more thing')
    await expect(paper(page)).toHaveCount(0)
    await type(page, 'Bye again')
    await page.waitForTimeout(800)
    await expect(paper(page), 'no second time').toHaveCount(0)
    await chip.click()
    await sheet.getByRole('button', { name: 'See your day' }).click()
    await expect(today(page)).toBeVisible()
    await expect(sheet).toHaveCount(0)
  })
}

test('left halfway: the app opens on Today, and the talk is in the list with its paper', async ({ page }) => {
  await talked(page, 2)
  const chat = page.url()
  const again = await page.context().newPage()
  await open(again, '/')
  await expect(today(again)).toBeVisible()
  await expect(chats(again)).toBeVisible()
  await talk(again).click()
  await expect(again).toHaveURL(chat)
  await expect(lines(again)).toHaveText(LINES.slice(0, 2))
  await expect(again.getByRole('main').getByText(HELLO)).toBeVisible()
  await expect(rows(again)).toHaveCount(0)
  await again.getByRole('link', { name: 'Today' }).click()
  // The talk ends in the other window: here it is a chat like any other.
  const over = ends(page)
  await type(page, 'Good night')
  await over
  await talk(again).click()
  await expect(rows(again)).toHaveCount(2)
  await expect(chats(again)).toBeVisible()
  await expect(paper(again)).toHaveCount(0)
  await again.close()
})

test('it does not come up over the open sheet; finished and opened again it is a chat like any other', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await talked(page, 1)
  const over = ends(page)
  await field(page).fill('Tell me something slow, good night')
  await field(page).press('Enter')
  await page.getByRole('button', { name: 'About you · 1' }).click()
  const sheet = page.getByRole('dialog', { name: 'About you' })
  await expect(sheet).toBeVisible()
  await over
  await page.waitForTimeout(500) // it would come up now
  await expect(page.locator('.paper-card')).toHaveCount(0)
  await sheet.getByRole('button', { name: 'Close' }).click()
  await expect(sheet.or(paper(page)).or(rows(page))).toHaveCount(0)
  // Opened again: no chip, and docked no paper.
  await page.reload()
  await expect(button(page, 'Undo: Noted: You go by Mira')).toBeVisible()
  await expect(button(page, 'Chat details')).toBeVisible()
  await expect(page.getByText(/^About you/)).toHaveCount(0)
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(chats(page)).toBeVisible()
  await expect(paper(page)).toHaveCount(0)
})

for (const by of ['Type', 'Talk']) {
  test(`look around: Today at once, and About me begins the meeting later, by ${by}`, async ({ page }) => {
    await voiceOn(page, STREAMING)
    const mic = await listener(page)
    const { sent, asked } = await open(page)
    await button(page, 'Look around on my own').click()
    await expect(today(page)).toBeVisible()
    await expect(chats(page)).toBeVisible()
    expect(sent.map(({ what }) => what)).toEqual(['POST meeting/skip'])
    await page.reload()
    await (await aboutMe(page)).getByRole('region', { name: 'Get to know me' }).getByRole('button', { name: by }).click()
    await inChat(page)
    await expect(page.getByRole('main').getByText("We haven't really met yet.")).toBeVisible()
    await expect(page.locator('.island-wrap')).toHaveCount(0)
    if (by === 'Type') return expect(field(page)).toBeFocused()
    await expect.poll(asked).toBe(1)
    await mic.listens()
  })
}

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
  expect(asked()).toBe(0)
  ready = true
  await expect.poll(() => asked(), { timeout: 10_000 }).toBe(1)
  await mic.listens()
})

test('the meeting is read after an answer and once its notes are through, and not in between', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  const { did } = await talked(page, 1)
  await page.waitForTimeout(500)
  const read = did('GET meeting').length
  expect(read).toBeGreaterThan(0)
  expect(read).toBeLessThanOrEqual(3)
  await page.waitForTimeout(4000)
  expect(did('GET meeting').length).toBe(read)
  expect(await paper(page).locator('[data-line]').first().evaluate((line) => getComputedStyle(line).animationName)).toBe('none')
})
