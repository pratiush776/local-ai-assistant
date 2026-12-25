import type { Page } from '@playwright/test'
import { expect, openChatWithEmail, test } from './fixtures'

// The reminders on the Calendar page, among the events, against the stand-in
// (mock/server.mjs), which starts each test afresh. Today holds "Return the library book"
// (overdue), "Call the dentist" (no time), the event "Dentist" at 3:30 PM and "Submit the
// receipt" at 5:00 PM. A reminder ticked, edited and deleted here is the one Reminders lists.

const app = (page: Page, name: string) => page.getByRole('region', { name })
const calendar = (page: Page) => app(page, 'Calendar')
const rows = (page: Page) => calendar(page).locator('li[data-row]')
const press = (page: Page, name: string) => calendar(page).getByRole('button', { name, exact: true })
const said = (page: Page, line: string) => page.locator('main').getByText(line, { exact: true })

/** A new chat with one answered turn, so a change by hand has a turn to write its line in. */
async function openChat(page: Page) {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  await say(page, 'hello there', 'Here is a short answer from the stand-in backend.')
}

async function say(page: Page, text: string, answer: string) {
  await page.getByLabel('Message Splash').focus()
  await page.keyboard.type(text)
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText(answer)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
}

/** An app from the Apps menu, once the island has opened on it. */
async function openApp(page: Page, name: string) {
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
  await page.getByRole('menuitem', { name }).click()
  await expect(app(page, name)).toBeVisible()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
}

const tab = (page: Page, of: string, name: string) =>
  app(page, of).getByRole('group', { name: 'Lists' }).getByRole('button', { name, exact: true }).click()

/** Reminders 4 and 5, moved to tomorrow between its events. */
async function remindTomorrow(page: Page) {
  const { rows: events } = (await (await page.request.get('/v0/apps/calendar/items?tab=tomorrow')).json()) as {
    rows: { date: string }[]
  }
  for (const [id, text, time, note] of [
    ['reminder-4', 'Take the bins out', '08:00', ''],
    ['reminder-5', 'Call the bank', '14:00', 'Ask for the PIN'],
  ]) {
    const edited = await page.request.post(`/v0/apps/calendar/items/${id}/act`, {
      data: { action: 'edit', fields: { text, date: events[0].date, time, note } },
    })
    expect(edited.status()).toBe(200)
  }
}

test('a reminder ticked, edited and deleted on Calendar is the one Reminders lists', async ({ page }) => {
  await openChat(page)
  await openApp(page, 'Calendar')
  await expect(rows(page)).toContainText(['Return the library book', 'Call the dentist', 'Dentist', 'Submit the receipt'])
  await expect(rows(page).nth(0)).toContainText('Overdue')
  await expect(rows(page).nth(1)).toContainText('Any time')

  // Ticked at once; it stays a moment, then the list has closed up. The focus goes to the row
  // that took its place, an event.
  await press(page, 'Mark "Call the dentist" as done').click()
  await expect(said(page, 'You marked "Call the dentist" done.')).toBeVisible()
  await expect(calendar(page).getByText('Call the dentist')).toBeVisible()
  await expect(page.locator('#event-edit-2')).toBeFocused()
  await expect(calendar(page).getByText('Call the dentist')).toHaveCount(0)
  await expect(calendar(page).locator('li')).toHaveCount(3)

  // Edited: its new time takes it above the event, and the focus follows it.
  await press(page, 'Edit "Submit the receipt"').click()
  const form = calendar(page).getByRole('form', { name: 'Edit "Submit the receipt"' })
  await expect(form.getByLabel('Reminder')).toBeFocused()
  await form.getByLabel('Reminder').fill('Send the receipt')
  await form.getByLabel('Notes').fill('With the taxi one')
  await form.getByLabel('Time').fill('09:00')
  await form.getByRole('button', { name: 'Save' }).click()
  await expect(rows(page)).toContainText(['Return the library book', 'Send the receipt', 'Dentist'])
  await expect(rows(page).nth(1)).toContainText('9:00 AM')
  await expect(rows(page).nth(1)).toContainText('With the taxi one')
  await expect(page.locator('#reminder-edit-2')).toBeFocused()

  await openApp(page, 'Reminders')
  const reminders = app(page, 'Reminders')
  await expect(reminders.locator('li[data-row]')).toHaveCount(2)
  await expect(reminders.getByText('Send the receipt')).toBeVisible()
  await expect(reminders.getByText('With the taxi one')).toBeVisible()

  // Deleted: the next row is an event, and its Edit takes the focus.
  await openApp(page, 'Calendar')
  await press(page, 'Delete "Send the receipt"').click()
  await calendar(page)
    .getByRole('group', { name: 'Delete this reminder?' })
    .getByRole('button', { name: 'Delete', exact: true })
    .click()
  await expect(rows(page)).toHaveCount(2)
  await expect(page.locator('#event-edit-2')).toBeFocused()
  await expect(said(page, 'You deleted the reminder "Send the receipt".')).toBeVisible()

  await openApp(page, 'Reminders')
  await expect(reminders.locator('li[data-row]')).toHaveCount(1)
  await tab(page, 'Reminders', 'Done')
  await expect(reminders.getByText('Call the dentist')).toBeVisible()
  await expect(reminders.getByText('Send the receipt')).toHaveCount(0)
})

test('one form or confirm at a time over the whole list, whichever kind; closed, the focus is back on what opened it', async ({ page }) => {
  await openChat(page)
  await openApp(page, 'Calendar')
  const controls = calendar(page).getByRole('button', { name: /^(Edit|Delete) "/ })
  await expect(controls).toHaveCount(8)

  await press(page, 'Edit "Call the dentist"').click()
  await expect(calendar(page).getByRole('form')).toHaveCount(1)
  await expect(controls).toHaveCount(0) // the event's are put away too
  await expect(press(page, 'Mark "Call the dentist" as done')).toHaveAttribute('aria-disabled', 'true')
  await page.keyboard.press('Escape')
  await expect(press(page, 'Edit "Call the dentist"')).toBeFocused()

  await press(page, 'Delete "Dentist"').click()
  await expect(calendar(page).getByRole('group', { name: 'Delete this event?' })).toBeVisible()
  await expect(controls).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(press(page, 'Delete "Dentist"')).toBeFocused()
  await expect(controls).toHaveCount(8)

  // An event deleted hands the focus to the reminder that took its place: its tick.
  await press(page, 'Delete "Dentist"').click()
  await page.keyboard.press('Enter')
  await expect(rows(page)).toHaveCount(3)
  await expect(press(page, 'Mark "Submit the receipt" as done')).toBeFocused()
})

test('a tick refused is drawn back; a reminder a question waits on is locked on both pages, the event of its number is not', async ({ page }) => {
  await openChatWithEmail(page)
  await openApp(page, 'Calendar')
  await page.route('**/v0/apps/calendar/items/*/act', (route) => route.fulfill({ status: 409, json: { error: 'busy' } }), { times: 1 })
  await press(page, 'Mark "Call the dentist" as done').click()
  await expect(calendar(page).getByRole('status').first()).toHaveText('Splash is busy. Try again in a moment.')
  await expect(press(page, 'Mark "Call the dentist" as done')).toBeVisible()
  await expect(rows(page)).toHaveCount(4)

  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-grown', '')
  await say(page, 'Please delete reminder 2', 'Delete this reminder?') // reminder-2, "Call the dentist"
  await expect(app(page, 'Reminders').getByText('Splash is asking about this one')).toBeVisible()
  await openApp(page, 'Calendar')
  const held = rows(page).filter({ hasText: 'Call the dentist' })
  await expect(held).toContainText('Splash is asking about this one')
  await expect(held.getByRole('button', { name: 'Mark "Call the dentist" as done' })).toHaveAttribute('aria-disabled', 'true')
  await expect(held.getByRole('button', { name: /^(Edit|Delete) "/ })).toHaveCount(0)
  await tab(page, 'Calendar', 'Tomorrow')
  await expect(rows(page).first()).toContainText('Team stand-up') // event-2
  await expect(calendar(page).getByText('Splash is asking about this one')).toHaveCount(0)
})

test('a list Splash showed counts both kinds; a reminder ticked leaves it, the other rows keeping their positions', async ({ page }) => {
  await openChat(page)
  // No tab's list: it is not read again.
  await say(page, "What's on this month?", 'You have 50 events and 7 reminders in the next 30 days.')
  await expect(page.locator('main').getByText('Showed 50 events and 7 reminders')).toBeVisible()
  await expect(rows(page).first()).toHaveAttribute('data-row', '1')
  await press(page, 'Mark "Call the dentist" as done').click()
  // The next one down took its place, at its own position.
  await expect(page.locator('#event-edit-2')).toBeFocused()
  await expect(calendar(page).locator('li')).toHaveCount(56)
  await expect(rows(page).first()).toHaveAttribute('data-row', '2')
})

test('with its last row ticked, a day says nothing is on, once the row has gone', async ({ page }) => {
  await openChat(page)
  await say(page, "What's on today?", 'You have 1 event and 3 reminders today.')
  await press(page, 'Mark "Return the library book" as done').click()
  await expect(calendar(page).locator('li')).toHaveCount(3)
  await press(page, 'Delete "Dentist"').click()
  await page.keyboard.press('Enter')
  await expect(calendar(page).locator('li')).toHaveCount(2)
  await press(page, 'Mark "Call the dentist" as done').click()
  await press(page, 'Mark "Submit the receipt" as done').click()
  await expect(calendar(page).getByText('Submit the receipt')).toBeVisible() // a moment longer
  await expect(calendar(page).getByText('Nothing on.')).toBeVisible()
  await expect(calendar(page).locator('li')).toHaveCount(0)
})

test('in both layouts a tick stands where the titles begin, level with its words, and a one-line row is as high as an event’s', async ({ page }) => {
  await openChat(page)
  await remindTomorrow(page)
  for (const width of [900, 390]) {
    await page.setViewportSize({ width, height: 900 })
    if (!(await calendar(page).isVisible())) await openApp(page, 'Calendar')
    for (const name of ['Tomorrow', 'This week']) {
      await tab(page, 'Calendar', name)
      const box = async (text: string) => (await calendar(page).getByText(text, { exact: true }).boundingBox())!
      await expect(calendar(page).getByText('Take the bins out', { exact: true })).toBeVisible()
      const circle = (await rows(page).filter({ hasText: 'Take the bins out' }).locator('[data-fill]').locator('..').boundingBox())!
      const words = await box('Take the bins out')
      const title = await box('Happy hour')
      expect(Math.abs(circle.x - title.x), `${width}, ${name}: the circle begins where a title does`).toBeLessThan(0.5)
      expect(Math.abs(circle.y + circle.height / 2 - (words.y + words.height / 2)), `${width}, ${name}: level`).toBeLessThan(1.5)
      // 1.125rem and 0.625rem, whatever the rem is at this width.
      expect((words.x - circle.x - circle.width) / circle.width, `${width}, ${name}: the gap`).toBeCloseTo(10 / 18, 1)
      if (name !== 'Tomorrow') continue
      const height = async (text: string) => (await rows(page).filter({ hasText: text }).boundingBox())!.height
      expect(Math.abs((await height('Take the bins out')) - (await height('Happy hour')))).toBeLessThan(0.5)
      const time = await box('8:00 AM')
      expect(Math.abs(time.y + time.height - (words.y + words.height)), `${width}: on the words' line`).toBeLessThan(4)
    }
  }
})
