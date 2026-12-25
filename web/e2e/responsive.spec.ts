import { join } from 'node:path'
import type { Page } from '@playwright/test'
import { expect, openChatWithEmail, test } from './fixtures'

// The Responsive section of web/DESIGN.md, against the stand-in backend (mock/server.mjs).

const WIDTHS = [320, 390, 720, 864, 1024, 1440, 1920]
const HEIGHT = 900

/**
 * One 120-letter word that holds "policy", so the stand-in answers with its long Markdown
 * answer and the chat is named by the unbroken word.
 */
const LONG_WORD = `policy${'x'.repeat(114)}`

const main = (page: Page) => page.getByRole('main')

/** Starts a chat holding the long answer and the 120-letter word, and waits for its end. */
async function longConversation(page: Page): Promise<string> {
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.fill(LONG_WORD)
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(main(page).getByText('Everything else, including who approves a trip')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  return page.url()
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

const px = (value: string) => Number.parseFloat(value)

async function rootFontSize(page: Page): Promise<number> {
  return px(await page.locator('html').evaluate((el) => getComputedStyle(el).fontSize))
}

/** The smallest font size of any visible element that holds text of its own. */
async function smallestText(page: Page): Promise<{ size: number; text: string }> {
  return page.evaluate(() => {
    let smallest = { size: Infinity, text: '' }
    for (const el of document.querySelectorAll<HTMLElement>('body *')) {
      const ownText = [...el.childNodes]
        .filter((node) => node.nodeType === Node.TEXT_NODE)
        .map((node) => node.textContent?.trim() ?? '')
        .join('')
      if (!ownText || el.getClientRects().length === 0) continue
      const size = Number.parseFloat(getComputedStyle(el).fontSize)
      if (size < smallest.size) smallest = { size, text: ownText.slice(0, 40) }
    }
    return smallest
  })
}

test('nothing scrolls sideways at any width, on a new chat and in a long conversation', async ({ page }) => {
  const address = await longConversation(page)
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: HEIGHT })
    await page.goto('/')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
    expect(await sidewaysScrollers(page), `new chat at ${width}`).toEqual([])

    await page.goto(address)
    await expect(main(page).getByText(LONG_WORD, { exact: true })).toBeVisible()
    expect(await sidewaysScrollers(page), `conversation at ${width}`).toEqual([])
  }
})

test('the layout and type follow the 90% fluid scale, with a 12px reading floor', async ({ page }) => {
  const address = await longConversation(page)
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: HEIGHT })
    await page.goto(address)
    const answer = main(page).locator('.answer').first()
    await expect(answer).toBeVisible()

    const base = Math.max(14.5, Math.min(13 + width / 480, 17))
    const rem = 0.9 * base
    expect(await rootFontSize(page)).toBeCloseTo(rem, 2)
    const answerSize = px(await answer.evaluate((el) => getComputedStyle(el).fontSize))
    expect(answerSize, `the answer at ${width}`).toBeCloseTo(rem * 1.03125, 2)
    const conversation = await smallestText(page)
    expect(conversation.size, `"${conversation.text}" at ${width}`).toBeGreaterThanOrEqual(12)

    await page.goto('/')
    const greeting = page.getByRole('heading', { level: 1 })
    await expect(greeting).toHaveText(/^Good /)
    const column = await page.getByRole('tabpanel').boundingBox()
    const display = column!.width < 34 * rem ? 1.125 : 1.375
    expect(px(await greeting.evaluate(el => getComputedStyle(el).fontSize))).toBeCloseTo(display * rem, 2)
    if (width >= 896) {
      const panel = page.getByRole('navigation', { name: 'Conversations' })
      const panelWidth = Math.max(15 * base, Math.min(width * 0.24, 17.5 * base))
      expect((await panel.boundingBox())!.width).toBeCloseTo(panelWidth * 0.9, 1)
    }
    const newChat = await smallestText(page)
    expect(newChat.size, `"${newChat.text}" on a new chat at ${width}`).toBeGreaterThanOrEqual(12)
  }
})

test.describe('on a touch phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

  test('touch scales to 90%, the field stays at least 16px and buttons at least 44 by 44', async ({ page }) => {
    const address = await longConversation(page)
    for (const screen of ['/', address]) {
      await page.goto(screen)
      await expect(page.getByLabel('Message Splash')).toBeVisible()
      expect(await rootFontSize(page)).toBeCloseTo(14.4, 2)
      const field = px(await page.getByLabel('Message Splash').evaluate((el) => getComputedStyle(el).fontSize))
      expect(field).toBeGreaterThanOrEqual(16)

      const buttons = page.getByRole('button')
      expect(await buttons.count()).toBeGreaterThan(2)
      for (const button of await buttons.all()) {
        const box = await button.boundingBox()
        const name = (await button.getAttribute('aria-label')) ?? (await button.innerText())
        expect(box, `${name} on ${screen}`).not.toBeNull()
        expect(box!.width, `${name}'s width on ${screen}`).toBeGreaterThanOrEqual(44)
        expect(box!.height, `${name}'s height on ${screen}`).toBeGreaterThanOrEqual(44)
      }
    }
    // Hover is an extra: with no hover, the copy button shows under every finished answer.
    await expect(page.getByRole('button', { name: 'Copy answer' })).toBeVisible()
  })
})

test('the panel is a sheet under 56rem and docked from it', async ({ page }) => {
  const panel = page.getByRole('navigation', { name: 'Conversations' })
  const chats = page.getByRole('button', { name: 'Chats', exact: true })

  await page.setViewportSize({ width: 864, height: HEIGHT })
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  await expect(panel).toBeHidden()
  await expect(chats).toBeVisible()

  await page.setViewportSize({ width: 1024, height: HEIGHT })
  await expect(panel).toBeVisible()
  await expect(chats).toBeHidden()
})

test('at 1440 the panel closes, stays closed after a reload, and docks again', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: HEIGHT })
  await longConversation(page)
  const panel = page.getByRole('navigation', { name: 'Conversations' })
  const chats = page.getByRole('button', { name: 'Chats', exact: true })
  const columnLeft = async () => (await main(page).getByText(LONG_WORD, { exact: true }).boundingBox())!.x
  const answerLeft = async () => (await main(page).locator('.answer').first().boundingBox())!.x

  await expect(panel).toBeVisible()
  await expect(chats).toBeHidden()
  const before = await answerLeft()
  const bubbleBefore = await columnLeft()

  await page.getByRole('button', { name: 'Close chats' }).click()
  await expect(panel).toHaveCount(0)
  await expect(chats).toBeVisible()
  await expect(page.getByRole('banner').getByRole('link', { name: 'Today' })).toBeVisible()
  expect(await answerLeft()).toBeLessThan(before)
  expect(await columnLeft()).toBeLessThan(bubbleBefore)

  await page.reload()
  await expect(main(page).locator('.answer').first()).toBeVisible()
  await expect(panel).toHaveCount(0)
  await expect(chats).toBeVisible()

  await chats.click()
  await expect(panel).toBeVisible()
  await expect(chats).toBeHidden()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  // The conversation slides back into the room the panel takes.
  await expect.poll(answerLeft).toBeCloseTo(before, 0)
})

test('closing and docking the panel hands keyboard focus to the button that takes its place', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: HEIGHT })
  await page.goto('/')
  await page.getByRole('button', { name: 'Close chats' }).focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Chats', exact: true })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Close chats' })).toBeFocused()
})

test('the hidden copy button adds no space between two turns', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: HEIGHT })
  await longConversation(page)
  const field = page.getByLabel('Message Splash')
  await field.fill('and one short one')
  await field.press('Enter')
  await expect(main(page).locator('.turn')).toHaveCount(2)
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })

  // From your message down to its answer, the room under your message; from that answer
  // down to your next message, the room between two turns, as it is with no copy button at all.
  const gaps = await main(page).evaluate((el) => {
    const turns = el.querySelectorAll('.turn')
    const box = (node: Element | null | undefined) => node!.getBoundingClientRect()
    const message = box(turns[0].querySelector('p'))
    const answer = box(turns[0].querySelector('.answer'))
    const next = box(turns[1].querySelector('p'))
    const root = getComputedStyle(document.documentElement)
    const token = (name: string) => parseFloat(root.getPropertyValue(name)) * parseFloat(root.fontSize)
    return {
      within: answer.top - message.bottom,
      between: next.top - answer.bottom,
      reply: token('--spacing-reply'),
      turn: token('--spacing-turn'),
    }
  })
  expect(Math.abs(gaps.within - gaps.reply)).toBeLessThan(2)
  expect(Math.abs(gaps.between - gaps.turn)).toBeLessThan(2)
})

test('a long conversation scrolls inside its own box; the page itself never grows', async ({ page }) => {
  for (const width of [720, 1440]) {
    await page.setViewportSize({ width, height: 320 })
    await longConversation(page)
    const sizes = await page.evaluate(() => {
      const root = document.documentElement
      return { page: root.scrollHeight, window: root.clientHeight }
    })
    expect(sizes.page, `at ${width}`).toBeLessThanOrEqual(sizes.window)
  }
})

test('copy writes the answer\'s Markdown to the clipboard and says "Copied"', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await page.setViewportSize({ width: 1440, height: HEIGHT })
  await longConversation(page)
  const field = page.getByLabel('Message Splash')
  await field.fill('and one short one')
  await field.press('Enter')
  await expect(main(page).locator('.answer')).toHaveCount(2)
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
  await expect(main(page).getByRole('button', { name: 'Copy answer' })).toHaveCount(2)

  // Where the device can hover: hidden under an earlier answer until its turn is hovered,
  // always shown under the last one.
  const turns = main(page).locator('.turn')
  const opacity = (index: number) =>
    turns.nth(index).locator('.copy-answer').evaluate((el) => getComputedStyle(el).opacity)
  await page.mouse.move(0, 0)
  await expect.poll(() => opacity(0)).toBe('0')
  expect(await opacity(1)).toBe('1')
  await turns.nth(0).locator('.answer').hover()
  await expect.poll(() => opacity(0)).toBe('1')

  await turns.nth(0).getByRole('button', { name: 'Copy answer' }).click()
  await expect(turns.nth(0).getByRole('button', { name: 'Copied' })).toBeVisible()
  await expect(turns.nth(0).getByText('Copied', { exact: true })).toBeAttached()
  const copied = await page.evaluate(() => navigator.clipboard.readText())
  expect(copied.startsWith('Three things changed between the old policy and the new one.')).toBe(true)
  expect(copied).toContain('- **Meals.** The daily allowance') // the Markdown, not the shown text
  await expect(turns.nth(0).getByRole('button', { name: 'Copy answer' })).toBeVisible({ timeout: 3_000 })
})

test('in the dark theme your bubble takes the bubble token, not ink', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' })
  await longConversation(page)
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  const bubble = main(page).getByText(LONG_WORD, { exact: true })
  await expect(bubble).toHaveCSS('background-color', 'rgb(51, 49, 45)') // #33312D
  await expect(bubble).toHaveCSS('color', 'rgb(237, 232, 223)') // on-bubble #EDE8DF
})

// The question card (asking before a change), in the three states of the approved screens.
const REMIND = 'Remind me Thursday at four to submit the receipt.'
const card = (page: Page, title: string) => main(page).getByRole('group', { name: title })

/** Sends `message` in a new chat with an email in view, and waits for the card titled `title`. */
async function askedChat(page: Page, message: string, title: string): Promise<string> {
  await openChatWithEmail(page)
  const field = page.getByLabel('Message Splash')
  await field.fill(message)
  await field.press('Enter')
  await expect(card(page, title)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
  return page.url()
}

/** S2Ask: the card waits. S2Done: corrected, then added. S2Kinds: a removal, with its warning. */
async function approvedStates(page: Page): Promise<Record<string, string>> {
  const ask = await askedChat(page, REMIND, 'Add this reminder?')

  const done = await askedChat(page, REMIND, 'Add this reminder?')
  const field = page.getByLabel('Message Splash')
  await field.fill('Actually, make it five.')
  await field.press('Enter')
  await expect(main(page).getByText('Was 4:00 PM')).toBeVisible()
  await card(page, 'Add this reminder?').getByRole('button', { name: 'Add reminder' }).click()
  await expect(main(page).getByText("Done. I'll remind you on Thursday at five to submit the receipt.")).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()

  const kinds = await askedChat(page, 'Delete the electricity reminder from that email.', 'Delete this reminder?')
  return { S2Ask: ask, S2Done: done, S2Kinds: kinds }
}

test('the question card fits every width in both themes; screenshots of the approved states', async ({ page }) => {
  test.setTimeout(120_000)
  const states = await approvedStates(page)
  const screens = join(test.info().project.outputDir, 'screens')
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: HEIGHT })
      for (const [name, address] of Object.entries(states)) {
        await page.goto(address)
        await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
        await expect(
          name === 'S2Done' ? main(page).getByText('Reminder added') : main(page).getByRole('group'),
        ).toBeVisible()
        expect(await sidewaysScrollers(page), `${name} at ${width}, ${scheme}`).toEqual([])
        if (width === 390 || width === 1440) {
          // Taken once the fonts are in and every fade (the chat's title arriving) is over.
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
  }
})

test.describe('the question card at 1440 wide and 200% zoom', () => {
  // Page zoom halves the CSS pixels a window holds: a 1440 by 900 window at 200% lays the
  // page out in 720 by 450 CSS pixels, each drawn with two device pixels. The fluid root
  // reads that 720 too, as the browser's own zoom does.
  test.use({ viewport: { width: 720, height: 450 }, deviceScaleFactor: 2 })

  test('the approved states fit, with no sideways scroll', async ({ page }) => {
    test.setTimeout(90_000)
    const states = await approvedStates(page)
    expect(await rootFontSize(page)).toBeCloseTo(13.05, 2)
    for (const [name, address] of Object.entries(states)) {
      await page.goto(address)
      await expect(
        name === 'S2Done' ? main(page).getByText('Reminder added') : main(page).getByRole('group'),
      ).toBeVisible()
      expect(await sidewaysScrollers(page), `${name} at 1440, 200%`).toEqual([])
    }
  })
})

test.describe('the question card on a touch phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

  test('its buttons are at least 44 by 44', async ({ page }) => {
    await askedChat(page, REMIND, 'Add this reminder?')
    const question = card(page, 'Add this reminder?')
    const buttons = question.getByRole('button')
    await expect(buttons).toHaveCount(2)
    for (const button of await buttons.all()) {
      const box = await button.boundingBox()
      const name = await button.innerText()
      expect(box!.width, `${name}'s width`).toBeGreaterThanOrEqual(44)
      expect(box!.height, `${name}'s height`).toBeGreaterThanOrEqual(44)
    }
  })
})
