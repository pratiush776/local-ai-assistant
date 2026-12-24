import type { Page } from '@playwright/test'
import type { Thread } from '../src/core/types'
import { expect, test, voiceOn } from './fixtures'

// What a message changed in the notes about the person: the row under its answer, against
// the stand-in backend, which notes what its rule finds a second after the answer.

const WANTS = 'I want to move into design, but I’m scared of starting over.'
const WANTED = 'Noted: Wants to move into design · Scared of starting over'

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const undo = (page: Page, line = WANTED) => button(page, `Undo: ${line}`)
const row = (page: Page, line = WANTED) => page.locator('.reply').getByText(line, { exact: true })
const told = (page: Page, line = WANTED) => page.locator('[aria-live="polite"]').getByText(line, { exact: true })
const scroller = (page: Page) => page.locator('.fade-top')

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => Object.assign(window, { splashDesktop: true }))
  await page.request.post('/v0/meeting/skip')
})
test.afterEach(async ({ page }) => { await page.unrouteAll({ behavior: 'ignoreErrors' }) })

/** Sends `words` in the chat on the screen, and waits for the whole answer. */
async function say(page: Page, words: string) {
  const answers = await button(page, 'Copy answer').count()
  await page.getByLabel('Message Splash').fill(words)
  await page.getByLabel('Message Splash').press('Enter')
  await expect(button(page, 'Copy answer')).toHaveCount(answers + 1, { timeout: 15_000 })
}

async function chat(page: Page, words = WANTS) {
  await page.goto('/today')
  await say(page, words)
}

async function aboutMe(page: Page) {
  await button(page, 'Open apps').click()
  await page.getByRole('menuitem', { name: 'Knowledge' }).click()
  await button(page, 'About me').click()
  return page.getByRole('region', { name: 'About me' })
}

/** Changes what each read of a chat says with `change`. */
async function reads(page: Page, change: (thread: Pick<Thread, 'noting' | 'turns'>) => void) {
  await page.route(/\/v0\/threads\/[^/]+$/, async (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    const json = await (await route.fetch()).json()
    change(json)
    return route.fulfill({ json })
  })
}

for (const [size, width, height] of [['wide', 1180, 820], ['half a screen', 720, 820], ['a phone', 390, 844]] as const) {
  test(`${size}: one row under the answer, above Copy, with an Undo of a full target`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await chat(page)
    await expect(row(page)).toBeVisible()
    await expect(undo(page)).toHaveText('Undo')
    const [answer, noted, target, copy] = await Promise.all(
      [page.locator('.answer'), row(page), undo(page), button(page, 'Copy answer')].map(async (each) => (await each.boundingBox())!))
    expect(noted.y).toBeGreaterThanOrEqual(answer.y + answer.height)
    expect(copy.y).toBeGreaterThanOrEqual(noted.y + noted.height)
    expect(target.x).toBeGreaterThanOrEqual(noted.x + noted.width)
    expect(target.x + target.width).toBeLessThanOrEqual(width)
    expect(target.width).toBeGreaterThanOrEqual(44)
    // Where the page's type is small the button is lower than 44px: its target is not.
    for (const from of [-21, 21]) {
      const at = [target.x + target.width / 2, target.y + target.height / 2 + from]
      expect(await page.evaluate(([x, y]) => document.elementFromPoint(x, y)?.textContent, at)).toBe('Undo')
    }
  })
}

test('what was taken out is counted, never named', async ({ page }) => {
  await chat(page)
  await expect(row(page)).toBeVisible()
  await say(page, 'I got the job as an illustrator. Forget that I was scared')
  const both = 'Noted: Got the job as an illustrator · an older note taken out'
  await expect(row(page, both)).toBeVisible()
  // The note that went is no longer one the first message gave.
  await expect(row(page, 'Noted: Wants to move into design')).toBeVisible()
  await say(page, 'Forget both of them')
  // Of the message before only what it took out is left.
  await expect(row(page, 'Taken out of your notes')).toHaveCount(2)
  await expect(page.locator('.reply').getByText(/^Noted/)).toHaveCount(0)
  await undo(page, 'Taken out of your notes').last().click()
  await expect(row(page, both)).toBeVisible()
  await expect(row(page, 'Taken out of your notes')).toHaveCount(0)
  await say(page, 'I got a new desk. Forget both of them')
  await expect(row(page, 'Noted: Got a new desk · 2 older notes taken out')).toBeVisible()
})

test('one thing settled is counted, never named, and Undo opens it again', async ({ page }) => {
  await chat(page, 'I should really redo my CV some day')
  await expect(row(page, 'Still open: Redo my CV')).toBeVisible()
  await say(page, 'That’s done')
  await expect(row(page, 'One thing no longer open')).toBeVisible()
  await expect(page.locator('.reply').getByText('Redo my CV')).toHaveCount(0)
  await undo(page, 'One thing no longer open').click()
  await expect(row(page, 'Still open: Redo my CV')).toBeVisible()
  await expect(row(page, 'One thing no longer open')).toHaveCount(0)
})

test('Undo takes the row away at once, and the note with it; the focus stays in the turn', async ({ page }) => {
  let answer = () => {}
  const held = new Promise<void>((resolve) => (answer = resolve))
  await page.route('**/unnote', async (route) => {
    await held
    await route.continue()
  })
  await chat(page)
  await undo(page).focus()
  await page.keyboard.press('Enter')
  await expect(row(page)).toHaveCount(0)
  await expect(button(page, 'Copy answer')).toBeFocused()
  const about = await aboutMe(page)
  await expect(about.getByRole('article')).toHaveCount(2)
  answer()
  await expect(about.getByRole('article')).toHaveCount(0)
  await page.reload()
  await expect(button(page, 'Copy answer')).toBeVisible()
  await expect(row(page)).toHaveCount(0)
})

test('an Undo that failed brings the row back with a line, and can be pressed again', async ({ page }) => {
  await page.route('**/unnote', (route) => route.fulfill({ status: 500 }), { times: 1 })
  await chat(page)
  await undo(page).click()
  await expect(page.getByRole('alert')).toHaveText('Couldn’t undo that. Try again.')
  await expect(row(page)).toBeVisible()
  await undo(page).click()
  await expect(row(page)).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
})

for (const motion of ['no-preference', 'reduce'] as const) {
  test(`a new row fades in and moves nothing else; read back it is just there (motion: ${motion})`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: motion })
    await page.addInitScript(() => {
      const seen: string[] = []
      Object.assign(window, { seen })
      new MutationObserver((changes) => {
        for (const node of changes.flatMap((change) => [...change.addedNodes])) {
          const undo = node instanceof Element && node.querySelector('[aria-label^="Undo"]')
          const row = undo && undo.closest('.reply-control')
          if (!row) continue
          void row.getBoundingClientRect()
          seen.push(row.getAnimations().map((each) => (each as CSSTransition).transitionProperty).join() || 'still')
        }
      }).observe(document, { childList: true, subtree: true })
    })
    const seen = () => page.evaluate(() => (window as unknown as { seen: string[] }).seen)
    await chat(page)
    await expect(row(page)).toBeVisible()
    expect(await seen()).toEqual([motion === 'reduce' ? 'still' : 'opacity'])
    await page.reload()
    await expect(row(page)).toBeVisible()
    expect(await seen()).toEqual(['still'])
  })
}

test('a screen reader is told once, politely, and of no row that was there', async ({ page }) => {
  await chat(page)
  await expect(told(page)).toHaveCount(1)
  await say(page, 'I got the job as an illustrator')
  await expect(told(page, 'Noted: Got the job as an illustrator')).toHaveCount(1)
  await expect(told(page)).toHaveCount(0)
  await page.reload()
  await expect(row(page)).toBeVisible()
  await expect(page.locator('[aria-live="polite"]', { hasText: 'Noted' })).toHaveCount(0)
})

test('where answers are spoken, the row is not', async ({ page }) => {
  await voiceOn(page)
  await page.request.put('/v0/settings', { data: { spoken_replies: 'always' } })
  const spoken: string[] = []
  page.on('request', (request) => { if (/\/speech(\?|$)/.test(request.url())) spoken.push(request.url()) })
  await chat(page)
  await expect(row(page)).toBeVisible()
  await page.waitForTimeout(1000)
  expect(spoken).toHaveLength(1)
})

test('at its end the chat stays there when a row comes', async ({ page }) => {
  await page.setViewportSize({ width: 1180, height: 420 })
  await chat(page, 'What changed in the travel policy?')
  await say(page, WANTS)
  await expect(row(page)).toBeInViewport()
  await expect.poll(() => scroller(page).evaluate((box) => box.scrollHeight - box.scrollTop - box.clientHeight)).toBeLessThan(2)
})

// WebKit, which the Mac app is drawn by, does not hold the text in sight by itself.
for (const anchored of [true, false]) {
  test(`what is being read stays where it is when a row comes above it (${anchored ? 'the browser' : 'the page'} holds it)`, async ({ page }) => {
    await page.setViewportSize({ width: 1180, height: 300 })
    if (!anchored) {
      await page.addInitScript(() => {
        CSS.supports = () => false
        addEventListener('DOMContentLoaded', () => {
          document.head.append(Object.assign(document.createElement('style'), { textContent: '* { overflow-anchor: none }' }))
        })
      })
    }
    // The notes of the first message come only once the answer after it is there.
    let through = false
    await reads(page, (thread) => {
      thread.noting = !through
      if (!through) for (const turn of thread.turns) turn.noted = null
    })
    await chat(page)
    await say(page, 'What changed in the travel policy?')
    const reading = page.locator('.answer').last()
    await scroller(page).evaluate((box) => {
      const second = box.querySelectorAll('.turn')[1]
      box.scrollTop += second.getBoundingClientRect().top - box.getBoundingClientRect().top + 20
    })
    await page.waitForTimeout(300)
    const before = (await reading.boundingBox())!.y
    const height = await scroller(page).evaluate((box) => box.scrollHeight)
    through = true
    await expect(row(page)).toBeAttached()
    expect(await scroller(page).evaluate((box) => box.scrollHeight)).toBeGreaterThan(height)
    expect(Math.abs((await reading.boundingBox())!.y - before)).toBeLessThan(1)
  })
}

test('while a chat is being noted it is read every second and a half, and not after', async ({ page }) => {
  const times: number[] = []
  await reads(page, (thread) => { thread.noting = times.push(Date.now()) < 6 })
  const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
  await page.goto('/c/' + id)
  await expect.poll(() => times.length, { timeout: 15_000 }).toBe(6)
  const gaps = times.slice(2).map((time, at) => time - times[at + 1])
  for (const gap of gaps) expect(gap).toBeGreaterThan(1300)
  expect(gaps.reduce((sum, gap) => sum + gap) / gaps.length).toBeLessThan(2100)
  await page.waitForTimeout(2500)
  expect(times).toHaveLength(6)
})

test('the greeting on Today follows a name told in a chat left before it was noted, and its Undo', async ({ page }) => {
  let through = false
  await reads(page, (thread) => { thread.noting = !through })
  await page.route('**/v0/day?*', async (route) => {
    const json = await (await route.fetch()).json()
    if (!through) json.morning.name = 'Mira'
    return route.fulfill({ json })
  })
  await chat(page, 'Call me June')
  const chats = page.getByRole('navigation', { name: 'Conversations' })
  await chats.getByRole('link', { name: 'Today', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Good morning, Mira.' })).toBeVisible()
  through = true
  await expect(page.getByRole('heading', { name: 'Good morning, June.' })).toBeVisible()
  await chats.getByRole('link', { name: /^Call me June/ }).click()
  const about = await aboutMe(page)
  await expect(about.getByLabel('Preferred name')).toHaveValue('June')
  await page.keyboard.press('Escape')
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await undo(page, 'Noted: You go by June').click()
  await expect(row(page, 'Noted: You go by June')).toHaveCount(0)
  await chats.getByRole('link', { name: 'Today', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Good morning, Mira.' })).toBeVisible()
})

test('the first meeting shows no row beside its paper; on a later visit its chat shows them, with their Undo', async ({ page }) => {
  await page.request.post('/__reset')
  await page.goto('/today')
  await button(page, 'Type').click()
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await say(page, 'June')
  await say(page, 'I want to move into design')
  const paper = page.getByRole('complementary', { name: 'About you' })
  await expect(paper.locator('[data-line]')).toHaveCount(2)
  await say(page, 'Good night')
  await expect.poll(async () => (await (await page.request.get('/v0/meeting')).json()).state).toBe('done')
  await expect(page.getByRole('button', { name: /^Undo/ })).toHaveCount(0)
  await page.reload()
  await expect(row(page, 'Noted: You go by June')).toBeVisible()
  await undo(page, 'Noted: Wants to move into design').click()
  await expect(row(page, 'Noted: Wants to move into design')).toHaveCount(0)
  await expect(row(page, 'Noted: You go by June')).toBeVisible()
})

test('About me shows the day each note was told', async ({ page }) => {
  const day = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString()
  const note = { kind: 'also', source: '', state: 'saved', revision: 1, spaces: [] }
  await page.route('**/v0/owner', (route) => route.fulfill({ json: { notes: [
    { ...note, id: 'a', text: 'Got the job', observed_at: day(0) },
    { ...note, id: 'b', text: 'Runs in the morning', observed_at: day(1) },
    { ...note, id: 'c', text: 'Makes short films', observed_at: '2024-11-14T12:00:00+00:00' },
  ] } }))
  await page.goto('/today')
  const about = await aboutMe(page)
  await expect(about.locator('time')).toHaveText(['Today', 'Yesterday', 'Nov 14, 2024'])
})
