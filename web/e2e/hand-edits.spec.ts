import { join } from 'node:path'
import type { Page, Request } from '@playwright/test'
import { expect, test } from './fixtures'

// Changes made by hand inside an app: a draft of Mail's Drafts tab opened, read, edited
// and deleted. Against the stand-in (mock/server.mjs), which starts each test afresh with
// three drafts, newest first: a reply to Mark Davies (draft-3), the garden plan to Priya
// (draft-2), and a reply about the boiler (draft-1). Opening and going back send nothing;
// an edit and a delete are the changes, sent by hand (`…/act`).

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

/** The changes the page sends from now on: the item, and the body. */
function actsSent(page: Page): { id: string; body: unknown }[] {
  const sent: { id: string; body: unknown }[] = []
  page.on('request', (request: Request) => {
    const match = /\/v0\/apps\/mail\/items\/([^/]+)\/act$/.exec(new URL(request.url()).pathname)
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

  await rows(page).nth(0).click()
  await expect(heading(page)).toHaveText('Re: Hiking trip Saturday')
  await expect(back(page)).toHaveText('Back to Drafts')
  await expect(island(page).getByText('Draft 1')).toBeVisible()
  await expect(island(page).getByText('To mark.davies@example.com')).toBeVisible()
  await expect(island(page).getByText('A reply to “Re: Hiking trip Saturday”')).toBeVisible()
  // Never the email it answers: only its subject.
  await expect(island(page).getByText('How about 8:00 at the island trailhead')).toHaveCount(0)
  await expect(island(page).getByText('I will bring the map and some coffee.')).toBeVisible()
  await expect(button(page, 'Send')).toHaveCount(0)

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
  await expect(heading(page)).toHaveText('Re: Hiking trip Saturday')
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
  await expect(heading(page)).toBeVisible()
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
  await expect(heading(page)).toBeVisible()
  await shoot('draft-open')
  await button(page, 'Edit').click()
  await field(page, 'Subject').fill('Re: Hiking trip Saturday (and lunch after?)')
  await shoot('draft-editing')
})
