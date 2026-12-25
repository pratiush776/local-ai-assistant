import { join } from 'node:path'
import type { Page, Request } from '@playwright/test'
import { sse } from '../tests/helpers'
import { expect, test } from './fixtures'

// Knowledge in the island: everything Splash keeps about the person (people, memories,
// files), all on one tab and each kind on its own, an item opened, a memory corrected or erased, a file added. Against the
// stand-in (mock/server.mjs), which starts each test afresh: 40 memories (one from a chat
// that was deleted), 5 people, 5 files (two being read), and three spaces (their tab:
// e2e/spaces.spec.ts). Opening, searching, following a link and going back send
// nothing; a correction, an erase and a file added are the changes, sent by hand.

const WIDTHS = [320, 390, 720, 864, 1024, 1440, 1920]
const HEIGHT = 900

const DENTIST = 'Your dentist is Dr. Okoye at Harbor Dental.'
const DEPOSIT = 'Mark agreed to return the deposit within 21 days of moving out.'

/** A new, empty chat, opened. Returns its id. */
async function openNewChat(page: Page): Promise<string> {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  await expect(page.getByLabel('Message Splash')).toBeVisible()
  return id
}

/** Sends `text` from the keyboard and waits for the answer. */
async function say(page: Page, text: string, answer: string | RegExp) {
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type(text)
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText(answer)).toBeVisible()
}

const app = (page: Page) => page.getByRole('region', { name: 'Knowledge' })
const box = (page: Page) => app(page).getByLabel('Search people, memories and files')
/** The trail over an item opened, its steps that go back (in sight), and the last of them: one step back. */
const trail = (page: Page) => app(page).getByRole('navigation', { name: 'Where you are' })
const steps = (page: Page) => trail(page).getByRole('button')
const up = (page: Page) => steps(page).last()
const heading = (page: Page) => page.locator('#item-heading')
const scroller = (page: Page) => page.locator('.island-scroll').first()
const rows = (page: Page) => page.locator('.island-scroll [data-row]')
/** The tabs over the list, one of them by its name, and the one chosen. */
const tabs = (page: Page) => app(page).getByRole('group', { name: 'Lists' })
const tab = (page: Page, name: string) => tabs(page).getByRole('button', { name, exact: true })
const chosenTab = (page: Page) => tabs(page).locator('[aria-pressed="true"]')
/** A row of the list, by the start of its title. */
const row = (page: Page, title: string) =>
  app(page).locator('[data-row] > button').filter({ hasText: title })

/** Waits for the island's morph to end, open. */
async function grown(page: Page) {
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations({ subtree: true })
      .every((animation) => !(animation instanceof CSSTransition) || animation.playState !== 'running'),
  )
}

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

/**
 * Waits for the island to fit what it holds: its height set from its content (a change of
 * the content eases it there), that easing begun and ended, the fonts in.
 */
async function fitted(page: Page) {
  await page.waitForFunction(() => {
    const island = document.querySelector<HTMLElement>('.island')
    const content = document.querySelector<HTMLElement>('.island-content')
    return !!island && !!content && island.style.getPropertyValue('--island-h') === `${content.offsetHeight}px`
  })
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))))
  await still(page)
}

/** Knowledge from the Apps menu: of the docked panel, or of the chats sheet where it is not docked. */
async function openKnowledge(page: Page) {
  const sheet = page.getByRole('button', { name: 'Chats', exact: true })
  if (await sheet.isVisible()) {
    await sheet.click()
    await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: 'Apps', exact: true }).click()
  } else {
    await page.getByRole('button', { name: 'Apps', exact: true }).click()
  }
  await page.getByRole('menuitem', { name: 'Knowledge' }).click()
  await grown(page)
  await expect(rows(page)).toHaveCount(25)
}

/** Searches for `words`, typed, and waits for the list that answers. */
async function search(page: Page, words: string) {
  await box(page).fill(words)
  await expect(chosenTab(page)).toHaveCount(0)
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

/** What scrolls sideways: the page itself, or any box but a table's or a code block's. */
async function sidewaysScrollers(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const found: string[] = []
    const root = document.documentElement
    if (root.scrollWidth > root.clientWidth) found.push(`the page: ${root.scrollWidth} > ${root.clientWidth}`)
    for (const el of document.querySelectorAll<HTMLElement>('body *')) {
      if (el.closest('.table-box, pre')) continue
      const overflow = getComputedStyle(el).overflowX
      if (overflow !== 'auto' && overflow !== 'scroll') continue
      if (el.scrollWidth > el.clientWidth) {
        found.push(`${el.tagName.toLowerCase()}.${el.className}: ${el.scrollWidth} > ${el.clientWidth}`)
      }
    }
    return found
  })
}

test('on Today Knowledge opens from Apps on All; a search answers as typing pauses, the box keeps the focus; emptied, All is back; nothing is sent', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  const sent = writesSent(page)
  await openKnowledge(page)
  await expect(chosenTab(page)).toHaveText('All')
  // Newest first: the two files being read, the one of unknown size with no progress line.
  await expect(rows(page).nth(0)).toContainText('Bayline Movers quote.pdf')
  await expect(rows(page).nth(1)).toContainText('Tenancy deposit guide.pdf')
  await expect(rows(page).nth(0).locator('[style*="scale"]')).toHaveCount(0)
  await expect(rows(page).nth(1).locator('[style*="scale"]')).toHaveCount(1)

  await box(page).click()
  await page.keyboard.type('mark', { delay: 40 })
  await expect(rows(page)).toHaveCount(2)
  await expect(row(page, 'Mark Ostrow')).toBeVisible()
  await expect(row(page, DEPOSIT)).toContainText('From a chat that was deleted')
  await expect(box(page)).toBeFocused()

  await page.keyboard.type('zzzz')
  await expect(app(page).getByText('Nothing matches.')).toBeVisible()
  await expect(box(page)).toBeFocused()
  await box(page).fill('')
  await expect(chosenTab(page)).toHaveText('All')
  await expect(rows(page)).toHaveCount(25)
  await expect(box(page)).toBeFocused()

  // The list goes on as it scrolls, to its 50 items.
  await scroller(page).evaluate((list) => list.scrollTo({ top: list.scrollHeight }))
  await expect(rows(page)).toHaveCount(50)

  await expect(page).toHaveURL('/today')
  expect(sent).toEqual([])
})

test('a person opened, a link followed to a memory, and back twice by the trail: each step named after where it goes, the focus where the person was, the list where it was scrolled', async ({ page }) => {
  await openNewChat(page)
  const sent = writesSent(page)
  await openKnowledge(page)

  // Scrolled down a little, then Mark opened by keyboard.
  await scroller(page).evaluate((list) => list.scrollTo({ top: 120 }))
  const top = await scroller(page).evaluate((list) => list.scrollTop)
  expect(top).toBeGreaterThan(0)
  await row(page, 'Mark Ostrow').focus()
  await page.keyboard.press('Enter')
  await expect(heading(page)).toHaveText('Mark Ostrow')
  await expect(heading(page)).toBeFocused()
  // On All, the trail is Knowledge and where the person is.
  await expect(steps(page)).toHaveText(['Knowledge'])
  await expect(trail(page).locator('[aria-current="page"]')).toHaveText('Mark Ostrow')
  await expect(app(page).getByRole('heading', { name: 'How to reach them' })).toBeVisible()
  await expect(app(page).getByText('mark@ostrowproperties.example')).toBeVisible()
  await expect(app(page).getByText('Waiting for your yes')).toBeVisible()

  await app(page).getByRole('button', { name: DEPOSIT }).click()
  await expect(heading(page)).toHaveText(DEPOSIT)
  await expect(heading(page)).toBeFocused()
  await expect(steps(page)).toHaveText(['Knowledge', 'Mark Ostrow'])
  await expect(app(page).getByText('From a chat that was deleted')).toBeVisible()
  await expect(app(page).getByRole('button', { name: /^Open the chat/ })).toHaveCount(0)

  await up(page).click()
  await expect(heading(page)).toHaveText('Mark Ostrow')
  await expect(page.locator('#knowledge-link-memory-memory-6')).toBeFocused()
  await up(page).click()
  await expect(chosenTab(page)).toHaveText('All')
  await expect(row(page, 'Mark Ostrow')).toBeFocused()
  expect(await scroller(page).evaluate((list) => list.scrollTop)).toBe(top)
  expect(sent).toEqual([])
})

test('each tab holds its own kind, newest first, by batches; a search is of every kind with no tab chosen, and emptied goes back to the tab it was made from; nothing is sent', async ({ page }) => {
  await openNewChat(page)
  const sent = writesSent(page)
  await openKnowledge(page)
  await expect(tabs(page).getByRole('button')).toHaveText(['All', 'Spaces', 'Memories', 'People', 'Files'])
  /** The kind each row says to a screen reader, in order. */
  const kinds = () => rows(page).evaluateAll((all) => all.map((each) => each.querySelector('.sr-only')?.textContent ?? ''))

  await tab(page, 'People').click()
  await expect(chosenTab(page)).toHaveText('People')
  await expect(tab(page, 'People')).toBeFocused()
  await expect(rows(page)).toHaveCount(5)
  expect(new Set(await kinds())).toEqual(new Set(['Person: ']))
  await expect(rows(page).nth(0)).toContainText('Mark Ostrow')

  await tab(page, 'Files').click()
  await expect(chosenTab(page)).toHaveText('Files')
  await expect(rows(page).nth(0)).toContainText('Bayline Movers quote.pdf')
  await expect(rows(page)).toHaveCount(5)
  expect(new Set(await kinds())).toEqual(new Set(['File: ']))
  await expect(rows(page).nth(1)).toContainText('Tenancy deposit guide.pdf')

  await tab(page, 'Memories').click()
  await expect(chosenTab(page)).toHaveText('Memories')
  await expect(rows(page)).toHaveCount(25)
  expect(new Set(await kinds())).toEqual(new Set(['Memory: ']))
  await scroller(page).evaluate((list) => list.scrollTo({ top: list.scrollHeight }))
  await expect(rows(page)).toHaveCount(40)
  expect(new Set(await kinds())).toEqual(new Set(['Memory: ']))

  // From People, a search reads every kind, with no tab chosen; emptied, People is back.
  await tab(page, 'People').click()
  await expect(rows(page)).toHaveCount(5)
  await box(page).click()
  await page.keyboard.type('mark', { delay: 40 })
  await expect(rows(page)).toHaveCount(2)
  await expect(chosenTab(page)).toHaveCount(0)
  await expect(row(page, 'Mark Ostrow')).toBeVisible()
  await expect(row(page, DEPOSIT)).toBeVisible()
  await page.keyboard.type('zzzz')
  await expect(app(page).getByText('Nothing matches.')).toBeVisible()
  await box(page).fill('')
  await expect(chosenTab(page)).toHaveText('People')
  await expect(rows(page)).toHaveCount(5)
  await expect(box(page)).toBeFocused()

  await tab(page, 'All').click()
  await expect(chosenTab(page)).toHaveText('All')
  await expect(rows(page)).toHaveCount(25)
  expect(new Set(await kinds())).toEqual(new Set(['Memory: ', 'Person: ', 'File: ']))
  expect(sent).toEqual([])
})

test('an item opened from a tab, a link followed, and back twice: the trail names the tab, the list is that tab again, the focus on the row', async ({ page }) => {
  await openNewChat(page)
  await openKnowledge(page)
  await tab(page, 'People').click()
  await expect(rows(page)).toHaveCount(5)
  await row(page, 'Mark Ostrow').click()
  await expect(heading(page)).toHaveText('Mark Ostrow')
  await expect(steps(page)).toHaveText(['Knowledge', 'People'])
  await app(page).getByRole('button', { name: DEPOSIT }).click()
  await expect(heading(page)).toHaveText(DEPOSIT)
  await expect(steps(page)).toHaveText(['Knowledge', 'People', 'Mark Ostrow'])
  await up(page).click()
  await expect(heading(page)).toHaveText('Mark Ostrow')
  await up(page).click()
  await expect(chosenTab(page)).toHaveText('People')
  await expect(rows(page)).toHaveCount(5)
  await expect(row(page, 'Mark Ostrow')).toBeFocused()

  await tab(page, 'Files').click()
  await row(page, 'Lease 2026.pdf').click()
  await expect(heading(page)).toHaveText('Lease 2026.pdf')
  await up(page).click()
  await expect(chosenTab(page)).toHaveText('Files')
  await expect(row(page, 'Lease 2026.pdf')).toBeFocused()

  // Knowledge, the first step, is the All tab, from any depth.
  await row(page, 'Lease 2026.pdf').click()
  await app(page).getByRole('button', { name: /^The lease asks/ }).click()
  await expect(steps(page)).toHaveText(['Knowledge', 'Files', 'Lease 2026.pdf'])
  await steps(page).first().click()
  await expect(chosenTab(page)).toHaveText('All')
  await expect(rows(page)).toHaveCount(25)
})

test('a file opens with its first lines; "Read all" is its whole text on a screen of its own, and its original is saved as it was added', async ({ page }) => {
  await openNewChat(page)
  const sent = writesSent(page)
  await openKnowledge(page)
  await tab(page, 'Files').click()
  await row(page, 'Lease 2026.pdf').click()
  await expect(heading(page)).toHaveText('Lease 2026.pdf')
  const start = app(page).getByRole('heading', { name: 'In the file' })
  await expect(start).toBeVisible()
  await expect(app(page).getByText('Lease summary: 18 Alder Street, second floor')).toBeVisible()
  // The first lines alone: the last part of the lease is not in them.
  await expect(app(page).getByText(/Either side may end the lease/)).toHaveCount(0)

  const download = app(page).getByRole('link', { name: 'Download original' })
  await expect(download).toHaveAttribute('href', /\/v0\/apps\/knowledge\/items\/file-lease\/original$/)
  const [saved] = await Promise.all([page.waitForEvent('download'), download.click()])
  expect(saved.suggestedFilename()).toBe('Lease 2026.pdf')

  const readAll = app(page).getByRole('button', { name: 'Read all of Lease 2026.pdf' })
  await readAll.click()
  await expect(page.locator('#screen-heading')).toHaveText('Lease 2026.pdf')
  await expect(page.locator('#screen-heading')).toBeFocused()
  await expect(steps(page)).toHaveText(['Knowledge', 'Files', 'Lease 2026.pdf'])
  await expect(trail(page).locator('[aria-current="page"]')).toHaveText('Text')
  await expect(app(page).getByText(/Either side may end the lease/)).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(heading(page)).toHaveText('Lease 2026.pdf')
  await expect(readAll).toBeFocused()

  // A file still being read says so in its card, with no "Read all".
  await up(page).click()
  await row(page, 'Bayline Movers quote.pdf').click()
  await expect(heading(page)).toHaveText('Bayline Movers quote.pdf')
  await expect(app(page).getByText('Being read', { exact: true })).toBeVisible()
  await expect(app(page).getByRole('button', { name: /^Read all/ })).toHaveCount(0)
  expect(sent).toEqual([])
})

test("a file's text is asked for once while it is unchanged: not on focus, not on opening it again, not for Read all when the card holds it whole; a file with no words says so", async ({
  page,
}) => {
  await openNewChat(page)
  const asked: string[] = []
  page.on('request', (request: Request) => {
    const url = new URL(request.url())
    if (url.pathname.endsWith('/text')) asked.push(`${url.pathname.split('/').at(-2)}${url.search}`)
  })
  await openKnowledge(page)
  await tab(page, 'Files').click()
  await row(page, 'Lease 2026.pdf').click()
  await expect(app(page).getByText('Lease summary: 18 Alder Street, second floor')).toBeVisible()
  expect(asked).toEqual(['file-lease?limit=600'])

  // The window loses the focus and takes it back: nothing is asked again.
  // (The query library listens for it on the window.)
  await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')))
  await page.waitForTimeout(300)
  expect(asked).toEqual(['file-lease?limit=600'])
  const readAll = app(page).getByRole('button', { name: 'Read all of Lease 2026.pdf' })
  await readAll.click()
  await expect(app(page).getByText(/Either side may end the lease/)).toBeVisible()
  await page.keyboard.press('Escape')
  await readAll.click()
  await expect(app(page).getByText(/Either side may end the lease/)).toBeVisible()
  await page.keyboard.press('Escape')
  // Left and opened again: the text held is drawn, not asked for.
  await up(page).click()
  await row(page, 'Lease 2026.pdf').click()
  await expect(app(page).getByText('Lease summary: 18 Alder Street, second floor')).toBeVisible()
  expect(asked).toEqual(['file-lease?limit=600', 'file-lease'])

  // A short file: its card holds the whole of it, so "Read all" asks for nothing more.
  await up(page).click()
  await row(page, 'Garden plan.md').click()
  await expect(app(page).getByText('The words Splash read from Garden plan.md.')).toBeVisible()
  await app(page).getByRole('button', { name: 'Read all of Garden plan.md' }).click()
  await expect(trail(page).locator('[aria-current="page"]')).toHaveText('Text')
  await expect(app(page).getByText('The words Splash read from Garden plan.md.')).toBeVisible()
  expect(asked).toEqual(['file-lease?limit=600', 'file-lease', 'file-garden?limit=600'])

  // A file with no words in it (an image-only one): "No text in this file.", no "Read all".
  await page.route(
    (url) => url.pathname.endsWith('/file-10k/text'),
    (route) => route.fulfill({ json: { text: '', cut: false } }),
  )
  await page.keyboard.press('Escape')
  await up(page).click()
  await row(page, '10K plan.pdf').click()
  await expect(app(page).getByText('No text in this file.', { exact: true })).toBeVisible()
  await expect(app(page).getByRole('button', { name: /^Read all/ })).toHaveCount(0)
})

test("the list is laid out at the island's cap, nothing of it under the shown edge; an item opened, at the taller cap", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: HEIGHT })
  await openNewChat(page)
  await openKnowledge(page)
  await fitted(page)
  const measured = () =>
    page.locator('.island').evaluate((el: HTMLElement) => {
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
      const top = el.getBoundingClientRect().top
      const bottom = (selector: string) => el.querySelector(selector)!.getBoundingClientRect().bottom - top
      return {
        box: el.offsetHeight,
        shown: parseFloat(el.style.getPropertyValue('--island-h')),
        content: bottom('.island-content'),
        scroller: bottom('.island-scroll'),
        cap: Math.min(0.62 * innerHeight, innerHeight - 14 * rem),
        tall: Math.min(0.8 * innerHeight, innerHeight - 9 * rem),
      }
    })
  const list = await measured()
  expect(list.box).toBeCloseTo(list.cap, 0)
  expect(list.shown).toBeCloseTo(list.cap, 0)
  expect(list.content).toBeLessThanOrEqual(list.shown + 0.5)
  expect(list.scroller).toBeLessThanOrEqual(list.shown + 0.5)
  // Scrolled to its end, the last row is above the shown edge.
  await scroller(page).evaluate((el) => el.scrollTo(0, el.scrollHeight))
  const last = await rows(page).last().evaluate((el) => {
    const island = document.querySelector('.island')!.getBoundingClientRect().top
    return el.getBoundingClientRect().bottom - island
  })
  expect(last).toBeLessThanOrEqual(list.shown + 0.5)

  await rows(page).first().locator('button').click()
  await expect(heading(page)).toBeVisible()
  await fitted(page)
  const item = await measured()
  expect(item.box).toBeCloseTo(item.tall, 0)
  expect(item.content).toBeLessThanOrEqual(item.shown + 0.5)
})

test("a memory's chat opens from it; a file shows the memories from it", async ({ page }) => {
  await openNewChat(page)
  await openKnowledge(page)
  await search(page, 'lease 2026')
  await row(page, 'Lease 2026.pdf').click()
  await expect(heading(page)).toHaveText('Lease 2026.pdf')
  await expect(app(page).getByText(/^Added [^·]*$/)).toBeVisible()
  await app(page).getByRole('button', { name: /^The lease asks/ }).click()
  // Opened from a search: the trail's list step is the words searched.
  await expect(steps(page)).toHaveText(['Knowledge', 'lease 2026', 'Lease 2026.pdf'])
  await up(page).click()
  await up(page).click()

  await search(page, 'dentist is')
  await row(page, DENTIST).click()
  await expect(app(page).getByText(/^A chat on /)).toBeVisible()
  // The whole row goes to the chat, named by its title.
  await app(page).getByRole('button', { name: 'Open the chat Dentist appointment' }).click()
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(page.locator('main').getByText('Dentist appointment').first()).toBeVisible()
})

test('a memory corrected: each refusal says why under the field; made, its words change, and the chat says so', async ({ page }) => {
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await openKnowledge(page)
  await search(page, 'dentist is')
  await row(page, DENTIST).click()
  await expect(heading(page)).toBeFocused()

  await app(page).getByRole('button', { name: 'Correct' }).click()
  const field = app(page).getByLabel("The memory's words")
  await expect(field).toBeFocused()
  await expect(field).toHaveValue(DENTIST)
  const save = app(page).getByRole('button', { name: 'Save' })

  await field.fill('   ')
  await save.click()
  await expect(app(page).getByText('Write what Splash should remember.')).toBeVisible()
  await field.fill('x'.repeat(2001))
  await save.click()
  await expect(app(page).getByText('That is too long.')).toBeVisible()
  await field.fill("Priya's birthday is on March 3.")
  await save.click()
  await expect(app(page).getByText('Splash already remembers that.')).toBeVisible()
  await field.fill('Your dentist is unreachable today.')
  await save.click()
  await expect(app(page).getByText("Couldn't save that just now.")).toBeVisible()

  // Its own words: the field closes saying nothing. Cancel closes it too, the focus back on Correct.
  await field.fill(DENTIST)
  await save.click()
  await expect(field).toHaveCount(0)
  await expect(app(page).getByRole('button', { name: 'Correct' })).toBeFocused()
  await app(page).getByRole('button', { name: 'Correct' }).click()
  await app(page).getByRole('button', { name: 'Cancel' }).click()
  await expect(heading(page)).toHaveText(DENTIST)
  await expect(app(page).getByRole('button', { name: 'Correct' })).toBeFocused()

  // Changed meanwhile: the memory is read again, and says so.
  await app(page).getByRole('button', { name: 'Correct' }).click()
  await field.fill('Rewritten meanwhile.')
  await save.click()
  await expect(app(page).getByText('This memory just changed. Look at it again.')).toBeVisible()
  await expect(heading(page)).toHaveText(`${DENTIST} Splash wrote this again.`)

  await app(page).getByRole('button', { name: 'Correct' }).click()
  await field.fill('Your dentist is Dr. Okoye, at Harbor Dental on Pier Road.')
  await save.click()
  await expect(heading(page)).toHaveText('Your dentist is Dr. Okoye, at Harbor Dental on Pier Road.')
  await expect(page.locator('main').getByText('You corrected a memory.', { exact: true })).toBeVisible()
  await up(page).click()
  await expect(row(page, 'Your dentist is Dr. Okoye, at Harbor Dental on Pier Road.')).toBeVisible()
})

test('a memory erased: the confirm in the foot, Escape and Cancel keep it; Erase takes it out of the list, the chat says so, and after a reload it is still gone', async ({ page }) => {
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await openKnowledge(page)
  await search(page, 'dentist is')
  await row(page, DENTIST).click()

  const erase = app(page).getByRole('button', { name: 'Erase', exact: true })
  await erase.click()
  // In the foot: the question, Cancel, and Erase filled in the danger colour, which takes
  // the focus. The group holds the memory and what erasing does, for a screen reader.
  const confirm = app(page).getByRole('group', { name: 'Erase this memory?' })
  await expect(confirm).toBeVisible()
  await expect(confirm.getByRole('status')).toHaveText('Erase this memory?')
  await expect(confirm).toContainText(DENTIST)
  await expect(confirm).toContainText(
    'Splash will stop using it and will not learn it again from that chat. The chat itself stays.',
  )
  await expect(erase).toBeFocused()
  const cancel = confirm.getByRole('button', { name: 'Cancel', exact: true })

  // Escape keeps it, and the island stays open.
  await page.keyboard.press('Escape')
  await expect(confirm).toHaveCount(0)
  await expect(app(page)).toBeVisible()
  await expect(erase).toBeFocused()
  await erase.click()
  await cancel.click()
  await expect(confirm).toHaveCount(0)
  await expect(erase).toBeFocused()

  await erase.click()
  await confirm.getByRole('button', { name: 'Erase', exact: true }).click()
  await expect(heading(page)).toHaveCount(0)
  await expect(trail(page)).toHaveCount(0)
  await expect(app(page).getByText('Nothing matches.')).toBeVisible()
  await expect(page.locator('main').getByText('You erased a memory.', { exact: true })).toBeVisible()

  await page.reload()
  await expect(page.locator('main').getByText('You erased a memory.', { exact: true })).toBeVisible()
  await openKnowledge(page)
  await search(page, 'dentist')
  await expect(app(page).getByText('Dr. Amara Okoye')).toBeVisible()
  await expect(row(page, DENTIST)).toHaveCount(0)
})

test('a memory erased after a link was followed goes back to the item it was opened from, which no longer links it', async ({ page }) => {
  await openNewChat(page)
  await openKnowledge(page)
  await row(page, 'Mark Ostrow').click()
  await app(page).getByRole('button', { name: DEPOSIT }).click()
  await app(page).getByRole('button', { name: 'Erase', exact: true }).click()
  await app(page).getByRole('group', { name: 'Erase this memory?' }).getByRole('button', { name: 'Erase', exact: true }).click()
  await expect(heading(page)).toHaveText('Mark Ostrow')
  await expect(heading(page)).toBeFocused()
  await expect(steps(page)).toHaveText(['Knowledge'])
  await expect(app(page).getByText('Memories that mention them')).toHaveCount(0)
  await up(page).click()
  await expect(row(page, DEPOSIT)).toHaveCount(0)
})

const addButton = (page: Page) => app(page).getByRole('button', { name: 'Add a file' })
const islandLine = (page: Page) => app(page).locator('p[role="status"]')

/** Picks `file` in the system's file picker that "Add a file" opens. */
async function pick(page: Page, file: { name: string; mimeType: string; buffer: Buffer }) {
  const [chooser] = await Promise.all([page.waitForEvent('filechooser'), addButton(page).click()])
  expect(chooser.isMultiple()).toBe(false)
  await chooser.setFiles(file)
}

test('a file added: busy while it is sent, its row at the top read in stages to ready, said once; the chat says so', async ({ page }) => {
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await openKnowledge(page)
  // The answer held a moment, to see the control busy.
  let release = () => {}
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route('**/v0/apps/knowledge/files', async (route) => {
    await held
    await route.continue()
  })
  await expect(app(page).locator('input[type="file"]')).toHaveAttribute('accept', '.pdf,.md,.txt')
  await pick(page, { name: 'Boiler notes.md', mimeType: 'text/markdown', buffer: Buffer.from('# Boiler\nThe code is 4417.\n') })
  await expect(addButton(page)).toHaveAttribute('aria-busy', 'true')
  await expect(addButton(page)).toHaveAttribute('aria-disabled', 'true')
  // A second press while it is sent opens no picker.
  let chosen = 0
  page.on('filechooser', () => {
    chosen += 1
  })
  // Forced, since Playwright waits for a control marked disabled to be enabled.
  await addButton(page).click({ force: true })
  release()

  await expect(rows(page).nth(0)).toContainText('Boiler notes.md')
  await expect(rows(page).nth(0)).toContainText(/stage \d of 4/)
  await expect(addButton(page)).not.toHaveAttribute('aria-busy', 'true')
  await expect(page.locator('main').getByText('You added a file.', { exact: true })).toBeVisible()
  await expect(rows(page).nth(0)).toContainText('Indexing it, stage 3 of 4', { timeout: 8_000 })
  await expect(rows(page).nth(0).locator('[style*="scale"]')).toHaveCount(1)
  await expect(rows(page).nth(0)).toContainText(/Added /, { timeout: 10_000 })
  await expect(app(page).locator('div[aria-live="polite"].sr-only')).toHaveText('Boiler notes.md is ready.')
  expect(chosen).toBe(0)

  await row(page, 'Boiler notes.md').click()
  await expect(app(page).getByText(/^Added [^·]*$/)).toBeVisible()
})

test('a file added from a search shows All, where it is at the top; a file that can not be read is said so', async ({ page }) => {
  await openNewChat(page)
  await openKnowledge(page)
  await search(page, 'lease')
  await pick(page, { name: 'unreadable scan.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4 scan') })
  await expect(chosenTab(page)).toHaveText('All')
  await expect(box(page)).toHaveValue('')
  await expect(rows(page).nth(0)).toContainText('unreadable scan.pdf')
  await expect(app(page).locator('div[aria-live="polite"].sr-only')).toHaveText('unreadable scan.pdf could not be read.', {
    timeout: 8_000,
  })
})

test('a file added from People shows All, and from Files stays on Files: the file at the top of either', async ({ page }) => {
  await openNewChat(page)
  await openKnowledge(page)
  await tab(page, 'People').click()
  await expect(rows(page)).toHaveCount(5)
  await pick(page, { name: 'Boiler notes.md', mimeType: 'text/markdown', buffer: Buffer.from('# Boiler\n') })
  await expect(chosenTab(page)).toHaveText('All')
  await expect(rows(page).nth(0)).toContainText('Boiler notes.md')

  await tab(page, 'Files').click()
  await expect(rows(page)).toHaveCount(6)
  await pick(page, { name: 'Meter readings.txt', mimeType: 'text/plain', buffer: Buffer.from('Gas 01234\n') })
  await expect(rows(page)).toHaveCount(7)
  await expect(chosenTab(page)).toHaveText('Files')
  await expect(rows(page).nth(0)).toContainText('Meter readings.txt')
})

test('a file refused says why in the island, and adds no row', async ({ page }) => {
  await openNewChat(page)
  await openKnowledge(page)
  const refusals: [string, string][] = [
    ['photo.jpg', "Splash can't read that kind of file."],
    ['Lease 2026.pdf', 'That file is already here.'],
    ['empty.txt', 'That file is empty.'],
    ['unreachable.md', "Couldn't add that file."],
  ]
  for (const [name, line] of refusals) {
    await pick(page, { name, mimeType: 'application/octet-stream', buffer: Buffer.from(name === 'empty.txt' ? '' : 'words') })
    await expect(islandLine(page)).toHaveText(line)
  }
  await expect(rows(page).nth(0)).toContainText('Bayline Movers quote.pdf')
  await expect(app(page).getByText('You added a file.')).toHaveCount(0)
})

test('where the island is narrow "Add a file" is its icon alone, still named, and the row keeps to the width', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await openNewChat(page)
  await openKnowledge(page)
  await expect(addButton(page)).toBeVisible()
  const size = await addButton(page).boundingBox()
  expect(size!.width).toBeLessThan(56)
  expect(await sidewaysScrollers(page)).toEqual([])
  await page.setViewportSize({ width: 1024, height: 900 })
  await expect(addButton(page)).toContainText('Add a file')
})

test('the five tabs and the search row fit the island on one line at the half-screen and narrowest widths, with no sideways scroll', async ({ page }) => {
  for (const width of [320, 390, 720]) {
    await page.setViewportSize({ width, height: HEIGHT })
    await openNewChat(page)
    await openKnowledge(page)
    await fitted(page)
    const strip = await tabs(page).evaluate((group) => {
      const box = group.getBoundingClientRect()
      const tops = [...group.querySelectorAll('button')].map((button) => {
        const each = button.getBoundingClientRect()
        return { top: Math.round(each.top), inside: each.left >= box.left && each.right <= box.right }
      })
      return { overflow: group.scrollWidth - group.clientWidth, tops }
    })
    expect(strip.overflow, `the tabs at ${width}`).toBeLessThanOrEqual(0)
    expect(strip.tops.every((each) => each.inside), `each tab in sight at ${width}`).toBe(true)
    expect(new Set(strip.tops.map((each) => each.top)).size, `one line at ${width}`).toBe(1)
    const island = await app(page).boundingBox()
    const search = await box(page).boundingBox()
    const add = await addButton(page).boundingBox()
    expect(search!.x).toBeGreaterThanOrEqual(island!.x)
    expect(add!.x + add!.width).toBeLessThanOrEqual(island!.x + island!.width)
    expect(await sidewaysScrollers(page), `at ${width}`).toEqual([])
  }
})

test('Knowledge fits every width in both themes, the list, a person, a memory and the erase confirm; screenshots at 720 and 1440', async ({ page }) => {
  test.setTimeout(180_000)
  const screens = join(test.info().project.outputDir, 'screens')
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: HEIGHT })
      await page.goto('/')
      await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
      await openKnowledge(page)
      const shots: [string, () => Promise<void>][] = [
        ['front', async () => {}],
        [
          'person',
          async () => {
            await search(page, 'Theo')
            await row(page, 'Theo Vandenberghe').click()
            await expect(heading(page)).toHaveText('Theo Vandenberghe')
          },
        ],
        [
          'mark',
          async () => {
            await up(page).click()
            await search(page, 'Mark Ostrow')
            await row(page, 'Mark Ostrow').click()
            await expect(heading(page)).toHaveText('Mark Ostrow')
          },
        ],
        [
          'memory',
          async () => {
            await app(page).getByRole('button', { name: DEPOSIT }).click()
            await expect(heading(page)).toHaveText(DEPOSIT)
          },
        ],
        [
          'erase',
          async () => {
            await app(page).getByRole('button', { name: 'Erase', exact: true }).click()
            await expect(app(page).getByRole('group', { name: 'Erase this memory?' })).toBeVisible()
          },
        ],
      ]
      for (const [name, reach] of shots) {
        await reach()
        await fitted(page)
        expect(await sidewaysScrollers(page), `${name} at ${width}, ${scheme}`).toEqual([])
        if (width === 720 || width === 1440) {
          await page.screenshot({ path: join(screens, `knowledge-${name}-${width}-${scheme}.png`) })
        }
      }
    }
  }
})

test('forgetting a memory shows its current text for approval only', async ({ page }) => {
  const ref = { kind: 'memory', id: 'memory-3' }
  const decision = {
    request_id: 'forget', kind: 'memory', title: 'Forget this memory?', action: 'Forget memory',
    rows: [{ label: 'Memory', value: 'Selected in Knowledge', was: null }],
    note: 'The original chat stays. This can’t be undone.', warning: null, needs_press: true,
    refs: [ref], replaces: null,
    done: 'Memory forgotten', not_done: 'Memory kept', failed: 'Memory wasn’t removed',
  }
  const part = { type: 'decision', decision, outcome: 'waiting', undo: null }
  const request = '**/v0/threads/forget'
  await page.route(request, route => route.fulfill({ json: {
    thread_id: 'forget', title: 'Forget', running: false, naming: false, memory: 'pending', deleting: false,
    created_at: new Date().toISOString(), stats: { context_tokens: 100, window_tokens: 16384, turns: 1, summaries: 0 },
    turns: [{ turn_id: 'one', user: 'Forget this', user_attachments: [], parts: [part],
      reply_attachments: [], jobs: [], steps: [], stopped: null }],
  } }))
  const words = 'Practices piano after work.'
  let reads = 0
  await page.route('**/v0/apps/knowledge/items/memory-3', route => {
    reads++
    if (reads === 1) return route.fulfill({ status: 404, json: {} })
    return route.fulfill({ json: { ref, title: words, kind: 'memory', subtitle: null, sections: [], actions: [] } })
  })
  await page.route(request + '/decisions/forget', route => {
    expect(route.request().postDataJSON().answer).toEqual('yes')
    part.outcome = 'done'
    return route.fulfill({ contentType: 'text/event-stream', body:
      sse(1, 'outcome', { request_id: 'forget', outcome: 'done' }) + sse(2, 'done', { stopped: null }) })
  })
  await page.goto('/c/forget')
  await expect(page.getByRole('button', { name: 'Forget memory', exact: true })).toBeDisabled()
  await page.getByRole('button', { name: 'Try again', exact: true }).click()
  await expect(page.getByText(words)).toBeVisible()
  await page.getByRole('button', { name: 'Forget memory', exact: true }).click()
  await expect(page.getByText('Memory forgotten')).toBeVisible()
  await expect(page.getByText(words)).toHaveCount(0)
  await page.reload()
  await expect(page.getByText('Memory forgotten')).toBeVisible()
  expect(reads).toBe(2)
})
