import type { Page } from '@playwright/test'
import { expect, openChatWithEmail, test } from './fixtures'

// A change made at once and taken back, against the stand-in backend (mock/server.mjs),
// which starts each test afresh: its line with Undo, a press on it, "undo that" in words, and
// the right one named after the wrong one. Today lists "Return the library book", "Call the
// dentist" and "Submit the receipt", in this order.

const TODAY = ['Return the library book', 'Call the dentist', 'Submit the receipt']
const REMIND = 'Remind me Thursday at four to submit the receipt.'
const ADDED = 'Reminder added · Submit the receipt, Thursday, December 10 at 4:00 PM'

/** The call a press on Undo makes. */
const UNDO = '**/v0/threads/*/changes/*/undo'

async function openNewChat(page: Page) {
  const { thread_id: id } = (await (await page.request.post('/v0/threads')).json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  await expect(page.getByLabel('Message Splash')).toBeVisible()
}

/** Sends `text` from the keyboard, so the island stays open, and waits for the turn to end. */
async function say(page: Page, text: string) {
  const answers = await page.locator('main .answer').count()
  await page.getByLabel('Message Splash').focus()
  await page.keyboard.type(text)
  await page.keyboard.press('Enter')
  await expect(page.locator('main .answer')).toHaveCount(answers + 1)
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
}

/** Reminders on its first tab, Today, opened by asking for it. */
async function showReminders(page: Page) {
  await say(page, 'What are my reminders today?')
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-grown', '')
  await listed(page, TODAY)
}

const reminders = (page: Page) => page.getByRole('region', { name: 'Reminders' })
const receipts = (page: Page) => page.locator('main [data-receipt]')
const undo = (page: Page, line: string) => page.locator('main').getByRole('button', { name: `Undo: ${line}` })

/** Where the one receipt stands. Undone it is a little narrower: none of its words is bold. */
async function place(page: Page) {
  const { x, y, height } = (await receipts(page).boundingBox())!
  return { x, y, height }
}

/** The list on the screen holds these, in this order, and nothing else. */
async function listed(page: Page, texts: string[]) {
  await expect(reminders(page).locator('li:not([aria-hidden="true"])')).toHaveCount(texts.length)
  for (const [index, text] of texts.entries()) {
    await expect(reminders(page).locator('li').nth(index)).toContainText(text)
  }
}

test('a reminder is added at once: its line with Undo, and the list with it; Undo takes it out again and leaves the line in its place', async ({ page }) => {
  await openNewChat(page)
  await say(page, REMIND)
  await expect(page.locator('main').getByRole('group', { name: 'Add this reminder?' })).toHaveCount(0)
  await expect(receipts(page)).toHaveText(`${ADDED}Undo`)
  // Told to a screen reader once.
  await expect(page.locator('main [aria-live="polite"]').filter({ hasText: ADDED })).toHaveCount(1)

  await page.getByRole('button', { name: 'Apps', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Reminders' }).click()
  await reminders(page).getByRole('button', { name: 'This week', exact: true }).click()
  const added = reminders(page).locator('li').filter({ hasText: 'Submit the receipt' })
  await expect(added).toHaveCount(2) // today's own, and this one

  const sent: string[] = []
  page.on('request', (request) => {
    if (request.url().endsWith('/undo')) sent.push(request.url())
  })
  const before = await place(page)
  // Held until the line was seen undone: it does not wait for the answer.
  let answer = () => {}
  const held = new Promise<void>((resolve) => { answer = resolve })
  await page.route(UNDO, async (route) => {
    await held
    await route.continue()
  })
  await undo(page, ADDED).focus()
  await page.keyboard.press('Enter')
  await expect(receipts(page)).toHaveText(`${ADDED}Undone`)
  await expect(page.locator(':focus')).toHaveText('Undone')
  await page.keyboard.press('Enter')
  answer()
  await expect(added).toHaveCount(1)
  await expect(page.locator(':focus')).toHaveText('Undone')
  expect(await place(page)).toEqual(before)
  expect(sent).toHaveLength(1)

  await page.reload()
  await expect(receipts(page)).toHaveText(`${ADDED}Undone`)
})

test('"undo that" takes back the last change, and said again the one before it: each line changes where it stands', async ({ page }) => {
  await openNewChat(page)
  await showReminders(page)
  await say(page, 'Delete reminder 1')
  await listed(page, TODAY.slice(1))
  await say(page, 'Delete reminder 1')
  await listed(page, TODAY.slice(2))
  await expect(receipts(page)).toHaveText([/Undo$/, /Undo$/])

  await say(page, 'Undo that')
  await expect(page.locator('main .answer').last()).toHaveText(/^Back again: Call the dentist, /)
  await expect(receipts(page)).toHaveText([/Undo$/, /Undone$/])
  await listed(page, TODAY.slice(1))
  await say(page, 'Undo that')
  await expect(receipts(page)).toHaveText([/Undone$/, /Undone$/])
  await listed(page, TODAY)
})

test('"no, I meant reminder 2" takes the wrong one back and does the same to the right one', async ({ page }) => {
  await openNewChat(page)
  await showReminders(page)
  await say(page, 'Mark reminder 1 done')
  await listed(page, TODAY.slice(1))
  await say(page, 'No, I meant reminder 2.')
  await expect(receipts(page)).toHaveText([
    /^Marked done · Return the library book, .*Undone$/,
    /^Marked done · Submit the receipt, .*Undo$/,
  ])
  await listed(page, TODAY.slice(0, 2))
})

test('one changed by hand since is left as it is: the line says why, with no Undo, until the chat is left', async ({ page }) => {
  await openNewChat(page)
  await showReminders(page)
  await say(page, 'Mark reminder 2 done')
  // Changed in another window: this page is not told.
  const act = await page.request.post('/v0/apps/reminders/items/reminder-2/act', { data: { action: 'undone' } })
  expect(act.status()).toBe(200)
  await receipts(page).getByRole('button', { name: /^Undo: Marked done · Call the dentist/ }).focus()
  await page.keyboard.press('Enter')
  const why = receipts(page).getByRole('status')
  await expect(why).toHaveText(/^Call the dentist, .* was changed since, so I left it as it is\.$/)
  await expect(receipts(page).getByRole('button')).toHaveCount(0)
  await expect(receipts(page).getByText('Undone')).toHaveCount(0)
  expect(await page.evaluate(() => document.activeElement?.closest('[data-receipt]') !== null)).toBe(true)
  await page.reload()
  await expect(receipts(page)).toHaveText(/^Marked done · Call the dentist, /)
  await expect(why).toHaveCount(0)
})

test('a deleted reminder is put back in its place', async ({ page }) => {
  await openNewChat(page)
  await showReminders(page)
  await say(page, 'Delete reminder 2')
  await listed(page, [TODAY[0], TODAY[2]])
  await receipts(page).getByRole('button').focus()
  await page.keyboard.press('Enter')
  await expect(receipts(page)).toHaveText(/^Reminder deleted · .*Undone$/)
  await listed(page, TODAY)
})

test('one asked about after an email has the same Undo on its receipt', async ({ page }) => {
  await openChatWithEmail(page)
  await showReminders(page)
  await page.getByLabel('Message Splash').focus()
  await page.keyboard.type('Delete reminder 2')
  await page.keyboard.press('Enter')
  const card = page.locator('main').getByRole('group', { name: 'Delete this reminder?' })
  await expect(card).toBeVisible()
  await expect(receipts(page)).toHaveCount(0)
  await card.getByRole('button', { name: 'Delete reminder' }).focus()
  await page.keyboard.press('Enter')
  await expect(receipts(page)).toHaveText(/^Reminder deleted · .*Undo$/)
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
  await listed(page, [TODAY[0], TODAY[2]])
  await receipts(page).getByRole('button').focus()
  await page.keyboard.press('Enter')
  await expect(receipts(page)).toHaveText(/Undone$/)
  await listed(page, TODAY)
})

test('a press refused or failed is drawn back with its Undo and says why; pressed again, also while a turn runs, it is taken back', async ({ page }) => {
  await openNewChat(page)
  await say(page, REMIND)
  for (const [status, json, line] of [
    [409, { error: 'busy' }, 'Splash is busy. Try again in a moment.'],
    [409, { error: 'away' }, "Splash is away making a video. Try again once it's done."],
    [500, {}, "Couldn't undo that just now."],
  ] as const) {
    await page.route(UNDO, (route) => route.fulfill({ status, json }), { times: 1 })
    await undo(page, ADDED).click()
    await expect(receipts(page).getByRole('status')).toHaveText(line)
    await expect(undo(page, ADDED)).toBeFocused()
  }
  await page.getByLabel('Message Splash').fill('Write me something slow')
  await page.getByLabel('Message Splash').press('Enter')
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  await undo(page, ADDED).click()
  await expect(receipts(page)).toHaveText(`${ADDED}Undone`)
  await expect(page.locator('main').getByText('Part 1.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  await expect(receipts(page)).toHaveText(`${ADDED}Undone`)
})
