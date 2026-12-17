import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// A change made by hand in the island, against the stand-in backend (mock/server.mjs), which
// starts each test afresh: the quiet line it leaves in the chat, the three refusals, a row
// a question waits on, and the lists the page keeps, read again on focus and forgotten when
// Gmail is signed out. Today lists "Return the library book", "Call the dentist" and
// "Submit the receipt".

/** A new, empty chat, opened. Returns its id. */
async function openNewChat(page: Page): Promise<string> {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  await expect(page.getByLabel('Message Splash')).toBeVisible()
  return id
}

const island = (page: Page, name: string) => page.getByRole('region', { name })

/** An app from the Apps menu of the docked panel, by mouse. */
async function openApp(page: Page, name: string) {
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
  await page.getByRole('menuitem', { name }).click()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
}

/**
 * Sends `text` from the keyboard, so no press lands outside the island, and waits for the
 * answer and for the turn to end: a step's line is drawn while the turn still runs, and a
 * tick made then is refused as busy.
 */
async function say(page: Page, text: string, answer: string | RegExp) {
  await page.getByLabel('Message Splash').focus()
  await page.keyboard.type(text)
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText(answer)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
}

const tick = (page: Page, text: string) =>
  island(page, 'Reminders').getByRole('button', { name: `Mark "${text}" as done` })

/** A chat that asks to delete "Call the dentist", its question left waiting. Returns its id. */
async function askingChat(page: Page): Promise<string> {
  const id = await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await say(page, 'Please delete reminder 2', "This can't be undone.")
  return id
}

test('a tick in a chat leaves its quiet line there, as the last thing in the chat, and after a reload too', async ({ page }) => {
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await tick(page, 'Call the dentist').click()
  const line = page.locator('main').getByText('You marked "Call the dentist" done.', { exact: true })
  await expect(line).toBeVisible()
  await expect(line).toHaveClass(/text-ink-muted/)
  await page.reload()
  await expect(line).toBeVisible()
})

test('a tick refused says why in the island, once, and the row is not ticked: a question waits, Splash is busy, Splash is away', async ({ page }) => {
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  const status = island(page, 'Reminders').getByRole('status')

  // Busy, for real: a turn runs in the chat the tick is made from.
  await page.getByLabel('Message Splash').focus()
  await page.keyboard.type('Write me something slow')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  await tick(page, 'Call the dentist').click()
  await expect(status).toHaveText('Splash is busy. Try again in a moment.')
  await expect(tick(page, 'Call the dentist')).toBeVisible()
  await page.getByRole('button', { name: 'Stop' }).focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()

  // Waiting and away, as the backend answers them.
  for (const [error, words] of [
    ['waiting', 'Splash is asking about this one. Answer its question first.'],
    ['away', "Splash is away making a video. Try again once it's done."],
  ] as const) {
    await page.route('**/v0/apps/reminders/items/*/act', (route) => route.fulfill({ status: 409, json: { error } }), {
      times: 1,
    })
    await tick(page, 'Submit the receipt').click()
    await expect(status).toHaveText(words)
    await expect(page.getByText(words)).toHaveCount(1)
    await expect(tick(page, 'Submit the receipt')).toBeVisible()
  }
})

test("a tick made while a list's line stands as the answer, the turn still running, is made once that turn ends", async ({ page }) => {
  await openNewChat(page)
  await page.getByLabel('Message Splash').focus()
  await page.keyboard.type('What are my reminders today?')
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText('You have 3 reminders today.')).toBeVisible()
  // The line stands while the model is asked once more: the turn still runs.
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  await tick(page, 'Call the dentist').click()
  await expect(page.locator('main').getByText('You marked "Call the dentist" done.', { exact: true })).toBeVisible()
  // Done, it leaves Today.
  await expect(tick(page, 'Call the dentist')).toHaveCount(0)
  await expect(tick(page, 'Submit the receipt')).toBeVisible()
  await expect(page.getByText('Splash is busy. Try again in a moment.')).toHaveCount(0)
})

test('a row a question waits on in another chat is locked, with its line and a way to that chat', async ({ page }) => {
  const asking = await askingChat(page)
  await openNewChat(page)
  await openApp(page, 'Reminders')
  const reminders = island(page, 'Reminders')
  await expect(reminders.getByText('Splash is asking about this one', { exact: true })).toHaveCount(1)
  await expect(tick(page, 'Call the dentist')).toBeDisabled()
  await expect(tick(page, 'Return the library book')).toBeEnabled()
  await reminders.getByRole('button', { name: 'Go to the chat' }).click()
  await expect(page).toHaveURL(new RegExp(`/c/${asking}$`))
  await expect(page.locator('main').getByText("This can't be undone.")).toBeVisible()
})

test('a tick in a list Splash showed is ticked there, and the row takes a press again once it is made', async ({ page }) => {
  await openNewChat(page)
  await say(page, 'Which reminders are still open?', /reminders are still open\./)
  const reminders = island(page, 'Reminders')
  await tick(page, 'Call the dentist').click()
  const untick = reminders.getByRole('button', { name: 'Mark "Call the dentist" as not done' })
  await expect(page.locator('main').getByText('You marked "Call the dentist" done.', { exact: true })).toBeVisible()
  await expect(untick).toBeVisible()
  await expect(untick).not.toHaveAttribute('data-disabled')
  await untick.click()
  await expect(tick(page, 'Call the dentist')).toBeVisible()
  await expect(tick(page, 'Call the dentist')).not.toHaveAttribute('data-disabled')
})

test('a list is read again when the window takes the focus', async ({ page }) => {
  await openNewChat(page)
  await openApp(page, 'Reminders')
  await expect(tick(page, 'Call the dentist')).toBeVisible()
  // Changed elsewhere (Terminal, another window): the page is not told.
  const changed = await page.request.post('/v0/apps/reminders/items/2/act', { data: { action: 'done' } })
  expect(changed.status()).toBe(200)
  await page.waitForTimeout(300)
  await expect(tick(page, 'Call the dentist')).toBeVisible()
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange', { bubbles: true })))
  await expect(tick(page, 'Call the dentist')).toHaveCount(0)
  await expect(island(page, 'Reminders').locator('li')).toHaveCount(2)
})

test('signing out of Gmail forgets the Mail rows the page kept', async ({ page }) => {
  await openNewChat(page)
  await openApp(page, 'Mail')
  const mail = island(page, 'Mail')
  await expect(mail.getByRole('button', { name: /Mark Davies/ })).toBeVisible()

  await page.getByRole('navigation', { name: 'Conversations' }).getByRole('button', { name: 'Settings' }).click()
  const settings = page.getByRole('dialog', { name: 'Settings' })
  await settings.getByRole('navigation', { name: 'Settings sections' }).getByRole('button', { name: 'Connections' }).click()
  const gmail = settings.getByRole('group', { name: 'Gmail' })
  await gmail.getByRole('button', { name: 'Sign out' }).click()
  await page.getByRole('alertdialog', { name: 'Sign out of Gmail?' }).getByRole('button', { name: 'Sign out' }).click()
  await expect(gmail).toContainText('Signed out')
  await page.keyboard.press('Escape')
  await expect(settings).toHaveCount(0)

  await expect(page.getByRole('button', { name: /Mark Davies/ })).toHaveCount(0)
  await openApp(page, 'Mail')
  await expect(island(page, 'Mail').getByRole('button', { name: /Mark Davies/ })).toHaveCount(0)
})

test('Open, the quiet line and the waiting line fit at 320 with no sideways scroll, their buttons 2.75rem tall, light and dark', async ({ page }) => {
  await askingChat(page)
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await tick(page, 'Return the library book').click()
  const main = page.locator('main')
  const offer = main.getByRole('button', { name: /^Open / })
  const line = main.getByText('You marked "Return the library book" done.', { exact: true })
  const reminders = island(page, 'Reminders')
  const waiting = reminders.getByText('Splash is asking about this one', { exact: true })
  const goTo = reminders.getByRole('button', { name: 'Go to the chat' })
  await expect(line).toBeVisible()
  await expect(waiting).toBeVisible()

  await page.setViewportSize({ width: 320, height: 720 })
  const rem = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize))
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth),
      `${scheme}: no sideways scroll`,
    ).toBe(true)
    for (const [name, target] of [
      ['Open', offer],
      ['Go to the chat', goTo],
    ] as const) {
      await target.scrollIntoViewIfNeeded()
      const box = (await target.boundingBox())!
      expect(box.height, `${scheme}: ${name} is 2.75rem tall`).toBeGreaterThanOrEqual(2.75 * rem - 0.5)
      expect(box.x, `${scheme}: ${name} starts on the screen`).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width, `${scheme}: ${name} ends on the screen`).toBeLessThanOrEqual(320)
    }
    for (const [name, words] of [
      ['the quiet line', line],
      ['the waiting line', waiting],
    ] as const) {
      await words.scrollIntoViewIfNeeded()
      const box = (await words.boundingBox())!
      expect(box.x + box.width, `${scheme}: ${name} ends on the screen`).toBeLessThanOrEqual(320)
    }
  }
})
