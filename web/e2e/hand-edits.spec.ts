import { join } from 'node:path'
import type { Page, Request } from '@playwright/test'
import { expect, test } from './fixtures'

// Changes made by hand inside an app: a draft of Mail's Drafts tab opened, read, edited
// and deleted; a reminder edited or deleted in its row. Against the stand-in
// (mock/server.mjs), which starts each test afresh with three drafts, newest first: a reply
// to Mark Davies (draft-3), the garden plan to Priya (draft-2), and a reply about the boiler
// (draft-1), whose email the stand-in does not hold, so it opens alone, as the garden plan
// does, while draft-3 opens inside its conversation; and with Today's reminders: the library book (overdue), the dentist, and the
// receipt at 5:00 PM. Opening and going back send nothing; an edit and a delete are the
// changes, sent by hand (`…/act`).

const WIDTHS = [320, 390, 720, 864, 1024, 1440, 1920]
const HEIGHT = 900

/** A new chat with one answered turn, opened, so a hand change has a turn to write its line in. Returns its id. */
async function openChat(page: Page): Promise<string> {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  const field = page.getByLabel('Message Splash')
  await expect(field).toBeVisible()
  await field.focus()
  await page.keyboard.type('hello there')
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText('Here is a short answer from the stand-in backend.')).toBeVisible()
  return id
}

const island = (page: Page) => page.getByRole('region', { name: 'Mail' })
const rows = (page: Page) => island(page).locator('[data-row] > button')
const tab = (page: Page, name: string) =>
  island(page).getByRole('group', { name: 'Lists' }).getByRole('button', { name, exact: true })
const back = (page: Page) => page.locator('#mail-back')
const heading = (page: Page) => page.locator('#draft-heading')
// A reply opens inside its conversation: the conversation's subject, and the draft at its end.
const conversationHeading = (page: Page) => page.locator('#mail-heading')
const draftIn = (page: Page, id: string) => page.locator(`#draft-block-${id}`)
const field = (page: Page, label: string) => island(page).getByLabel(label, { exact: true })
const button = (page: Page, name: string) => island(page).getByRole('button', { name, exact: true })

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

/** Mail's Drafts tab, from the Apps menu of the docked panel. */
async function openDrafts(page: Page) {
  await page.getByRole('button', { name: 'Apps' }).click()
  await page.getByRole('menuitem', { name: 'Mail' }).click()
  await grown(page)
  await tab(page, 'Drafts').click()
  await expect(rows(page)).toHaveCount(3)
}

/** The changes the page sends from now on to the app `app`: the item, and the body. */
function actsSent(page: Page, app = 'mail'): { id: string; body: unknown }[] {
  const sent: { id: string; body: unknown }[] = []
  page.on('request', (request: Request) => {
    const match = new RegExp(`/v0/apps/${app}/items/([^/]+)/act$`).exec(new URL(request.url()).pathname)
    if (match && request.method() === 'POST') sent.push({ id: match[1], body: request.postDataJSON() })
  })
  return sent
}

test('the Drafts tab lists the drafts, newest first; one opens to whom it is to, the email it answers and its text; back sends nothing', async ({ page }) => {
  await openChat(page)
  const sent = actsSent(page)
  await openDrafts(page)
  await expect(rows(page).nth(0)).toContainText('mark.davies@example.com')
  await expect(rows(page).nth(0)).toContainText('Re: Hiking trip Saturday')
  await expect(rows(page).nth(0)).toContainText('8:00 at the trailhead works.')
  await expect(rows(page).nth(1)).toContainText('Yesterday')
  await expect(rows(page).nth(2)).toContainText('landlord@example.com')

  // A reply opens inside the conversation it answers, as in Gmail: the draft at its end,
  // the focus on it; the way back still goes to Drafts.
  await rows(page).nth(0).click()
  await expect(conversationHeading(page)).toHaveText('Re: Hiking trip Saturday')
  await expect(back(page)).toHaveText('Back to Drafts')
  await expect(island(page).getByText('Draft 1')).toBeVisible()
  await expect(draftIn(page, 'draft-3')).toBeFocused()
  await expect(island(page).getByText('How about 8:00 at the island trailhead')).toBeVisible()
  await expect(draftIn(page, 'draft-3').getByText('To mark.davies@example.com')).toBeVisible()
  await expect(draftIn(page, 'draft-3').getByText('I will bring the map and some coffee.')).toBeVisible()
  await expect(island(page).getByText('A reply to')).toHaveCount(0)
  await expect(button(page, 'Send this email')).toBeVisible()

  await back(page).click()
  await expect(rows(page)).toHaveCount(3)
  await expect(rows(page).nth(0)).toBeFocused()
  await rows(page).nth(2).click()
  await expect(island(page).getByText('A reply to an email')).toBeVisible()
  expect(sent).toEqual([])
})

test('a draft edited by hand: the fields in place, saved; its quiet line in the chat; the focus on Edit; at the top of the list', async ({ page }) => {
  await openChat(page)
  const sent = actsSent(page)
  await openDrafts(page)
  await rows(page).nth(1).click()
  await expect(heading(page)).toHaveText('Garden plan for spring')

  await button(page, 'Edit').click()
  await expect(field(page, 'To')).toBeFocused()
  await expect(field(page, 'To')).toHaveValue('priya.shah@example.com')
  await expect(field(page, 'Subject')).toHaveValue('Garden plan for spring')
  await field(page, 'Subject').fill('Garden plan, at last')
  await field(page, 'Body').fill('Hi Priya,\n\nThe plan is in.\n\nSam')
  await button(page, 'Save').click()

  await expect(heading(page)).toHaveText('Garden plan, at last')
  await expect(button(page, 'Edit')).toBeFocused()
  await expect(island(page).getByText('The plan is in.')).toBeVisible()
  await expect(page.locator('main').getByText('You edited the draft to priya.shah@example.com.')).toBeVisible()
  expect(sent).toEqual([
    {
      id: 'draft-2',
      body: expect.objectContaining({
        action: 'edit',
        fields: { to: 'priya.shah@example.com', subject: 'Garden plan, at last', body: 'Hi Priya,\n\nThe plan is in.\n\nSam' },
      }),
    },
  ])

  await back(page).click()
  await expect(rows(page).nth(0)).toContainText('Garden plan, at last')
})

test('a refused edit says why under the form and puts the focus in the field it is about; Escape and Cancel drop the changes and keep the island open', async ({ page }) => {
  await openChat(page)
  await openDrafts(page)
  await rows(page).nth(0).click()
  await button(page, 'Edit').click()

  await field(page, 'To').fill('Mark')
  await button(page, 'Save').click()
  await expect(island(page).getByText("That isn't an email address.")).toBeVisible()
  await expect(field(page, 'To')).toBeFocused()
  await expect(field(page, 'To')).toHaveAttribute('aria-invalid', 'true')

  await field(page, 'To').fill('mark.davies@example.com')
  await field(page, 'Subject').fill('   ')
  await page.keyboard.press('Enter')
  await expect(island(page).getByText('A draft needs a subject.')).toBeVisible()
  await expect(field(page, 'Subject')).toBeFocused()

  await page.keyboard.press('Escape')
  await expect(conversationHeading(page)).toHaveText('Re: Hiking trip Saturday')
  await expect(button(page, 'Edit')).toBeFocused()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  await button(page, 'Edit').click()
  await field(page, 'Body').fill('Something else.')
  await button(page, 'Cancel').click()
  await expect(island(page).getByText('I will bring the map and some coffee.')).toBeVisible()

  // Escape with the focus on Save drops the changes as well, and asks nothing.
  await button(page, 'Edit').click()
  await field(page, 'Body').fill('Something else.')
  await button(page, 'Save').focus()
  await page.keyboard.press('Escape')
  await expect(button(page, 'Edit')).toBeFocused()
  await expect(island(page).getByText('I will bring the map and some coffee.')).toBeVisible()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
})

test('a message sent with a draft open says the draft on the screen, and is answered', async ({ page }) => {
  await openChat(page)
  await openDrafts(page)
  await rows(page).nth(0).click()
  await expect(draftIn(page, 'draft-3')).toBeVisible()
  const sent = page.waitForRequest((request) => request.method() === 'POST' && request.url().endsWith('/messages'))
  await page.getByLabel('Message Splash').focus()
  await page.keyboard.type('who is this to?')
  await page.keyboard.press('Enter')
  const body = (await sent).postDataJSON() as { screen: unknown }
  expect(body.screen).toEqual({ app: 'mail', what: { tab: 'drafts' }, rows: [], open: { kind: 'draft', id: 'draft-3' } })
  await expect(page.locator('main').getByText('Here is a short answer from the stand-in backend.')).toHaveCount(2)
})

test('leaving a draft with changes not saved asks once: Keep editing stays, Discard leaves; back, another app and closing all ask', async ({ page }) => {
  await openChat(page)
  const sent = actsSent(page)
  await openDrafts(page)
  await rows(page).nth(0).click()
  await button(page, 'Edit').click()
  await field(page, 'Body').fill('Changed my mind.')

  await back(page).click()
  await expect(island(page).getByRole('heading', { name: 'Discard your changes?' })).toBeVisible()
  await expect(button(page, 'Keep editing')).toBeFocused()
  await button(page, 'Keep editing').click()
  await expect(field(page, 'Body')).toHaveValue('Changed my mind.')

  // Closing the island asks too, and Escape on the question keeps the changes.
  await button(page, 'Close Mail').click()
  await expect(button(page, 'Keep editing')).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(field(page, 'Body')).toHaveValue('Changed my mind.')
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  // Another app chosen from the menu under the app's name asks too.
  await button(page, 'Switch app, current: Mail').click()
  await page.getByRole('menuitemradio', { name: 'Clock' }).click()
  await expect(button(page, 'Keep editing')).toBeFocused()
  await button(page, 'Keep editing').click()
  await expect(field(page, 'Body')).toHaveValue('Changed my mind.')

  await back(page).click()
  await button(page, 'Discard').click()
  await expect(rows(page)).toHaveCount(3)
  await expect(rows(page).nth(0)).toBeFocused()

  // Nothing changed in the form: leaving asks nothing.
  await rows(page).nth(0).click()
  await button(page, 'Edit').click()
  await back(page).click()
  await expect(rows(page)).toHaveCount(3)
  expect(sent).toEqual([])
})

test('a draft deleted by hand: the confirm, Keep it, then Delete; back on the list without it, the focus on the row in its place, its line in the chat', async ({ page }) => {
  await openChat(page)
  const sent = actsSent(page)
  await openDrafts(page)
  await rows(page).nth(1).click()

  await button(page, 'Delete').click()
  await expect(island(page).getByRole('heading', { name: 'Delete this draft?' })).toBeVisible()
  await expect(button(page, 'Keep it')).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(button(page, 'Delete')).toBeFocused()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  await button(page, 'Delete').click()
  await island(page).getByRole('group', { name: 'Delete this draft?' }).getByRole('button', { name: 'Delete' }).click()
  await expect(rows(page)).toHaveCount(2)
  await expect(rows(page).nth(1)).toBeFocused()
  await expect(rows(page).nth(1)).toContainText('landlord@example.com')
  await expect(page.locator('main').getByText('You deleted the draft to priya.shah@example.com.')).toBeVisible()
  expect(sent).toEqual([{ id: 'draft-2', body: expect.objectContaining({ action: 'delete' }) }])
})

test('screenshots: the Drafts list, a draft open, a draft being edited, at 720 and 1440 in both themes; nothing scrolls sideways at any check width', async ({ page }) => {
  test.setTimeout(180_000)
  const screens = join(test.info().project.testDir, '..', 'test-results', 'hand-edits')
  await openChat(page)
  await openDrafts(page)

  const shoot = async (name: string) => {
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme })
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: HEIGHT })
        await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
        await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
        await still(page)
        const sideways = await page.evaluate(() =>
          [document.documentElement, ...document.querySelectorAll('.island-scroll, .island-content')]
            .filter((element) => element.scrollWidth > element.clientWidth + 1)
            .map((element) => element.className),
        )
        expect(sideways, `${name} at ${width}, ${scheme}`).toEqual([])
        if (width === 720 || width === 1440) await page.screenshot({ path: join(screens, `${name}-${width}-${scheme}.png`) })
      }
    }
    await page.emulateMedia({ colorScheme: 'light' })
    await page.setViewportSize({ width: 1440, height: HEIGHT })
  }

  await shoot('drafts-list')
  await rows(page).nth(0).click()
  await expect(draftIn(page, 'draft-3')).toBeVisible()
  await shoot('draft-open')
  await button(page, 'Edit').click()
  await field(page, 'Subject').fill('Re: Hiking trip Saturday (and lunch after?)')
  await shoot('draft-editing')
})

const reminders = (page: Page) => page.getByRole('region', { name: 'Reminders' })
const reminderRows = (page: Page) => reminders(page).locator('li[data-row]')
const editOf = (page: Page, text: string) => reminders(page).getByRole('button', { name: `Edit "${text}"`, exact: true })
const inReminders = (page: Page, name: string) => reminders(page).getByRole('button', { name, exact: true })
const reminderField = (page: Page, label: string) => reminders(page).getByLabel(label, { exact: true })

/** Reminders on its Today tab, from the Apps menu of the docked panel. */
async function openReminders(page: Page) {
  await page.getByRole('button', { name: 'Apps' }).click()
  await page.getByRole('menuitem', { name: 'Reminders' }).click()
  await grown(page)
  await expect(reminderRows(page)).toHaveCount(3)
}

test('a reminder edited by hand in its row: a quiet Edit, the form in place, saved; the row at its new place, the focus on it; its line in the chat', async ({ page }) => {
  await openChat(page)
  const sent = actsSent(page, 'reminders')
  await openReminders(page)

  // Where a fine pointer has room, the Edit shows under the pointer, and under the focus.
  const edit = editOf(page, 'Call the dentist')
  await page.mouse.move(0, 0)
  await expect(edit).toHaveCSS('opacity', '0')
  await reminderRows(page).nth(1).hover()
  await expect(edit).toHaveCSS('opacity', '1')
  await page.mouse.move(0, 0)
  await edit.focus()
  await expect(edit).toHaveCSS('opacity', '1')

  await edit.click()
  await expect(reminderField(page, 'Reminder')).toBeFocused()
  await expect(reminderField(page, 'Reminder')).toHaveValue('Call the dentist')
  await expect(reminderField(page, 'Date')).toHaveAttribute('type', 'date')
  await expect(reminderField(page, 'Date')).toHaveValue(/^\d{4}-\d{2}-\d{2}$/)
  await expect(reminderField(page, 'Time')).toHaveAttribute('type', 'time')
  await expect(reminderField(page, 'Time')).toHaveValue('')
  // One row at a time: the other rows' Edit is put away while the form is open.
  await expect(reminders(page).getByRole('button', { name: /^Edit "/ })).toHaveCount(0)
  const day = await reminderField(page, 'Date').inputValue()

  await reminderField(page, 'Reminder').fill('Call the dentist about the crown')
  await reminderField(page, 'Time').fill('18:00')
  await inReminders(page, 'Save').click()

  // After the receipt at 5:00 PM now: third on the list, the focus on its Edit.
  await expect(reminderRows(page).nth(2)).toContainText('Call the dentist about the crown')
  await expect(reminderRows(page).nth(2)).toContainText('at 6:00 PM')
  await expect(editOf(page, 'Call the dentist about the crown')).toBeFocused()
  await expect(page.locator('main').getByText('You changed the reminder "Call the dentist about the crown".')).toBeVisible()
  expect(sent).toEqual([
    {
      id: '2',
      body: expect.objectContaining({
        action: 'edit',
        fields: { text: 'Call the dentist about the crown', date: day, time: '18:00', note: expect.any(String) },
      }),
    },
  ])

  // A day after this week: it leaves Today, and the focus goes to the row in its place.
  await editOf(page, 'Call the dentist about the crown').click()
  await reminderField(page, 'Date').fill('2099-01-01')
  await page.keyboard.press('Enter')
  await expect(reminderRows(page)).toHaveCount(2)
  await expect(reminders(page).getByText('Call the dentist about the crown')).toHaveCount(0)
  await expect(reminders(page).getByRole('button', { name: 'Mark "Submit the receipt" as done' })).toBeFocused()
})

test('a refused reminder edit says why under the form, the focus in its field; Escape and Cancel close it, the focus on Edit; the tick of the row edited waits', async ({ page }) => {
  await openChat(page)
  const sent = actsSent(page, 'reminders')
  await openReminders(page)
  await editOf(page, 'Submit the receipt').click()

  await reminderField(page, 'Reminder').fill('   ')
  await inReminders(page, 'Save').click()
  await expect(reminders(page).getByText('A reminder needs some text.')).toBeVisible()
  await expect(reminderField(page, 'Reminder')).toBeFocused()
  await expect(reminderField(page, 'Reminder')).toHaveAttribute('aria-invalid', 'true')

  await reminderField(page, 'Reminder').fill('Submit the receipt')
  await reminderField(page, 'Date').fill('')
  await inReminders(page, 'Save').click()
  await expect(reminders(page).getByText("That isn't a date.")).toBeVisible()
  await expect(reminderField(page, 'Date')).toBeFocused()

  // The tick of the row being edited takes no press meanwhile.
  const tick = reminders(page).getByRole('button', { name: 'Mark "Submit the receipt" as done' })
  await expect(tick).toHaveAttribute('aria-disabled', 'true')
  await tick.click({ force: true })
  await expect(reminderRows(page)).toHaveCount(3)

  await reminderField(page, 'Date').focus()
  await page.keyboard.press('Escape')
  await expect(reminderField(page, 'Reminder')).toHaveCount(0)
  await expect(editOf(page, 'Submit the receipt')).toBeFocused()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  await editOf(page, 'Submit the receipt').click()
  await reminderField(page, 'Reminder').fill('Something else')
  await inReminders(page, 'Cancel').click()
  await expect(editOf(page, 'Submit the receipt')).toBeFocused()
  await expect(reminderRows(page).nth(2)).toContainText('Submit the receipt')

  // Saved as it is: the form closes, saying nothing.
  await editOf(page, 'Submit the receipt').click()
  await inReminders(page, 'Save').click()
  await expect(reminderField(page, 'Reminder')).toHaveCount(0)
  await expect(editOf(page, 'Submit the receipt')).toBeFocused()
  expect(sent.map((each) => (each.body as { action: string }).action)).toEqual(['edit', 'edit', 'edit'])
})

test('a reminder deleted by hand: the confirm, Escape keeps it, then Delete; the focus on the row in its place, its line in the chat', async ({ page }) => {
  await openChat(page)
  const sent = actsSent(page, 'reminders')
  await openReminders(page)
  await editOf(page, 'Call the dentist').click()

  await inReminders(page, 'Delete').click()
  await expect(reminders(page).getByRole('group', { name: 'Delete this reminder?' })).toBeVisible()
  await expect(inReminders(page, 'Keep it')).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(inReminders(page, 'Delete')).toBeFocused()
  await expect(reminderField(page, 'Reminder')).toBeVisible()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  await inReminders(page, 'Delete').click()
  await reminders(page).getByRole('group', { name: 'Delete this reminder?' }).getByRole('button', { name: 'Delete' }).click()
  await expect(reminderRows(page)).toHaveCount(2)
  await expect(reminders(page).getByText('Call the dentist')).toHaveCount(0)
  await expect(reminders(page).getByRole('button', { name: 'Mark "Submit the receipt" as done' })).toBeFocused()
  await expect(page.locator('main').getByText('You deleted the reminder "Call the dentist".')).toBeVisible()
  expect(sent).toEqual([{ id: '2', body: expect.objectContaining({ action: 'delete' }) }])
})

test("a reminder deleted from its row: the quiet confirm in the row; Escape and a press elsewhere keep it; then Delete", async ({ page }) => {
  await openChat(page)
  const sent = actsSent(page, 'reminders')
  await openReminders(page)
  const deleteOf = reminders(page).getByRole('button', { name: 'Delete "Call the dentist"', exact: true })
  const row = reminderRows(page).filter({ hasText: 'Call the dentist' })
  const height = (await row.boundingBox())?.height ?? 0
  await deleteOf.click()

  // In the row, in place of its controls: the reminder stays in sight, the row one row.
  const confirm = row.getByRole('group', { name: 'Delete this reminder?' })
  await expect(confirm).toBeVisible()
  await expect(confirm).toContainText('Delete?')
  await expect(row).toContainText('Call the dentist')
  expect((await row.boundingBox())?.height).toBe(height)
  await expect(confirm.getByRole('button', { name: 'Keep it' })).toBeFocused()

  await page.keyboard.press('Escape')
  await expect(confirm).toHaveCount(0)
  await expect(deleteOf).toBeFocused()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  await deleteOf.click()
  await expect(confirm).toBeVisible()
  // The row's own tick is off meanwhile: pressed, it neither keeps the confirm nor ticks.
  const tick = row.getByRole('button', { name: 'Mark "Call the dentist" as done' })
  await tick.click({ force: true })
  await expect(confirm).toBeVisible()
  await page.waitForTimeout(300)
  await expect(tick).toBeVisible() // still not done
  await reminders(page).getByText('Submit the receipt').click()
  await expect(confirm).toHaveCount(0)
  await expect(reminderRows(page)).toHaveCount(3)

  await deleteOf.click()
  await confirm.getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(reminderRows(page)).toHaveCount(2)
  await expect(reminders(page).getByText('Call the dentist')).toHaveCount(0)
  await expect(page.locator('main').getByText('You deleted the reminder "Call the dentist".')).toBeVisible()
  expect(sent).toEqual([{ id: '2', body: expect.objectContaining({ action: 'delete' }) }])
})

test('where the island is narrow the Edit of every reminder row is always there', async ({ page }) => {
  await openChat(page)
  await openReminders(page)
  await page.setViewportSize({ width: 390, height: HEIGHT })
  await page.mouse.move(0, 0)
  for (const text of ['Return the library book', 'Call the dentist', 'Submit the receipt']) {
    await expect(editOf(page, text)).toHaveCSS('opacity', '1')
  }
})

test('screenshots: a reminder being edited, its delete confirm and the row confirm, at 720 and 1440 in both themes; nothing scrolls sideways at any check width', async ({ page }) => {
  test.setTimeout(180_000)
  const screens = join(test.info().project.testDir, '..', 'test-results', 'hand-edits')
  await openChat(page)
  await openReminders(page)
  await editOf(page, 'Submit the receipt').click()
  await reminderField(page, 'Reminder').fill('Submit the receipt for the train tickets to Lisbon and back')

  const shoot = async (name: string) => {
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme })
      for (const width of WIDTHS) {
        await page.setViewportSize({ width, height: HEIGHT })
        await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
        await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
        await still(page)
        const sideways = await page.evaluate(() =>
          [document.documentElement, ...document.querySelectorAll('.island-scroll, .island-content')]
            .filter((element) => element.scrollWidth > element.clientWidth + 1)
            .map((element) => element.className),
        )
        expect(sideways, `${name} at ${width}, ${scheme}`).toEqual([])
        if (width === 720 || width === 1440) await page.screenshot({ path: join(screens, `${name}-${width}-${scheme}.png`) })
      }
    }
    await page.emulateMedia({ colorScheme: 'light' })
    await page.setViewportSize({ width: 1440, height: HEIGHT })
  }

  await shoot('reminder-editing')
  await inReminders(page, 'Delete').click()
  await shoot('reminder-delete-confirm')
  await page.keyboard.press('Escape')
  await page.keyboard.press('Escape')
  await reminders(page).getByRole('button', { name: 'Delete "Call the dentist"', exact: true }).click()
  await shoot('reminder-row-delete-confirm')
})
