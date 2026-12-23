import type { Page, Request } from '@playwright/test'
import { expect, test } from './fixtures'

// What of a message was pasted goes out with it. The clipboard is the browser's own: the
// text is cut from the field, then pasted back.

const AD = 'We hire a plumber in Leeds. Send your papers to Sam. The job begins in May.'
const field = (page: Page) => page.getByLabel('Message Splash')
const isMessage = (request: Request) => request.method() === 'POST' && request.url().endsWith('/messages')

async function paste(page: Page, text: string) {
  await field(page).fill(text)
  await field(page).press('ControlOrMeta+a')
  await field(page).press('ControlOrMeta+x')
  await expect(field(page)).toHaveValue('')
  await field(page).press('ControlOrMeta+v')
  await expect(field(page)).toHaveValue(text)
}

/** Presses Enter, and gives the body of the message that goes out. */
async function send(page: Page) {
  const sent = page.waitForRequest(isMessage)
  await field(page).press('Enter')
  return (await sent).postDataJSON()
}

const answered = (page: Page) => expect(page.getByRole('button', { name: 'Send' })).toBeVisible()

test('a message says which of its text was pasted: the piece as it stands, never the question', async ({ page }) => {
  await page.goto('/')
  await paste(page, AD)
  await field(page).pressSequentially(' Is it for me?')
  expect(await send(page)).toMatchObject({ text: `${AD} Is it for me?`, pasted: [AD] })
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await answered(page)

  await paste(page, AD)
  const last = ' The job begins in May.'
  for (let key = 0; key < last.length; key++) await field(page).press('Backspace')
  const kept = AD.slice(0, -last.length)
  expect(await send(page)).toMatchObject({ text: kept, pasted: [kept] })
  await answered(page)

  await field(page).pressSequentially('I live in Leeds')
  const typed = await send(page)
  expect(typed.text).toBe('I live in Leeds')
  expect(typed).not.toHaveProperty('pasted')
})

test('a pasted text that Undo brings back is still a pasted one', async ({ page }) => {
  await page.goto('/')
  await paste(page, AD)
  await field(page).press('ControlOrMeta+a')
  await field(page).press('Backspace')
  await expect(field(page)).toHaveValue('')
  await field(page).press('ControlOrMeta+z')
  await expect(field(page)).toHaveValue(AD)
  expect(await send(page)).toMatchObject({ text: AD, pasted: [AD] })
})

test('a stopped message tried again after a reload still says what was pasted', async ({ page }) => {
  await page.goto('/')
  const slow = `Something slow. ${AD}`
  await paste(page, slow)
  await send(page)
  await expect(page.getByText('Part 1.')).toBeVisible()
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('You stopped this answer.')).toBeVisible()
  await page.reload()
  const again = page.waitForRequest(isMessage)
  await page.getByRole('button', { name: 'Try again' }).click()
  expect((await again).postDataJSON()).toMatchObject({ text: slow, pasted: [slow] })
  await page.getByRole('button', { name: 'Stop' }).click()
})

test('a message put back, tried again or kept waiting still says what was pasted', async ({ page }) => {
  await page.goto('/')
  await field(page).fill('Hello')
  await send(page)
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await answered(page)
  const refuse = (status: number, error: string) =>
    page.route('**/v0/threads/*/messages', (route) => route.fulfill({ status, json: { error } }), { times: 1 })

  await refuse(409, 'busy')
  await paste(page, AD)
  await send(page)
  await expect(field(page)).toHaveValue(AD)

  await refuse(400, 'refused')
  expect(await send(page)).toMatchObject({ pasted: [AD] })
  const again = page.waitForRequest(isMessage)
  await page.getByRole('button', { name: 'Try again' }).click()
  expect((await again).postDataJSON()).toMatchObject({ text: AD, pasted: [AD] })
  await answered(page)

  await refuse(409, 'away')
  await paste(page, AD)
  const sent: Request[] = []
  page.on('request', (request) => { if (isMessage(request)) sent.push(request) })
  await field(page).press('Enter')
  // The status says Splash is there, so the line is posted at once.
  await expect.poll(() => sent.length, { timeout: 12_000 }).toBe(2)
  expect(sent.map((request) => request.postDataJSON().pasted)).toEqual([[AD], [AD]])
})
