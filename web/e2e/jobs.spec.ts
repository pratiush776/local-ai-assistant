import { join } from 'node:path'
import type { Locator, Page, Request } from '@playwright/test'
import { expect, test } from './fixtures'

// A picture made in the background, against the stand-in backend (mock/server.mjs): a
// message that starts with "draw" has Splash say a sentence of its own and ask to make one,
// and a yes sets it to be made, with no words more. The job
// waits 2.5 s, works through 9 steps of 0.7 s, and is done with a square picture; "hold"
// stops it once 4 steps are finished (its line says "Step 5 of 9"), "fail" fails it as its
// third step ends. Each chat has its own line of jobs.

const WIDTHS = [720, 320, 390, 864, 1024, 1440, 1920]
const HEIGHT = 900
/** What Splash says as it asks for the picture, before its card. */
const ASKED = "Sure, I'll draw that for you."
const FAILED = "I couldn't draw that picture: the picture engine stopped before the picture was finished."

const main = (page: Page) => page.getByRole('main')
const tiles = (page: Page) => main(page).getByRole('group', { name: 'A picture being made' })
/** What a screen reader is told of the chat's jobs. */
const said = (page: Page) => main(page).locator('p[role="status"]')
/** A line drawn in the chat (not its copy in a screen reader's status). */
// Case-sensitive: what Splash says under the line repeats its sentence in lower case.
const line = (page: Page, words: string) =>
  main(page)
    .getByText(new RegExp(words.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
    .and(main(page).locator(':not([role="status"])'))

const isJobRead = (request: Request) =>
  request.method() === 'GET' && /\/v0\/jobs\/[^/]+$/.test(new URL(request.url()).pathname)

/** Counts the page's reads of jobs from now on. */
function countJobReads(page: Page): { count: () => number } {
  let count = 0
  page.on('request', (request) => {
    if (isJobRead(request)) count += 1
  })
  return { count: () => count }
}

/** Asks for a picture on the new-chat screen, says yes, and waits for its line; the chat's address. */
async function askForPicture(page: Page, words: string): Promise<string> {
  await page.goto('/')
  await send(page, words)
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await makePicture(page)
  await expect(main(page).getByRole('group', { name: /^A picture/ }).last()).toBeVisible({ timeout: 15_000 })
  return page.url()
}

/** The tops of `boxes`, in the order given, each below the one before it. */
async function inOrder(...boxes: Locator[]) {
  const tops = await Promise.all(boxes.map(async (box) => (await box.boundingBox())!.y))
  for (let i = 1; i < tops.length; i++) expect(tops[i], `box ${i} under box ${i - 1}`).toBeGreaterThan(tops[i - 1])
}

/** Says yes to the picture asked about, and waits for its turn to end. */
async function makePicture(page: Page) {
  await main(page).getByRole('button', { name: 'Make picture' }).click()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
}

/** Sends a message in the chat on screen and waits for its turn to end. */
async function send(page: Page, words: string) {
  const field = page.getByLabel('Message Splash')
  await field.fill(words)
  await field.press('Enter')
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
}

/** The step a tile shows ("Step 5 of 9" is 5), or 0 when it shows none. */
async function stepOf(tile: Locator): Promise<number> {
  const words = (await tile.textContent()) ?? ''
  return Number(/Step (\d+) of 9/.exec(words)?.[1] ?? 0)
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

/** Makes the page hidden (`hidden`) or visible again, as switching tabs does. */
async function setHidden(page: Page, hidden: boolean) {
  await page.evaluate((hidden) => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => (hidden ? 'hidden' : 'visible') })
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden })
    document.dispatchEvent(new Event('visibilitychange'))
  }, hidden)
}

const quiet = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

test('a picture asked for: Splash’s words, then its line, which steps on, then the picture under it, then Splash’s sentence; nothing above it moves in its turn', async ({
  page,
}) => {
  test.setTimeout(60_000)
  // The chat is read again once the job is done: held back a moment here, so the picture is
  // first drawn from the job and then from the chat's own attachments.
  let jobDone = false
  let threadReadsAfterDone = 0
  await page.route(/\/v0\/jobs\/[^/]+$/, async (route) => {
    const response = await route.fetch()
    if (response.ok() && (await response.json()).state === 'done') jobDone = true
    await route.fulfill({ response })
  })
  await page.route(/\/v0\/threads\/[^/]+$/, async (route) => {
    if (route.request().method() === 'GET' && jobDone) {
      threadReadsAfterDone += 1
      await quiet(1500)
    }
    await route.continue()
  })

  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.fill('Draw a red fox asleep in the snow')
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  await main(page).getByRole('button', { name: 'Make picture' }).click()
  // The picture's line comes in place of its card's receipt, under what Splash said as it
  // asked: what it is, its size and quality, never its prompt, which it opens to. It waits
  // its turn. Nothing is said after the yes.
  const reply = main(page).getByText(ASKED, { exact: true })
  const tile = tiles(page)
  await expect(tile).toBeVisible({ timeout: 15_000 })
  await expect(reply).toBeVisible()
  await expect(tile).toContainText('Drawing a picture · Medium · Normal')
  await expect(tile).toContainText('Your picture is next')
  await expect(main(page).getByText('Picture started')).toHaveCount(0)
  const opens = tile.getByRole('button', { name: /^Drawing a picture/ })
  await expect(tile.getByText('A red fox asleep in the snow')).toBeHidden()
  await opens.click()
  await expect(opens).toHaveAttribute('aria-expanded', 'true')
  await expect(tile.getByText('A red fox asleep in the snow')).toBeVisible()
  await opens.click()
  await expect(tile.getByRole('button', { name: 'Cancel' })).toBeEnabled()
  // The line says the start: nothing more is said yet.
  await expect(said(page)).toHaveText('')
  await inOrder(reply, tile)
  // Where Splash's words sit in their turn (the chat may scroll as the picture comes).
  const turn = main(page).locator('.turn').last()
  const inTurn = async () => (await reply.boundingBox())!.y - (await turn.boundingBox())!.y
  const replyAt = await inTurn()

  // The turn ends and the recorded answer takes the live one's place: the tile does not rise in again.
  await page.evaluate(() => {
    ;(window as unknown as { risen: number }).risen = 0
    document.addEventListener('transitionrun', (event) => {
      const target = event.target as HTMLElement
      if (target.matches('[aria-label="A picture being made"]')) (window as unknown as { risen: number }).risen += 1
    })
  })
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  await quiet(400)
  expect(await page.evaluate(() => (window as unknown as { risen: number }).risen)).toBe(0)

  // It works, step by step, and foretells no time.
  await expect(tile).toContainText(/Step \d of 9/, { timeout: 10_000 })
  await expect(tile).not.toContainText(/left|second|minute|about/)
  await expect(said(page)).toHaveText('Making your picture.')
  const first = await stepOf(tile)
  await expect.poll(() => stepOf(tile), { timeout: 10_000 }).toBeGreaterThan(first)
  // A step is not said.
  await expect(said(page)).toHaveText('Making your picture.')

  // Done: the picture is under its line, from the job, square; its line says so, with no
  // progress and no Cancel. Splash's own words stay where they were: nothing above the
  // picture moved.
  const thumbnail = main(page).getByRole('button', { name: 'Picture 1 of 1' })
  await expect(thumbnail).toBeVisible({ timeout: 15_000 })
  await expect(tile).toHaveCount(0)
  const ready = main(page).getByRole('group', { name: 'A picture' })
  await expect(ready).toContainText('Picture ready · Medium · Normal')
  await expect(ready.getByRole('button', { name: 'Cancel' })).toHaveCount(0)
  await expect(reply).toBeVisible()
  expect(await inTurn()).toBe(replyAt)
  await expect(said(page)).toHaveText('Your picture is ready.')
  // What Splash says of it is shown too, under the picture, once (the status above is the
  // screen reader's alone): its words, its line, the picture, its sentence, in that order.
  const sentence = line(page, 'Your picture is ready.')
  await expect(sentence).toHaveCount(1)
  await expect(sentence).toBeVisible()
  await expect(ready.getByRole('button', { name: /^Picture ready/ })).toBeVisible()
  await inOrder(reply, ready.getByRole('button', { name: /^Picture ready/ }), thumbnail, sentence)
  const answer = main(page).locator('.turn').last().locator(':scope > div').last()
  const picture = thumbnail.locator('img')
  expect(threadReadsAfterDone).toBeLessThanOrEqual(1)
  const before = await answer.boundingBox()
  const square = await picture.boundingBox()
  expect(Math.abs(square!.width - square!.height)).toBeLessThan(1)
  await picture.evaluate((img) => img.setAttribute('data-first', ''))

  // The chat is read again, once; the same picture stays, in the same box.
  const reads = countJobReads(page)
  await expect.poll(() => threadReadsAfterDone, { timeout: 5000 }).toBe(1)
  await page.waitForResponse((response) => /\/v0\/threads\/[^/]+$/.test(response.url()) && response.request().method() === 'GET')
  await expect(picture).toHaveJSProperty('complete', true)
  await expect(picture).toHaveCSS('opacity', '1')
  await quiet(2500)
  await expect(picture).toHaveAttribute('data-first', '')
  expect(await answer.boundingBox()).toEqual(before)
  expect(threadReadsAfterDone).toBe(1)
  // Reads stop at the end.
  expect(reads.count()).toBe(0)
  expect(await picture.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(256)

  // It opens larger.
  await thumbnail.click()
  await expect(page.getByRole('dialog', { name: 'Picture 1 of 1' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)

  // Read back, it is in the same order, and drawn once: not with the answer's attachments too.
  await page.reload()
  await expect(thumbnail).toBeVisible()
  await expect(main(page).getByRole('img', { name: /^Picture \d of \d$/ })).toHaveCount(1)
  await inOrder(reply, ready.getByRole('button', { name: /^Picture ready/ }), thumbnail, sentence)
})

test('a made picture whose bytes do not come still shows its box', async ({ page }) => {
  await page.route(/\/v0\/threads\/[^/]+\/attachments\/[^/]+$/, (route) =>
    route.fulfill({ status: 500, json: { error: 'stand_in_failed' } }),
  )
  await askForPicture(page, 'Draw a kite over a beach')
  const picture = main(page).getByRole('img', { name: 'Picture 1 of 1' })
  await expect(picture).toBeVisible({ timeout: 15_000 })
  await expect(picture).toHaveCSS('opacity', '1')
})

test.describe('on a touch phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

  test('Cancel is at least 44 by 44', async ({ page }) => {
    await askForPicture(page, 'Draw a harbour at noon hold')
    const cancel = tiles(page).getByRole('button', { name: 'Cancel' })
    await expect(cancel).toBeVisible()
    const box = await cancel.boundingBox()
    expect(box!.width).toBeGreaterThanOrEqual(44)
    expect(box!.height).toBeGreaterThanOrEqual(44)
  })
})

test('a chat reloaded while its picture is made shows the tile, and it keeps going', async ({ page }) => {
  await askForPicture(page, 'Draw a sailing boat on a calm lake')
  await expect(tiles(page)).toContainText('Step', { timeout: 10_000 })
  await page.reload()
  const tile = tiles(page)
  await expect(tile).toContainText('Drawing a picture')
  await expect(tile).toContainText('Step')
  const step = await stepOf(tile)
  await expect.poll(() => stepOf(tile), { timeout: 10_000 }).toBeGreaterThan(step)
  await expect(main(page).getByRole('button', { name: 'Picture 1 of 1' })).toBeVisible({ timeout: 15_000 })
  await expect(tile).toHaveCount(0)
})

test('Cancel while it works: off while asked, then the tile says so and the reads stop', async ({ page }) => {
  await askForPicture(page, 'Draw a lighthouse in the fog hold')
  const tile = tiles(page)
  await expect(tile).toContainText('Step 5 of 9', { timeout: 10_000 })
  // The thin line is filled by the steps finished: 4 of 9, once its move there has ended.
  const fill = () => tile.locator('.h-1 > div').evaluate((el) => Number.parseFloat(getComputedStyle(el).scale))
  await expect.poll(fill).toBeCloseTo(4 / 9, 3)

  await page.route('**/v0/jobs/*/cancel', async (route) => {
    await quiet(600)
    await route.continue()
  })
  const cancel = tile.getByRole('button', { name: 'Cancel' })
  await cancel.click()
  await expect(cancel).toBeDisabled()
  await expect(line(page, 'Cancelled.')).toBeVisible()
  await expect(main(page).getByRole('group', { name: 'A picture' })).toContainText('Picture not drawn · Cancelled.')
  await expect(main(page).getByText(ASKED, { exact: true })).toBeVisible()
  await expect(tiles(page)).toHaveCount(0)
  const reads = countJobReads(page)
  await quiet(2500)
  expect(reads.count()).toBe(0)
  // Read back, it says the same.
  await page.reload()
  await expect(line(page, 'Cancelled.')).toBeVisible()
  await expect(main(page).getByRole('button', { name: 'Cancel', exact: true })).toHaveCount(0)
})

test("a picture that fails says why once, in Splash's sentence under its line, which says only that it was not drawn", async ({
  page,
}) => {
  await askForPicture(page, 'Draw a castle on a hill fail')
  const sentence = line(page, FAILED)
  await expect(sentence).toBeVisible({ timeout: 15_000 })
  const ended = main(page).getByRole('group', { name: 'A picture' })
  await expect(ended.getByRole('button', { name: 'Picture not drawn', exact: true })).toBeVisible()
  await expect(line(page, 'The picture engine stopped')).toHaveCount(0)
  await expect(tiles(page)).toHaveCount(0)
  await expect(main(page).getByRole('button', { name: 'Cancel' })).toHaveCount(0)
  await expect(sentence).toHaveCount(1)
  await inOrder(main(page).getByText(ASKED, { exact: true }), ended, sentence)
})

test('two pictures in one chat both show, the second waiting behind the first', async ({ page }) => {
  await askForPicture(page, 'Draw a fox in the snow hold')
  await expect(tiles(page)).toContainText('Step 5 of 9', { timeout: 10_000 })
  await send(page, 'Draw an owl on a branch')
  await makePicture(page)
  const [first, second] = [tiles(page).first(), tiles(page).nth(1)]
  await expect(tiles(page)).toHaveCount(2)
  await expect(second).toContainText('1 picture ahead of yours')
  await expect(first).toContainText('Step 5 of 9')
  // The first cancelled, the second goes on.
  await first.getByRole('button', { name: 'Cancel' }).click()
  await expect(line(page, 'Cancelled.')).toBeVisible()
  await expect(tiles(page)).toHaveCount(1)
  await expect(tiles(page)).toContainText('Your picture is next')
  await expect(tiles(page)).toContainText(/Step \d of 9/, { timeout: 10_000 })
})

test('reads stop while the chat is left or the page is hidden, and start again on return', async ({ page }) => {
  const address = await askForPicture(page, 'Draw a bridge at night hold')
  await expect(tiles(page)).toContainText('Step 5 of 9', { timeout: 10_000 })
  const reads = countJobReads(page)
  await quiet(2200)
  expect(reads.count()).toBeGreaterThanOrEqual(1)

  // Another chat.
  await page.getByRole('navigation', { name: 'Conversations' }).getByRole('link', { name: "Saturday's hike" }).click()
  await expect(page).not.toHaveURL(address)
  await quiet(300)
  const away = reads.count()
  await quiet(3000)
  expect(reads.count()).toBe(away)

  await page.goBack()
  await expect(page).toHaveURL(address)
  await expect(tiles(page)).toContainText('Step 5 of 9')
  await expect.poll(() => reads.count(), { timeout: 3000 }).toBeGreaterThan(away + 1)

  // The page hidden, as another tab is chosen.
  await setHidden(page, true)
  await quiet(300)
  const hidden = reads.count()
  await quiet(3000)
  expect(reads.count()).toBe(hidden)
  await setHidden(page, false)
  await expect.poll(() => reads.count(), { timeout: 3000 }).toBeGreaterThan(hidden + 1)
})

test('a read that fails keeps the tile as it was and is tried again; a job no longer known says so and is not', async ({
  page,
}) => {
  await askForPicture(page, 'Draw a garden in spring hold')
  const tile = tiles(page)
  await expect(tile).toContainText('Step 5 of 9', { timeout: 10_000 })

  let failing = 0
  await page.route(/\/v0\/jobs\/[^/]+$/, async (route) => {
    if (failing < 3) {
      failing += 1
      return route.fulfill({ status: 500, json: { error: 'stand_in_failed' } })
    }
    return route.continue()
  })
  await expect.poll(() => failing, { timeout: 6000 }).toBe(3)
  await expect(tile).toContainText('Step 5 of 9')
  const reads = countJobReads(page)
  await expect.poll(() => reads.count(), { timeout: 3000 }).toBeGreaterThanOrEqual(2)
  await expect(tile).toContainText('Step 5 of 9')

  await page.unrouteAll()
  await page.route(/\/v0\/jobs\/[^/]+$/, (route) => route.fulfill({ status: 404, json: { error: 'not_found' } }))
  await expect(line(page, 'The picture could not be found.')).toBeVisible({ timeout: 5000 })
  await expect(tiles(page)).toHaveCount(0)
  const after = countJobReads(page)
  await quiet(3000)
  expect(after.count()).toBe(0)
})

/** The chats of the four states the screenshots show: working on step 5, waiting behind another, failed, made. */
async function jobStates(page: Page): Promise<Record<string, string>> {
  const made = await askForPicture(page, 'Draw a sailing boat on a calm lake at dawn')
  await expect(main(page).getByRole('button', { name: 'Picture 1 of 1' })).toBeVisible({ timeout: 15_000 })
  const failed = await askForPicture(page, 'Draw a castle on a hill at sunrise fail')
  await expect(line(page, FAILED)).toBeVisible({ timeout: 15_000 })
  const working = await askForPicture(page, 'Draw a red fox curled up asleep in fresh snow at dusk, with soft light hold')
  await expect(tiles(page)).toContainText('Step 5 of 9', { timeout: 10_000 })
  const waiting = await askForPicture(page, 'Draw a lighthouse on a cliff in the fog hold')
  await expect(tiles(page)).toContainText('Step 5 of 9', { timeout: 10_000 })
  await send(page, 'Draw an owl on a branch under the moon')
  await makePicture(page)
  await expect(tiles(page).nth(1)).toContainText('1 picture ahead of yours')
  return { working, waiting, failed, made }
}

/** What each state's screen shows once it is drawn. */
async function drawn(page: Page, name: string) {
  if (name === 'working') await expect(tiles(page)).toContainText('Step 5 of 9')
  if (name === 'waiting') await expect(tiles(page).nth(1)).toContainText('1 picture ahead of yours')
  if (name === 'failed') await expect(line(page, FAILED)).toBeVisible()
  if (name === 'made') await expect(main(page).getByRole('img', { name: 'Picture 1 of 1' })).toHaveJSProperty('complete', true)
}

test('every state fits every width in both themes, with no sideways scroll; screenshots of them', async ({ page }) => {
  test.setTimeout(300_000)
  const states = await jobStates(page)
  const screens = join(test.info().project.outputDir, 'screens-jobs')
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: HEIGHT })
      for (const [name, address] of Object.entries(states)) {
        await page.goto(address)
        await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
        await drawn(page, name)
        expect(await sidewaysScrollers(page), `${name} at ${width}, ${scheme}`).toEqual([])
        await page.evaluate(async () => {
          await document.fonts.ready
          const fades = document
            .getAnimations()
            .filter((animation) => animation.effect?.getComputedTiming().iterations !== Infinity)
          await Promise.all(fades.map((animation) => animation.finished.catch(() => {})))
        })
        await page.screenshot({ path: join(screens, `${name}-${width}-${scheme}.png`) })
      }
    }
  }
})

test.describe('at 1440 wide and 200% zoom', () => {
  // A 1440 by 900 window at 200% lays the page out in 720 by 450 CSS pixels.
  test.use({ viewport: { width: 720, height: 450 }, deviceScaleFactor: 2 })

  test('every state fits, with no sideways scroll', async ({ page }) => {
    test.setTimeout(90_000)
    const states = await jobStates(page)
    for (const [name, address] of Object.entries(states)) {
      await page.goto(address)
      await drawn(page, name)
      expect(await sidewaysScrollers(page), `${name} at 1440, 200%`).toEqual([])
    }
  })
})
