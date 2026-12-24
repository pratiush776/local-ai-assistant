import type { Page, Request } from '@playwright/test'
import { expect, test, VOICE_ON, voiceOn } from './fixtures'

// What is still open, on Today: the list under the brief, its ticks and its Talk, against
// the stand-in backend. Its day is not live, so each test makes it so (`liveDay`). For Talk
// by voice, Chromium's stand-in microphone is allowed.

test.use({
  permissions: ['microphone'],
  launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
})

const CV = 'Redo my CV'
const LONG = 'Work out what happens with dad’s boat before the harbour raises its prices again or ask whether my sister still wants to share it with us'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const list = (page: Page) => page.getByRole('region', { name: 'Still open' })
const rows = (page: Page) => list(page).getByRole('listitem')
const tick = (page: Page, text = CV) => button(page, `Mark "${text}" as done`)
const untick = (page: Page, text = CV) => button(page, `Mark "${text}" as not done`)
const undo = (page: Page, text = CV) => button(page, `Undo: ${text}`)
const talk = (page: Page, text = CV) => button(page, `Talk about "${text}"`)
const microphone = (page: Page) => page.getByRole('button', { name: 'Hold to talk' })
const field = (page: Page) => page.getByLabel('Message Splash')
const isMessage = (request: Request) => request.method() === 'POST' && /\/v0\/threads\/[^/]+\/messages$/.test(request.url())

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => Object.assign(window, { splashDesktop: true }))
  await page.request.post('/v0/meeting/skip')
})
test.afterEach(async ({ page }) => { await page.unrouteAll({ behavior: 'ignoreErrors' }) })

/** The stand-in's day, live, with `morning` of its own. */
async function liveDay(page: Page, morning: object = {}) {
  await page.route('**/v0/day?*', async (route) => {
    const json = await (await route.fetch()).json()
    Object.assign(json.morning, { live: true, ...morning })
    return route.fulfill({ json })
  })
}

const saved = async (page: Page): Promise<{ id: string; text: string; revision: number }[]> =>
  (await (await page.request.get('/v0/owner')).json()).notes

/** Leaves `things` open, the first the newest, as somebody does who tells them in one message. */
async function leaveOpen(page: Page, ...things: string[]) {
  const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
  const text = things.toReversed().map((thing) => `I should ${thing[0].toLowerCase()}${thing.slice(1)} some day`).join('. ')
  await page.request.post(`/v0/threads/${id}/messages`, { data: { text, client_id: id } })
  await expect.poll(async () => (await saved(page)).length, { timeout: 15_000 }).toBe(things.length)
}

const SEVEN = [CV, LONG, 'Try the pottery class', 'Call aunt Rosa', 'Sort the photos', 'Learn to swim', 'Fix the bike']

for (const [size, width, height] of [['wide', 1180, 820], ['half a screen', 720, 820], ['a phone', 390, 844]] as const) {
  test(`${size}: five under the brief, the newest first, and all seven in place`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await liveDay(page)
    await leaveOpen(page, ...SEVEN)
    await page.goto('/today')
    await expect(rows(page)).toHaveCount(5)
    await expect(rows(page).locator('time')).toHaveText(Array(5).fill('Today'))
    for (const [at, text] of SEVEN.slice(0, 5).entries()) await expect(rows(page).nth(at)).toContainText(text)
    const brief = (await page.getByRole('region', { name: 'Morning brief' }).boundingBox())!
    const heading = (await page.getByRole('heading', { name: 'Still open' }).boundingBox())!
    expect(heading.y).toBeGreaterThanOrEqual(brief.y + brief.height)

    // The ring stands in line with the heading, and its target is a finger's.
    const ring = (await tick(page).locator('span').first().boundingBox())!
    expect(Math.abs(ring.x - heading.x)).toBeLessThan(1)
    const target = (await tick(page).boundingBox())!
    const [x, y] = [target.x + target.width / 2, target.y + target.height / 2]
    const hit = await tick(page).evaluate((circle, [x, y]) => {
      const reach = (dx: number, dy: number) => {
        let far = 0
        while (document.elementFromPoint(x + dx * (far + 0.5), y + dy * (far + 0.5))?.closest('button') === circle) far += 0.5
        return far
      }
      return { width: reach(1, 0) + reach(-1, 0), height: reach(0, 1) + reach(0, -1) }
    }, [x, y])
    expect(hit.width).toBeGreaterThanOrEqual(43.5)
    expect(hit.height).toBeGreaterThanOrEqual(43.5)

    // Long words wrap beside the button, never under it.
    const row = rows(page).nth(1)
    const words = await row.getByText(LONG, { exact: true }).evaluate((element) => {
      const range = document.createRange()
      range.selectNodeContents(element)
      const box = range.getBoundingClientRect()
      return { right: box.right, lines: new Set([...range.getClientRects()].map((line) => line.top)).size }
    })
    if (width < 700) expect(words.lines).toBeGreaterThan(1)
    expect(words.right).toBeLessThanOrEqual((await talk(page, LONG).boundingBox())!.x)
    for (const box of ['html', '[data-day-scroll]', '[role="tabpanel"] > div']) {
      expect(await page.locator(box).first().evaluate((el) => el.scrollWidth - el.clientWidth), box).toBeLessThanOrEqual(0)
    }

    const stack = page.getByRole('list', { name: 'Notifications' })
    const before = (await stack.boundingBox())!
    await button(page, 'All 7').press('Enter')
    await expect(rows(page)).toHaveCount(7)
    await expect(button(page, 'All 7')).toHaveCount(0)
    await expect(tick(page, SEVEN[5])).toBeFocused()
    await expect(rows(page).last()).toContainText(SEVEN[6])
    expect(await stack.boundingBox()).toEqual(before)
  })
}

test('a tick stays in its place, struck through, until Today is left; its Undo brings it back', async ({ page }) => {
  await liveDay(page)
  await leaveOpen(page, 'Call aunt Rosa', CV, 'Fix the bike')
  await page.goto('/today')
  await tick(page).click()
  await expect(untick(page)).toBeVisible()
  await expect(untick(page)).toBeFocused()
  await expect(talk(page)).toHaveCount(0)
  await expect.poll(async () => (await saved(page)).length).toBe(2)
  await expect(rows(page).nth(1)).toContainText(CV)
  await expect(rows(page).nth(1).locator('[data-struck]')).toHaveCSS('text-decoration-line', 'line-through')

  await undo(page).press('Enter')
  await expect(tick(page)).toBeFocused()
  await expect(talk(page)).toBeVisible()
  await expect.poll(async () => (await saved(page)).map((note) => note.text)).toEqual(['Call aunt Rosa', CV, 'Fix the bike'])
  await expect(rows(page).nth(1)).toContainText(CV)

  // The circle again does what Undo does.
  await tick(page).click()
  await expect.poll(async () => (await saved(page)).length).toBe(2)
  await untick(page).click()
  await expect.poll(async () => (await saved(page)).length).toBe(3)
  await tick(page).click()
  await expect.poll(async () => (await saved(page)).length).toBe(2)
  await page.getByRole('tab', { name: 'Schedule' }).click()
  await page.getByRole('tab', { name: 'Overview' }).click()
  await expect(rows(page)).toHaveCount(2)
  await expect(list(page).getByText(CV)).toHaveCount(0)
})

test('a read that comes in between moves no ticked row, and unticks none', async ({ page }) => {
  await liveDay(page)
  await leaveOpen(page, 'Call aunt Rosa', CV, 'Fix the bike')
  let through = () => {}
  const held = new Promise<void>((resolve) => (through = resolve))
  await page.route('**/v0/owner/*', async (route) => {
    await held
    await route.continue()
  })
  await page.goto('/today')
  await tick(page).click()
  await expect(untick(page)).toBeVisible()
  // Read again before the change was through: the note is still in it.
  const again = () => Promise.all([
    page.waitForResponse((response) => response.url().endsWith('/v0/owner')),
    page.evaluate(() => { window.dispatchEvent(new Event('visibilitychange')) }),
  ])
  await again()
  await expect(untick(page)).toBeVisible()
  // And after it, with something newer: it is not.
  through()
  await expect.poll(async () => (await saved(page)).length).toBe(2)
  const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
  await page.request.post(`/v0/threads/${id}/messages`, { data: { text: 'I should learn to swim some day', client_id: id } })
  await expect.poll(async () => (await saved(page)).length, { timeout: 15_000 }).toBe(3)
  await again()
  await expect(rows(page)).toHaveCount(4)
  for (const [at, text] of ['Learn to swim', 'Call aunt Rosa', CV, 'Fix the bike'].entries()) {
    await expect(rows(page).nth(at)).toContainText(text)
  }
  await expect(untick(page)).toBeVisible()
})

test('a change that failed is drawn back, and one line says so', async ({ page }) => {
  await liveDay(page)
  await leaveOpen(page, CV)
  const fails = (status: number) => page.route('**/v0/owner/*', (route) => route.fulfill({ status, json: {} }), { times: 1 })
  await page.goto('/today')
  const said = list(page).getByRole('alert')
  await fails(500)
  await tick(page).click()
  await expect(said).toHaveText('Couldn’t tick that off. Try again.')
  await expect(tick(page)).toBeVisible()
  await tick(page).click()
  await expect(said).toHaveCount(0)
  await expect.poll(async () => (await saved(page)).length).toBe(0)
  await fails(500)
  await undo(page).click()
  await expect(said).toHaveText('Couldn’t bring that back. Try again.')
  await expect(untick(page)).toBeVisible()
  await fails(409)
  await undo(page).click()
  await expect(said).toHaveText('That can’t be brought back any more.')
  await expect(untick(page)).toBeVisible()
})

test('Talk begins a chat about it, typed where there is no voice; the open app stays behind', async ({ page }) => {
  await liveDay(page)
  await leaveOpen(page, CV)
  await page.goto('/today')
  await button(page, 'Open apps').click()
  await page.getByRole('menuitem', { name: 'Clock' }).click()
  await expect(page.getByRole('region', { name: 'Clock' })).toBeVisible()
  const sent: Request[] = []
  page.on('request', (request) => { if (isMessage(request)) sent.push(request) })
  // From the keyboard, which leaves the app open; a second press while the chat is made does nothing.
  await talk(page).evaluate((element: HTMLElement) => { element.click(); element.click() })
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(field(page)).toBeFocused()
  await expect(button(page, 'Copy answer')).toBeVisible({ timeout: 15_000 })
  expect(sent).toHaveLength(1)
  const body = sent[0].postDataJSON()
  expect(body).toMatchObject({ text: "Let's talk about this: Redo my CV.", voice_input: false })
  expect(body.screen ?? null).toBeNull()
  expect(body.open ?? false).toBe(false)
  await expect(page.getByRole('region', { name: 'Clock' })).toHaveCount(0)
})

test('Talk waits in line while Splash is away', async ({ page }) => {
  await liveDay(page)
  await leaveOpen(page, CV)
  await page.route('**/v0/status', async (route) => {
    const status = await (await route.fetch()).json()
    return route.fulfill({ json: { ...status, away: { job_id: 'job', thread_id: 'other', kind: 'video' } } })
  })
  await page.goto('/today')
  await expect(page.getByPlaceholder('Message Splash: it waits for the video')).toBeVisible()
  await talk(page).click()
  await expect(button(page, "Remove: Let's talk about this: Redo my CV.")).toBeVisible()
})

for (const refused of [false, true]) {
  test(`Talk by voice: ${refused ? 'the microphone refused, it goes as typed' : 'the microphone stays on in the chat'}`, async ({ page }) => {
    await voiceOn(page, { ...VOICE_ON, streaming: true })
    if (refused) {
      await page.addInitScript(() => {
        navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException('no', 'NotAllowedError'))
      })
    }
    let says = ''
    await page.route('**/v0/voice/listen/**', (route) => {
      if (route.request().method() === 'DELETE') return route.fulfill({ status: 204 })
      const final = says ? { text: says, reopened: false, ms: 5, error: null, clear: true } : null
      says = ''
      return route.fulfill({ json: { hearing: false, candidate: false, pending: false, partial: '', certain: '', reopened: false, final } })
    })
    await liveDay(page)
    await leaveOpen(page, CV)
    await page.goto('/today')
    await expect(microphone(page)).toBeVisible()
    const sent: Request[] = []
    page.on('request', (request) => { if (isMessage(request)) sent.push(request) })
    await talk(page).click()
    await expect(page).toHaveURL(/\/c\/[^/]+$/)
    await expect.poll(() => sent.length).toBe(1)
    const body = sent[0].postDataJSON()
    expect(body).toMatchObject({ text: "Let's talk about this: Redo my CV.", voice_input: !refused })
    expect(body.open ?? false).toBe(false)
    expect(body.speak ?? false).toBe(!refused)
    const on = page.getByTestId('voice-session')
    if (refused) {
      await expect(on).toHaveCount(0)
      await expect(field(page)).toBeFocused()
      return
    }
    await expect(on).toHaveAttribute('data-voice-state', 'listening')
    await expect(button(page, 'Copy answer')).toBeVisible({ timeout: 15_000 })
    says = 'I would start with the first page'
    await expect.poll(() => sent.length, { timeout: 15_000 }).toBe(2)
    expect(sent[1].url()).toBe(sent[0].url())
    expect(sent[1].postDataJSON()).toMatchObject({ text: 'I would start with the first page', voice_input: true })
    await expect(on).toHaveAttribute('data-voice-state', 'listening')
  })
}

for (const wasOn of [false, true]) {
  test(`a chat that could not be made: one line under the row, the microphone ${wasOn ? 'on as it was' : 'off again'}`, async ({ page }) => {
    await voiceOn(page, { ...VOICE_ON, streaming: true })
    await page.route('**/v0/voice/listen/**', (route) => route.request().method() === 'DELETE'
      ? route.fulfill({ status: 204 })
      : route.fulfill({ json: { hearing: false, candidate: false, pending: false, partial: '', certain: '', reopened: false, final: null } }))
    await liveDay(page)
    await leaveOpen(page, CV)
    await page.goto('/today')
    const on = page.getByTestId('voice-session')
    if (wasOn) {
      await microphone(page).click()
      await expect(on).toHaveAttribute('data-voice-state', 'listening')
    } else await expect(microphone(page)).toBeVisible()
    await page.route('**/v0/threads', (route) => route.request().method() === 'POST' ? route.fulfill({ status: 500 }) : route.continue(), { times: 1 })
    await talk(page).click()
    await expect(list(page).getByRole('alert')).toHaveText('Couldn’t start a chat. Try again.')
    await expect(page.getByText('Your message is still here')).toHaveCount(0)
    await expect(on).toHaveCount(wasOn ? 1 : 0)
    await talk(page).click()
    await expect(page).toHaveURL(/\/c\/[^/]+$/)
  })
}

test.describe('on a touch screen', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

  test('the cursor stands in the message box of the chat Talk began', async ({ page }) => {
    await liveDay(page)
    await leaveOpen(page, CV)
    await page.goto('/today')
    await expect(field(page)).not.toBeFocused()
    await talk(page).tap()
    await expect(page).toHaveURL(/\/c\/[^/]+$/)
    await expect(field(page)).toBeFocused()
  })
})

test('it stands on a day with nothing scheduled; with nothing open there is no heading', async ({ page }) => {
  await liveDay(page, { items: [] })
  await page.goto('/today')
  const nothing = page.getByRole('heading', { name: 'Nothing scheduled today' })
  await expect(nothing).toBeVisible()
  await expect(page.getByText('Still open')).toHaveCount(0)
  await leaveOpen(page, CV)
  await page.reload()
  await expect(rows(page)).toHaveCount(1)
  expect((await rows(page).boundingBox())!.y).toBeGreaterThan((await nothing.boundingBox())!.y)
})

test('notes that can not be read are not spoken of', async ({ page }) => {
  await liveDay(page)
  const read = page.waitForResponse((response) => response.url().endsWith('/v0/owner'))
  await page.route('**/v0/owner', (route) => route.fulfill({ status: 500 }))
  await page.goto('/today')
  await read
  await expect(page.getByRole('heading', { name: 'Morning brief' })).toBeVisible()
  await expect(page.getByText('Still open')).toHaveCount(0)
  await expect(page.getByRole('tabpanel').getByRole('alert')).toHaveCount(0)
})

test('the demo’s day has no list', async ({ page }) => {
  await leaveOpen(page, CV)
  let asked = 0
  page.on('request', (request) => { if (request.url().endsWith('/v0/owner')) asked += 1 })
  await page.goto('/today')
  await expect(page.getByRole('heading', { name: 'Morning brief' })).toBeVisible()
  await page.waitForTimeout(500)
  await expect(page.getByText('Still open')).toHaveCount(0)
  expect(asked).toBe(0)
})

test('left open in a chat, it is in the row and on Today; Undo takes it back', async ({ page }) => {
  await liveDay(page)
  await page.goto('/today')
  const say = async () => {
    const answers = await button(page, 'Copy answer').count()
    await field(page).fill('I should really redo my CV some day')
    await field(page).press('Enter')
    await expect(button(page, 'Copy answer')).toHaveCount(answers + 1, { timeout: 15_000 })
  }
  const row = page.locator('.reply').getByText('Still open: Redo my CV', { exact: true })
  const today = page.getByRole('navigation', { name: 'Conversations' }).getByRole('link', { name: 'Today', exact: true })
  await say()
  await expect(row).toBeVisible()
  await undo(page, 'Still open: Redo my CV').click()
  await expect(row).toHaveCount(0)
  await expect.poll(async () => (await saved(page)).length).toBe(0)
  await say()
  await expect(row).toBeVisible()
  await today.click()
  await expect(rows(page)).toHaveCount(1)
  await expect(rows(page)).toContainText(CV)
  const about = page.getByRole('region', { name: 'About me' })
  await button(page, 'Open apps').click()
  await page.getByRole('menuitem', { name: 'Knowledge' }).click()
  await button(page, 'About me').click()
  await expect(about.getByRole('article')).toContainText('Still open')
})
