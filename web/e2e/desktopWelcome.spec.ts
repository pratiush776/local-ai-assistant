import type { Page } from '@playwright/test'
import { test, expect } from './fixtures'
import type { DesktopProfile } from '../src/core/api'
import type { NoteChange, OwnerNote } from '../src/core/meeting'

// Profile refreshes can still be reading a routed response when the last
// assertion succeeds. Drain them before Playwright disposes the request context.
test.afterEach(async ({ page }) => { await page.unrouteAll({ behavior: 'wait' }) })

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const field = (page: Page) => page.getByLabel('Message Splash')
const greeting = (page: Page, name: string) => page.getByRole('heading', { name, exact: true })
async function firstAnswerFinished(page: Page) {
  // The URL updates while Today’s idle Send button can still be visible.
  // Copy answer belongs to the new conversation and appears only once its reply finishes.
  await expect(button(page, 'Copy answer')).toBeVisible()
  await expect(button(page, 'Send')).toBeVisible()
}

async function about(page: Page) {
  await button(page, 'Open apps').click()
  await page.getByRole('menuitem', { name: 'Knowledge' }).click()
  await button(page, 'About me').click()
}

async function personalMac(page: Page, name = '') {
  await page.addInitScript(() => Object.assign(window, { splashDesktop: true }))
  const writes: unknown[] = []
  const actions: NoteChange[] = []
  const notes: OwnerNote[] = []
  let profile: DesktopProfile = { name, meeting: { state: 'skipped', thread_id: null } }
  await page.route('**/v0/profile', route => {
    const request = route.request()
    if (request.method() === 'PUT') {
      const body = request.postDataJSON()
      writes.push(body)
      profile = { ...profile, name: body.name }
    }
    return route.fulfill({ json: profile })
  })
  await page.route('**/v0/day?offset=0&overview=true', async route => {
    const json = await (await route.fetch()).json()
    json.morning.name = profile.name
    json.morning.live = true
    Object.assign(json.morning, { items: [], ideas: [], findings: [], suggested_id: null })
    return route.fulfill({ json })
  })
  await page.route('**/v0/owner', route => route.fulfill({ json: { notes } }))
  await page.route('**/v0/owner/*', route => {
    const change = route.request().postDataJSON() as NoteChange
    const note = notes.find(n => route.request().url().endsWith('/' + n.id))!
    expect(change.revision).toBe(note.revision)
    actions.push(change)
    note.revision++
    if (change.action === 'edit') {
      note.text = change.text!
    } else if (change.action === 'link') {
      note.spaces = [change.space_id!]
    } else {
      notes.splice(notes.indexOf(note), 1)
    }
    return route.fulfill({ json: {} })
  })
  return { writes, actions, notes }
}

test('a new Mac opens on Today with nothing locked, and the first message starts an ordinary chat', async ({ page }) => {
  await personalMac(page)
  const asked: string[] = []
  page.on('request', request => { if (/\/v0\/meeting/.test(request.url())) asked.push(request.url()) })
  await page.goto('/')
  await expect(greeting(page, 'Good morning.')).toBeVisible()
  for (const name of ['Close chats', 'Open apps', 'Settings']) await expect(button(page, name)).toBeVisible()
  await field(page).fill('Get to know me')
  await field(page).press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await firstAnswerFinished(page)
  await expect(button(page, 'Back to Today')).toHaveCount(0)
  await page.goto('/')
  await expect(greeting(page, 'Good morning.')).toBeVisible()
  expect(asked).toEqual([])
})

test('About me shows the saved notes, with corrections, undo, linking and forgetting', async ({ page }) => {
  const { notes, actions } = await personalMac(page, 'Jo')
  const saved = { source: '', revision: 1, state: 'saved' as const, spaces: [], undoable: false }
  notes.push(
    { ...saved, id: 'owner-name', kind: 'name', text: 'Jo' },
    { ...saved, id: 'films', kind: 'also', text: 'I make short films', memory_id: 'memory-42' },
    { ...saved, id: 'project', kind: 'mind', text: 'Edit a short film', memory_id: 'memory-43', undoable: true },
  )
  await page.goto('/today')
  await about(page)
  await expect(page.getByLabel('Preferred name')).toHaveValue('Jo')
  await expect(page.getByRole('article')).toHaveCount(2)
  await expect(page.getByRole('region', { name: 'Get to know me' })).toBeVisible()
  const films = page.getByRole('article', { name: 'Also' })
  await films.getByRole('button', { name: 'Edit' }).click()
  await films.getByLabel('Edit also').fill('I make documentary shorts')
  await films.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('I make documentary shorts')).toBeVisible()
  await page.getByRole('article', { name: 'On your mind' }).getByRole('button', { name: 'Undo' }).click()
  await expect(page.getByText('Edit a short film')).toHaveCount(0)
  await button(page, 'Link to Space').click()
  await button(page, 'Health').click()
  await expect.poll(() => actions.at(-1)?.space_id).toBe('space-1')
  await expect(page.getByText('Linked to 1 Space')).toBeVisible()
  await button(page, 'Forget').click()
  await button(page, 'Forget this note').click()
  await expect(page.getByText('I make documentary shorts')).toHaveCount(0)
  expect(actions.map(a => a.action)).toEqual(['edit', 'undo', 'link', 'forget'])
})

test('the name is changed in Knowledge and in General', async ({ page }) => {
  const { writes } = await personalMac(page, 'Kai')
  await page.goto('/today')
  await expect(greeting(page, 'Good morning, Kai.')).toBeVisible()
  await about(page)
  await expect(page.getByLabel('Preferred name')).toHaveValue('Kai')
  await page.getByLabel('Preferred name').fill('Luz')
  await page.getByLabel('Preferred name').press('Enter')
  await expect(greeting(page, 'Good morning, Luz.')).toBeVisible()
  expect(writes).toEqual([{ name: 'Luz' }])
  await page.keyboard.press('Escape')
  await button(page, 'Settings').click()
  await expect(page.getByRole('dialog', { name: 'Settings' }).getByLabel('Preferred name')).toHaveValue('Luz')
})

test('an old meeting chat goes on as a chat, says its memory and is deleted without a question', async ({ page }) => {
  await personalMac(page)
  const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
  const mark = { meeting: true, memory: 'none' }
  await page.route('**/v0/threads', async route => {
    if (route.request().method() !== 'GET') return route.continue()
    const json = await (await route.fetch()).json()
    for (const thread of json.threads) if (thread.thread_id === id) Object.assign(thread, mark)
    return route.fulfill({ json })
  })
  await page.route('**/v0/threads/' + id, async route => {
    // The stand-in does not know the mark. The backend deletes a marked chat at once.
    if (route.request().method() === 'DELETE') return route.continue({ url: route.request().url() + '?unsaved=discard' })
    return route.fulfill({ json: { ...await (await route.fetch()).json(), ...mark } })
  })
  await page.goto('/c/' + id)
  await field(page).fill('What can I make for lunch?')
  await field(page).press('Enter')
  await firstAnswerFinished(page)
  await button(page, 'Chat details').click()
  await expect(page.getByText('Reviewed notes only')).toBeVisible()
  await page.keyboard.press('Escape')
  const row = page.locator('.chat-row').filter({ has: page.locator('a[aria-current=page]') })
  await row.getByRole('button', { name: 'Chat options' }).click()
  await expect(page.getByRole('menuitem')).toHaveText(['Pin chat', 'Delete'])
  await page.getByRole('menuitem', { name: 'Delete' }).click()
  await expect(page.getByRole('alertdialog').getByRole('button')).toHaveText(['Cancel', 'Delete'])
  await page.getByRole('alertdialog').getByRole('button', { name: 'Delete' }).click()
  await expect(page).toHaveURL(/\/today$/)
})

test('a profile that could not be read and a chat that could not start are tried again', async ({ page }) => {
  await personalMac(page)
  await page.route('**/v0/profile', route => route.fulfill({ status: 503 }), { times: 1 })
  await page.goto('/today')
  await expect(page.getByRole('alert')).toContainText('Couldn’t open your profile')
  await button(page, 'Try again').click()
  await expect(greeting(page, 'Good morning.')).toBeVisible()
  await field(page).fill('What can I make for lunch?')
  await page.route('**/v0/threads', route => route.request().method() === 'POST'
    ? route.fulfill({ status: 503 }) : route.fallback())
  await field(page).press('Enter')
  await expect(page.getByRole('alert')).toContainText('Couldn’t start a chat')
  await expect(field(page)).toHaveValue('What can I make for lunch?')
})

test('General asks the personal Mac for a reset without changing the profile', async ({ page }) => {
  const { writes } = await personalMac(page, 'Taylor')
  const requests: unknown[] = []
  await page.exposeFunction('requestReset', (value: unknown) => requests.push(value))
  await page.addInitScript(() => Object.assign(window, {
    webkit: { messageHandlers: { splashReset: { postMessage: Reflect.get(window, 'requestReset') } } },
  }))
  await page.goto('/today')
  await button(page, 'Settings').click()
  const reset = button(page, 'Reset Splash…')
  await expect(reset).toBeVisible()
  await expect(reset).toHaveAccessibleDescription(/Downloaded models stay installed/)
  expect(requests).toEqual([])
  await reset.click()
  await expect.poll(() => requests).toEqual(['request'])
  // A cancelled native sheet leaves Settings and the current profile intact.
  await expect(page.getByLabel('Preferred name')).toHaveValue('Taylor')
  await expect(reset).toBeEnabled()
  expect(writes).toEqual([])
})

for (const mode of ['browser', 'earlier desktop', 'demo'] as const) {
  test(`General hides the personal reset in the ${mode}`, async ({ page }) => {
    if (mode !== 'browser') await personalMac(page, 'Taylor')
    if (mode !== 'earlier desktop') await page.addInitScript(() => Object.assign(window, {
      webkit: { messageHandlers: { splashReset: { postMessage: () => {} } } },
    }))
    if (mode === 'demo') await page.route('**/v0/status', async route => {
      const response = await route.fetch()
      await route.fulfill({ response, json: { ...await response.json(), demo_at: '2026-12-16T08:48:00' } })
    })
    await page.goto('/today')
    await button(page, 'Settings').click()
    await expect(page.getByRole('heading', { name: 'General', exact: true })).toBeVisible()
    await expect(button(page, 'Reset Splash…')).toHaveCount(0)
  })
}

test('ordinary pages read no profile or notes and have no About me', async ({ page }) => {
  const reads: string[] = []
  page.on('request', request => { if (/\/v0\/(profile|owner)/.test(request.url())) reads.push(request.url()) })
  await page.goto('/today')
  await button(page, 'Settings').click()
  await expect(page.getByRole('dialog', { name: 'Settings' })).toBeVisible()
  await expect(page.getByLabel('Preferred name')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Settings' })).toHaveCount(0)
  await button(page, 'Open apps').click()
  await page.getByRole('menuitem', { name: 'Knowledge' }).click()
  await expect(button(page, 'Spaces')).toBeVisible()
  await expect(button(page, 'About me')).toHaveCount(0)
  expect(reads).toEqual([])
})
