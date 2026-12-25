import { join } from 'node:path'
import type { Locator, Page, Request } from '@playwright/test'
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
const screens = () => join(test.info().project.testDir, '..', 'test-results', 'hand-edits')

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
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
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
  await expect(draftIn(page, 'draft-3').getByText('To mark.davies@example.com', { exact: true })).toBeVisible()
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
  const originalBody = await field(page, 'Body').inputValue()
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
        fields: {
          to: 'priya.shah@example.com',
          subject: 'Garden plan, at last',
          body: 'Hi Priya,\n\nThe plan is in.\n\nSam',
          before_to: 'priya.shah@example.com',
          before_subject: 'Garden plan for spring',
          before_body: originalBody,
        },
      }),
    },
  ])

  await back(page).click()
  await expect(rows(page).nth(0)).toContainText('Garden plan, at last')
})

test('a send Gmail refused says so under the actions, and what Gmail said as a second line, plain and wrapping; the chat is not told', async ({ page }) => {
  await openChat(page)
  await openDrafts(page)
  await rows(page).nth(1).click()
  await button(page, 'Edit').click()
  // The stand-in refuses a send whose subject holds "refused", with a sample of Gmail's words.
  await field(page, 'Subject').fill('Refused plan')
  await button(page, 'Save').click()
  await expect(heading(page)).toHaveText('Refused plan')
  const said = island(page).getByText(/^Gmail said: Message rejected\./)

  for (const width of CONFIRM_WIDTHS) {
    await page.setViewportSize({ width, height: HEIGHT })
    await button(page, 'Send this email').click()
    await button(page, 'Send').click()
    await expect(island(page).getByText("Gmail didn't send it. The draft is kept.")).toBeVisible()
    await expect(said).toBeVisible()
    await expect(said).toContainText('550 5.1.1 The email account that you tried to reach does not exist')
    await expect(said.locator('a')).toHaveCount(0)
    // It wraps inside the island: nothing runs past its edge.
    const fits = await said.evaluate((line) => {
      const box = line.getBoundingClientRect()
      const holder = line.closest('.island')!.getBoundingClientRect()
      return box.right <= holder.right + 0.5 && line.scrollWidth <= line.clientWidth
    })
    expect(fits, `at ${width}`).toBe(true)
    await expect(heading(page)).toHaveText('Refused plan')
    await still(page)
    await said.scrollIntoViewIfNeeded()
    await page.screenshot({ path: join(screens(), `send-refused-${width}-light.png`) })
  }
  // Gmail's words are for the person: on the page only in the island's line, no line of them in the chat.
  await expect(page.getByText(/Message rejected/)).toHaveCount(1)
  await expect(page.getByText(/Message rejected/)).toHaveText(/^Gmail said: /)
})

test('an uncertain send survives reopening and checking Sent never resends the draft', async ({ page }) => {
  const id = await openChat(page)
  const sent = actsSent(page)
  const path = '**/v0/apps/mail/items/draft-2'
  let uncertain = true
  await page.route(path, async (route) => {
    const response = await route.fetch()
    const draft = await response.json()
    await route.fulfill({ response, json: uncertain ? { ...draft, unconfirmed: 'attempt-1' } : draft })
  })
  await page.route(path + '/act', async (route) => {
    const body = route.request().postDataJSON()
    expect(body).toEqual({ action: 'acknowledge_send', text: 'attempt-1', thread_id: id })
    uncertain = false
    await route.fulfill({ json: { changed: [{ kind: 'draft', id: 'draft-2' }], line: null } })
  })

  await openDrafts(page)
  await rows(page).nth(1).click()
  const review = island(page).getByRole('button', { name: 'I checked Sent' })
  await expect(review).toBeVisible()
  await back(page).click()
  await rows(page).nth(1).click()
  await expect(review).toBeVisible()
  await expect(page.locator('#draft-send')).toHaveCount(0)
  expect(sent).toEqual([])
  await review.click()
  await expect(page.locator('#draft-send')).toBeVisible()
  await expect(heading(page)).toHaveText('Garden plan for spring')
  expect(sent).toHaveLength(1)
})

test("Gmail's own confirmation: Send goes at once, Gmail's question takes the foot with Cancel and Send; Cancel sends nothing, Send sends; nothing above the foot moves, and the question keeps the foot's size", async ({ page }) => {
  test.setTimeout(90_000)
  const id = await openChat(page)
  const sent = actsSent(page)
  await openDrafts(page)
  await rows(page).nth(1).click()

  const question = island(page).getByRole('group', { name: /^Send to priya\.shah@example\.com/ })
  const asks = island(page).getByText('Gmail asks: Send this email to priya.shah@example.com?', { exact: true })
  const foot = page.locator('#send-question').locator('xpath=../../..')
  const text = island(page).getByText('Here is the plan for the beds by the fence', { exact: false })
  /** Where the heading, the draft's text and the foot are, and the island's size. */
  const where = async () => {
    await still(page)
    return Promise.all([heading(page), text, foot, page.locator('.island')].map((each) => each.boundingBox()))
  }
  /** Where what is above the foot is, and where the foot starts. */
  const above = async () => {
    const [title, words, footBox] = await where()
    return [title, words, footBox && { x: footBox.x, y: footBox.y, width: footBox.width }]
  }

  // A draft Gmail does not ask about gets the app's own question first: the same block,
  // without Gmail's line, and nothing moves either.
  await page.setViewportSize({ width: 720, height: HEIGHT })
  const unasked = await where()
  await button(page, 'Send this email').click()
  await expect(question).toBeVisible()
  await expect(island(page).getByText(/^Gmail asks:/)).toHaveCount(0)
  expect(await where(), "the app's own question").toEqual(unasked)
  await page.keyboard.press('Escape')
  await expect(question).toBeHidden()

  await button(page, 'Edit').click()
  // The stand-in's Gmail asks its own confirmation of a draft whose subject holds "asks";
  // one holding "refused" too is refused by Gmail once the person answers Send.
  await field(page, 'Subject').fill('Garden plan, Gmail asks, refused')
  await button(page, 'Save').click()
  await expect(heading(page)).toHaveText('Garden plan, Gmail asks, refused')

  for (const width of [1440, 720, 390]) {
    await page.setViewportSize({ width, height: HEIGHT })
    const before = await where()
    const aboveBefore = await above()
    await button(page, 'Send this email').click()
    await expect(question).toBeVisible()
    await expect(asks).toBeVisible()
    await expect(question.getByRole('button', { name: 'Cancel' })).toBeFocused()
    expect(await where(), `the question shown, at ${width}`).toEqual(before)
    if (width !== 1440) await page.screenshot({ path: join(screens(), `gmail-asks-${width}-light.png`) })

    // Escape is Cancel: nothing sent, the draft kept, the foot as it was.
    await page.keyboard.press('Escape')
    await expect(question).toBeHidden()
    await expect(button(page, 'Send this email')).toBeFocused()
    await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
    expect(await where(), `the question cancelled, at ${width}`).toEqual(before)

    // Send: Gmail refuses it, said where the question's words were (as a refusal is said
    // today: Gmail's words wrap, all of them, so only they may make the foot grow, downward).
    await button(page, 'Send this email').click()
    await question.getByRole('button', { name: 'Send' }).click()
    await expect(island(page).getByText("Gmail didn't send it. The draft is kept.")).toBeVisible()
    await expect(island(page).getByText(/^Gmail said: Message rejected\./)).toBeVisible()
    expect(await above(), `the refusal shown, at ${width}`).toEqual(aboveBefore)
    if (width !== 1440) await page.screenshot({ path: join(screens(), `gmail-asks-refused-${width}-light.png`) })
    // The form opened and closed leaves the foot as it started, for the next width.
    await button(page, 'Edit').click()
    await button(page, 'Cancel').click()
    await expect(island(page).getByText("Gmail didn't send it. The draft is kept.")).toHaveCount(0)
  }

  // Gmail's words are for the person, in the foot while it asks: never in the chat.
  await expect(page.getByText(/Send this email to priya\.shah@example\.com\?/)).toHaveCount(0)
  expect(sent.map((each) => (each.body as { action: string }).action)).toEqual(
    ['edit', ...Array(3).fill(['send', 'send_answer', 'send', 'send_answer'])].flat(),
  )
  expect(sent[2]).toEqual({ id: 'draft-2', body: { action: 'send_answer', thread_id: id, text: expect.any(String), fields: { answer: 'cancel' } } })

  // Left while Gmail asks (back to the list), the question is declined: nothing sent, the
  // draft kept and free again; opened again, Send asks again.
  await button(page, 'Edit').click()
  await field(page, 'Subject').fill('Garden plan, Gmail asks')
  await button(page, 'Save').click()
  await expect(heading(page)).toHaveText('Garden plan, Gmail asks')
  const fromHere = sent.length
  await button(page, 'Send this email').click()
  await expect(asks).toBeVisible()
  await back(page).click()
  await expect(rows(page)).toHaveCount(3)
  await expect
    .poll(() => sent.slice(fromHere).map((each) => each.body))
    .toEqual([
      expect.objectContaining({ action: 'send' }),
      { action: 'send_answer', thread_id: id, text: expect.any(String), fields: { answer: 'cancel' } },
    ])
  await rows(page).nth(0).click()
  await expect(heading(page)).toHaveText('Garden plan, Gmail asks')
  await button(page, 'Send this email').click()
  await expect(asks).toBeVisible()
  await expect(island(page).getByText('This email is already being sent.')).toHaveCount(0)

  // Answered Send, it is sent: gone from the drafts, its line in the chat.
  await question.getByRole('button', { name: 'Send' }).click()
  await expect(page.locator('main').getByText('You sent the email to priya.shah@example.com.')).toBeVisible()
  await expect(rows(page)).toHaveCount(2)

  // A draft Gmail was marked to ask about and did not ("quiet", in the stand-in): sent at
  // the one press, and the island says once that Splash will ask itself next time.
  await rows(page).nth(1).click()
  await button(page, 'Edit').click()
  await field(page, 'Subject').fill('Boiler service, Gmail asks, quiet')
  await button(page, 'Save').click()
  await expect(heading(page)).toHaveText('Boiler service, Gmail asks, quiet')
  const quietFrom = sent.length
  await button(page, 'Send this email').click()
  const note = "Sent. Gmail didn't ask to confirm this time, so Splash will ask you itself before the next send."
  await expect(island(page).getByText(note)).toBeVisible()
  await expect(rows(page)).toHaveCount(1)
  await expect(question).toBeHidden()
  expect(sent.slice(quietFrom).map((each) => (each.body as { action: string }).action)).toEqual(['send'])
  await expect(page.getByText(note)).toHaveCount(1)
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

  // Opening and dismissing the drawer leaves the unsaved form in place.
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
  await expect(page.getByRole('menuitem', { name: 'Mail' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(field(page, 'Body')).toHaveValue('Changed my mind.')

  // Either way of switching apps asks before dropping the edit.
  for (const source of ['title', 'sidebar']) {
    if (source === 'title') {
      await button(page, 'Switch app, current: Mail').click()
      await page.getByRole('menuitemradio', { name: 'Clock' }).click()
    } else {
      await page.getByRole('button', { name: 'Apps', exact: true }).click()
      await page.getByRole('menuitem', { name: 'Clock' }).click()
    }
    await expect(button(page, 'Keep editing')).toBeFocused()
    await button(page, 'Keep editing').click()
    await expect(field(page, 'Body')).toHaveValue('Changed my mind.')
  }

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

test('a draft deleted by hand: the confirm in place, Escape keeps it, then Delete; back on the list without it, the focus on the row in its place, its line in the chat', async ({ page }) => {
  await openChat(page)
  const sent = actsSent(page)
  await openDrafts(page)
  await rows(page).nth(1).click()

  // In place: Delete itself, filled, takes the focus; Cancel where Edit was; Send off;
  // nothing in the foot or above it moves, and no question is drawn.
  const foot = [button(page, 'Send this email'), button(page, 'Edit'), button(page, 'Delete'), heading(page)]
  await still(page)
  const before = await Promise.all(foot.map((each) => each.boundingBox()))
  await button(page, 'Delete').click()
  const confirm = island(page).getByRole('group', { name: 'Delete this draft?' })
  await expect(confirm).toBeVisible()
  await expect(island(page).getByRole('heading', { name: 'Delete this draft?' })).toHaveCount(0)
  await expect(button(page, 'Delete')).toBeFocused()
  await expect(button(page, 'Send this email')).toHaveAttribute('aria-disabled', 'true')
  await expect(button(page, 'Edit')).toHaveCount(0)
  const during = [button(page, 'Send this email'), button(page, 'Cancel'), button(page, 'Delete'), heading(page)]
  expect(await Promise.all(during.map((each) => each.boundingBox()))).toEqual(before)
  await page.keyboard.press('Escape')
  await expect(confirm).toHaveCount(0)
  await expect(button(page, 'Delete')).toBeFocused()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await button(page, 'Delete').click()
  await button(page, 'Cancel').click()
  await expect(confirm).toHaveCount(0)
  await expect(button(page, 'Edit')).toBeVisible()

  await button(page, 'Delete').click()
  await confirm.getByRole('button', { name: 'Delete' }).click()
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
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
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
      id: 'reminder-2',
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

test('a reminder deleted by hand: the confirm in place, Escape keeps it, then Delete; the focus on the row in its place, its line in the chat', async ({ page }) => {
  await openChat(page)
  const sent = actsSent(page, 'reminders')
  await openReminders(page)
  await editOf(page, 'Call the dentist').click()

  const remove = inReminders(page, 'Delete')
  await remove.scrollIntoViewIfNeeded()
  await still(page)
  const before = await Promise.all([remove.boundingBox(), inReminders(page, 'Cancel').boundingBox()])
  await remove.click()
  // Delete itself, filled, takes the focus; Save is off; nothing moves.
  await expect(reminders(page).getByRole('group', { name: 'Delete this reminder?' })).toBeVisible()
  await expect(remove).toBeFocused()
  await expect(inReminders(page, 'Save')).toHaveAttribute('aria-disabled', 'true')
  expect(await Promise.all([remove.boundingBox(), inReminders(page, 'Cancel').boundingBox()])).toEqual(before)
  await page.keyboard.press('Escape')
  await expect(remove).toBeFocused()
  await expect(reminders(page).getByRole('group', { name: 'Delete this reminder?' })).toHaveCount(0)
  await expect(reminderField(page, 'Reminder')).toBeVisible()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  await remove.click()
  await reminders(page).getByRole('group', { name: 'Delete this reminder?' }).getByRole('button', { name: 'Delete' }).click()
  await expect(reminderRows(page)).toHaveCount(2)
  await expect(reminders(page).getByText('Call the dentist')).toHaveCount(0)
  await expect(reminders(page).getByRole('button', { name: 'Mark "Submit the receipt" as done' })).toBeFocused()
  await expect(page.locator('main').getByText('You deleted the reminder "Call the dentist".')).toBeVisible()
  expect(sent).toEqual([{ id: 'reminder-2', body: expect.objectContaining({ action: 'delete' }) }])
})

/**
 * The box of every row of `list`, and of its first `cells` cells (the text, before the
 * controls), and of the controls' cell of the row at `confirming`, rounded to the pixel.
 */
function layout(list: Locator, cells: number, confirming: number) {
  return list.evaluateAll(
    (items, [cells, confirming]) =>
      items.map((item, at) =>
        [item, ...[...item.children].slice(0, at === confirming ? cells + 1 : cells)].map((each) => {
          const box = each.getBoundingClientRect()
          return [box.x, box.y, box.width, box.height].map(Math.round)
        }),
      ),
    [cells, confirming],
  )
}

/** Each check width the confirm is drawn at: a filled bin and a cross at both. */
const CONFIRM_WIDTHS = [720, 390]

test("a reminder deleted from its row: a filled bin and a cross in the controls' place, no words, nothing moves; Escape, the cross and a press elsewhere keep it; then Delete", async ({ page }) => {
  await openChat(page)
  const sent = actsSent(page, 'reminders')
  await openReminders(page)
  const deleteOf = reminders(page).getByRole('button', { name: 'Delete "Call the dentist"', exact: true })
  const row = reminderRows(page).filter({ hasText: 'Call the dentist' })
  const confirm = row.getByRole('group', { name: 'Delete this reminder?' })
  const remove = confirm.getByRole('button', { name: 'Delete', exact: true })
  const keep = confirm.getByRole('button', { name: 'Keep it', exact: true })

  for (const width of CONFIRM_WIDTHS) {
    await page.setViewportSize({ width, height: HEIGHT })
    await still(page)
    // The rows, their text and the confirming row's controls: the same boxes before and
    // during (the number, the tick and the text are a row's first three cells).
    const before = await layout(reminderRows(page), 3, 1)
    await deleteOf.click()
    await expect(confirm).toBeVisible()
    await expect(remove).toBeFocused()
    expect(await layout(reminderRows(page), 3, 1), `at ${width}`).toEqual(before)
    // No words in sight: the Delete is a bin at every width, in the two icons' width.
    const drawn = await confirm.evaluate((group) => {
      const walker = document.createTreeWalker(group, NodeFilter.SHOW_TEXT)
      const seen: string[] = []
      for (let text = walker.nextNode(); text !== null; text = walker.nextNode()) {
        const holder = text.parentElement
        if (holder && !holder.closest('.sr-only') && holder.checkVisibility()) seen.push(text.textContent ?? '')
      }
      return seen.join('').trim()
    })
    expect(drawn, `at ${width}`).toBe('')
    await expect(remove.locator('svg')).toBeVisible()
    expect((await remove.boundingBox())!.width, `at ${width}`).toBe((await keep.boundingBox())!.width)
    await expect(row).toContainText('Call the dentist')
    await page.screenshot({ path: join(screens(), `reminder-row-confirm-${width}-light.png`) })

    await keep.click()
    await expect(confirm).toHaveCount(0)
    await expect(deleteOf).toBeFocused()
    expect(await layout(reminderRows(page), 3, 1), `after, at ${width}`).toEqual(before)
  }
  await page.setViewportSize({ width: 1440, height: HEIGHT })

  await deleteOf.click()
  await page.keyboard.press('Escape')
  await expect(confirm).toHaveCount(0)
  await expect(deleteOf).toBeFocused()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')

  // A held Enter opens it and goes no further: deleting takes a second, separate press.
  await deleteOf.focus()
  await page.keyboard.down('Enter')
  await expect(remove).toBeFocused()
  await page.keyboard.down('Enter')
  await page.keyboard.down('Enter')
  await page.keyboard.up('Enter')
  await page.waitForTimeout(300)
  await expect(confirm).toBeVisible()
  await expect(reminderRows(page)).toHaveCount(3)
  expect(sent).toEqual([])
  await page.keyboard.press('Escape')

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
  expect(sent).toEqual([{ id: 'reminder-2', body: expect.objectContaining({ action: 'delete' }) }])
})

test("an event's row confirm in a list of one day: its column of controls does not widen, and no row moves", async ({ page }) => {
  await openChat(page)
  const sent = actsSent(page, 'calendar')
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Calendar' }).click()
  await grown(page)
  const calendar = page.getByRole('region', { name: 'Calendar' })
  await calendar.getByRole('group', { name: 'Lists' }).getByRole('button', { name: 'Tomorrow', exact: true }).click()
  const eventRows = calendar.locator('li[data-row]')
  await expect(eventRows).toHaveCount(3)
  const deleteOf = calendar.getByRole('button', { name: 'Delete "Lunch with Sarah"', exact: true })
  const confirm = calendar.getByRole('group', { name: 'Delete this event?' })

  for (const width of CONFIRM_WIDTHS) {
    await page.setViewportSize({ width, height: HEIGHT })
    await still(page)
    // The rows, their time and title cells, and the confirming row's controls: the same
    // boxes before, during and after.
    const before = await layout(eventRows, 2, 1)
    await deleteOf.click()
    await expect(confirm).toBeVisible()
    await expect(confirm.getByRole('button', { name: 'Delete', exact: true })).toBeFocused()
    expect(await layout(eventRows, 2, 1), `at ${width}`).toEqual(before)
    await page.screenshot({ path: join(screens(), `event-row-confirm-${width}-light.png`) })
    await page.keyboard.press('Escape')
    await expect(confirm).toHaveCount(0)
    await expect(deleteOf).toBeFocused()
    expect(await layout(eventRows, 2, 1), `after, at ${width}`).toEqual(before)
  }
  expect(sent).toEqual([])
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


test('a second window keeps its unsaved draft when the first saved a newer version', async ({ page, context }) => {
  await openChat(page)
  const other = await context.newPage()
  await other.goto(page.url())
  for (const tab of [page, other]) {
    await openDrafts(tab)
    await rows(tab).nth(1).click()
    await expect(heading(tab)).toHaveText('Garden plan for spring')
    await button(tab, 'Edit').click()
  }
  await field(other, 'Body').fill('Keep my unsaved changes.')
  await field(page, 'Body').fill('Saved in the first window.')
  await button(page, 'Save').click()
  await expect(island(page).getByText('Saved in the first window.')).toBeVisible()
  await button(other, 'Save').click()
  await expect(island(other)).toContainText('This draft changed elsewhere.')
  await expect(field(other, 'Body')).toHaveValue('Keep my unsaved changes.')
  await button(other, 'Cancel').click()
  await expect(island(other).getByText('Saved in the first window.')).toBeVisible()
  await other.close()
})
