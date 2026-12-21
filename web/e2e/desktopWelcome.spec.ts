import type { Page } from '@playwright/test'
import { test, expect } from './fixtures'
import type { DesktopProfile } from '../src/core/api'
import type { Draft, IntroField, NoteChange, OwnerNote, Reflection, ReviewTime } from '../src/core/meeting'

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

async function personalMac(page: Page, name?: string) {
  await page.addInitScript(() => Object.assign(window, { splashDesktop: true }))
  const writes: unknown[] = []
  const actions: NoteChange[] = []
  const chats = new Set<string>()
  const notes: OwnerNote[] = []
  let waiting = true
  let profile: DesktopProfile = { name: name ?? '', onboarded: name !== undefined }
  await page.route('**/v0/profile', route => {
    const request = route.request()
    if (request.method() === 'PUT') {
      const body = request.postDataJSON()
      writes.push(body)
      profile = { name: body.name, onboarded: true }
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
  await page.route('**/v0/meeting', async route => {
    expect(route.request().method()).toBe('POST')
    expect(route.request().postDataJSON()).toEqual({ guided: true })
    const json = await (await page.request.post('/v0/threads')).json()
    chats.add(json.thread_id)
    profile.onboarded = true
    return route.fulfill({ json })
  })
  await page.route('**/v0/threads', async route => {
    if (route.request().method() !== 'GET') return route.continue()
    const json = await (await route.fetch()).json()
    for (const thread of json.threads) {
      if (chats.has(thread.thread_id)) Object.assign(thread, { meeting: true, memory: 'pending' })
    }
    return route.fulfill({ json })
  })
  await page.route('**/v0/threads/*', async route => {
    const request = route.request()
    if (request.method() !== 'GET' || !chats.has(request.url().split('/').at(-1)!)) return route.continue()
    const json = await (await route.fetch()).json()
    if (!json.running && json.turns.length) for (const note of notes) note.turn_id ??= json.turns[0].turn_id
    return route.fulfill({ json: { ...json, meeting: true } })
  })
  await page.route('**/v0/meeting/*', route => {
    const ready = notes.filter(n => n.turn_id)
    if (ready.length && waiting) {
      waiting = false
      return route.fulfill({ json: { meeting: true, busy: true, notes: [] } })
    }
    return route.fulfill({ json: { meeting: true, busy: false, notes: ready } })
  })
  await page.route('**/v0/owner', route => route.fulfill({ json: { notes: notes.filter(n => n.state === 'saved') } }))
  await page.route('**/v0/owner/*', route => {
    const change = route.request().postDataJSON() as NoteChange
    const note = notes.find(n => route.request().url().endsWith('/' + n.id))!
    expect(change.revision).toBe(note.revision)
    actions.push(change)
    note.revision++
    if (change.action === 'save' || change.action === 'edit') {
      if (change.text) note.text = change.text
      note.state = 'saved'
      note.memory_id = 'memory-42'
    } else if (change.action === 'link') {
      note.spaces = [change.space_id!]
    } else {
      if (note.kind === 'name') profile.name = ''
      notes.splice(notes.indexOf(note), 1)
    }
    return route.fulfill({ json: {} })
  })
  return { writes, actions, chats, notes, profile }
}

test('a first conversation uses the composer, keeps a draft on skip and never repeats after relaunch', async ({ page }, info) => {
  const { writes, chats } = await personalMac(page)
  await page.goto('/today')
  await expect(greeting(page, 'Hi, I’m Splash.')).toBeVisible()
  await expect(page.getByText('What should I call you?', { exact: true })).toBeVisible()
  await expect(page.getByText('This chat stays on your Mac. You’ll choose what I remember.')).toBeVisible()
  await expect(field(page)).toBeFocused()
  await expect(button(page, 'Chats')).toBeVisible()
  await expect(page.getByLabel('Preferred name')).toHaveCount(0)
  await expect(page.getByRole('switch', { name: 'Prepare my day' })).toHaveCount(0)
  await page.evaluate(() => document.fonts.ready)
  for (const [width, height] of [[1320, 864], [420, 488]]) {
    await page.setViewportSize({ width, height })
    await page.emulateMedia({ colorScheme: width > 420 ? 'light' : 'dark' })
    await expect(button(page, 'Explore on my own')).toBeInViewport()
    await expect(field(page)).toBeInViewport()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: info.outputPath('welcome-' + width + '.png') })
  }
  await field(page).fill('Help me make dinner')
  expect(writes).toEqual([])
  expect(chats.size).toBe(0)
  await button(page, 'Explore on my own').click()
  await expect(greeting(page, 'Good morning.')).toBeVisible()
  await expect(field(page)).toHaveValue('Help me make dinner')
  expect(writes).toEqual([{ name: '', prepare: false }])
  await page.reload()
  await expect(greeting(page, 'Good morning.')).toBeVisible()
  await expect(button(page, 'Explore on my own')).toHaveCount(0)
})

test('introductory receipts open Knowledge only on request, with corrections, dismissal, undo and explicit linking', async ({ page }, info) => {
  const { notes, actions, chats } = await personalMac(page)
  notes.push(
    { id: 'films', kind: 'interest', text: 'I make short films', source: 'I make little films', revision: 1, state: 'pending' },
    { id: 'project', kind: 'project', text: 'Edit a short film', source: 'Edit a short film', revision: 1, state: 'pending' },
    { id: 'name', kind: 'name', text: 'Jo', source: 'Call me Jo', revision: 1, state: 'saved', undoable: true },
    { id: 'next', kind: 'tomorrow', text: 'Edit the opening', detail: 'Keep the first shot.', source: 'Try tomorrow',
      day: '2026-12-19', revision: 1, state: 'saved' },
  )
  await page.goto('/today')
  await field(page).fill('Call me Jo. I make little films. Edit a short film. Try tomorrow.')
  await field(page).press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  expect(chats.size).toBe(1)
  await expect(button(page, 'Review 2 notes')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('region', { name: 'Knowledge' })).toHaveCount(0)
  await expect(button(page, 'Tomorrow · Review')).toBeVisible()
  await button(page, 'Undo').click()
  await expect(page.getByText('Name saved')).toHaveCount(0)
  await button(page, 'Tomorrow · Review').click()
  await expect(page.getByText('Keep the first shot.')).toBeVisible()
  await expect(page.getByText('I make short films')).toHaveCount(0)
  await button(page, 'Done').click()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await button(page, 'Review 2 notes').click()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await page.waitForFunction(() => document.querySelector('.island')?.getAnimations({ subtree: true })
    .every(a => !(a instanceof CSSTransition) || a.playState !== 'running'))
  await page.screenshot({ path: info.outputPath('review.png') })
  await page.setViewportSize({ width: 420, height: 488 })
  const project = page.getByRole('article', { name: 'Project' })
  await project.getByRole('button', { name: 'Dismiss' }).scrollIntoViewIfNeeded()
  await expect(project.getByRole('button', { name: 'Dismiss' })).toBeInViewport()
  await page.screenshot({ path: info.outputPath('review-narrow.png') })
  await page.setViewportSize({ width: 1280, height: 720 })
  const interest = page.getByRole('article', { name: 'Interest' })
  await interest.getByRole('button', { name: 'Edit' }).click()
  await interest.getByLabel('Edit interest').fill('I make documentary shorts')
  await interest.getByRole('button', { name: 'Save' }).click()
  await page.getByRole('article', { name: 'Project' }).getByRole('button', { name: 'Dismiss' }).click()
  await expect(button(page, 'Review 1 note')).toHaveCount(0)
  await button(page, 'About me').click()
  await expect(page.getByText('I make documentary shorts')).toBeVisible()
  await page.screenshot({ path: info.outputPath('about.png') })
  await button(page, 'Link to Space').click()
  await button(page, 'Health').click()
  await expect.poll(() => actions.at(-1)?.space_id).toBe('space-1')
  await expect(page.getByText('Linked to 1 Space')).toBeVisible()
  await button(page, 'Forget').click()
  await button(page, 'Forget this note').click()
  await expect(page.getByText('I make documentary shorts')).toHaveCount(0)
  expect(actions.map(a => a.action)).toEqual(['undo', 'save', 'dismiss', 'link', 'forget'])
  await page.keyboard.press('Escape')
  await button(page, 'Back to Today').click()
  await expect(greeting(page, 'Good morning.')).toBeVisible()
})

test('existing profile can opt in from Knowledge, update General and start an introduction from another chat', async ({ page }) => {
  const { writes, chats } = await personalMac(page, 'Kai')
  await page.goto('/today')
  await expect(greeting(page, 'Good morning, Kai.')).toBeVisible()
  await about(page)
  await expect(page.getByLabel('Preferred name')).toHaveValue('Kai')
  await page.getByLabel('Preferred name').fill('Luz')
  await page.getByLabel('Preferred name').press('Enter')
  await expect(greeting(page, 'Good morning, Luz.')).toBeVisible()
  await button(page, 'Get to know me').click()
  await expect(greeting(page, 'Let’s get to know each other.')).toBeVisible()
  await expect(page.getByText('Hi Luz. What’s taking up most of your time lately?')).toBeVisible()
  await button(page, 'Back to Today').click()
  await expect(greeting(page, 'Good morning, Luz.')).toBeVisible()
  expect(writes).toEqual([{ name: 'Luz' }])
  await button(page, 'Settings').click()
  await expect(page.getByLabel('Preferred name')).toHaveValue('Luz')
  await page.keyboard.press('Escape')
  await field(page).fill('Help me write a story about someone saying get to know me.')
  await field(page).press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await firstAnswerFinished(page)
  expect(chats.size).toBe(0)
  const original = page.url()
  await field(page).fill('Get to know me')
  await field(page).press('Enter')
  await expect(button(page, 'Back to Today')).toBeVisible()
  expect(page.url()).not.toBe(original)
  expect(chats.size).toBe(1)
  await page.reload()
  await expect(button(page, 'Back to Today')).toBeVisible()
  expect(writes).toEqual([{ name: 'Luz' }])
})

test('failed first send preserves the message and the resulting introduction bypasses general memory actions', async ({ page }) => {
  const { chats } = await personalMac(page)
  await page.route('**/v0/meeting', route => route.fulfill({ status: 503 }), { times: 1 })
  await page.goto('/today')
  await field(page).fill('What can I make for lunch?')
  await field(page).press('Enter')
  await expect(page.getByRole('alert')).toContainText('Couldn’t start a chat')
  await expect(field(page)).toHaveValue('What can I make for lunch?')
  expect(chats.size).toBe(0)
  await field(page).press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await firstAnswerFinished(page)
  const row = page.locator('.chat-row').filter({ has: page.locator('a[aria-current=page]') })
  await row.getByRole('button', { name: 'Chat options' }).click()
  await expect(page.getByRole('menuitem')).toHaveText(['Pin chat', 'Delete'])
  await page.getByRole('menuitem', { name: 'Delete' }).click()
  await expect(page.getByRole('alertdialog').getByRole('button')).toHaveText(['Cancel', 'Delete'])
})

test('profile and skip errors can be retried without losing the message', async ({ page }) => {
  const { writes } = await personalMac(page)
  await page.route('**/v0/profile', route => route.fulfill({ status: 503 }), { times: 1 })
  await page.goto('/today')
  await button(page, 'Try again').click()
  await field(page).fill('Hello')
  await page.route('**/v0/profile', route => route.fulfill({ status: 503 }), { times: 1 })
  await button(page, 'Explore on my own').click()
  await expect(page.getByRole('alert')).toContainText('Couldn’t save')
  await expect(field(page)).toHaveValue('Hello')
  await button(page, 'Explore on my own').click()
  await expect(greeting(page, 'Good morning.')).toBeVisible()
  expect(writes).toEqual([{ name: '', prepare: false }])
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

test('ordinary pages skip desktop onboarding, note collection and About me', async ({ page }) => {
  const reads: string[] = []
  page.on('request', request => { if (/\/v0\/(profile|meeting|owner)/.test(request.url())) reads.push(request.url()) })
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

/** A guided conversation on a fresh Mac. The regular fixtures above cover earlier, unguided chats. */
async function guidedIntroduction(page: Page) {
  const { profile, chats, actions, writes } = await personalMac(page)
  const draft: Draft = {
    state: 'active', revision: 3, next: 'preference', waiting: true,
    notes: [
      { kind: 'name', text: 'Jo', turn_id: 'first' },
      { kind: 'project', text: 'Editing a short film', turn_id: 'first' },
      { kind: 'routine', text: 'Editing in the morning', turn_id: 'first' },
    ],
  }
  const finished: { revision: number; mode: ReviewTime; selected: IntroField[] }[] = []
  const reviews: { mode: ReviewTime }[] = []
  let reflection: Reflection = { mode: null, state: 'none', count: 0 }
  await page.route('**/v0/meeting/*', route => {
    const id = route.request().url().split('/').at(-1)!
    expect(chats.has(id)).toBe(true)
    if (!finished.length) profile.resume = id
    const guide = finished.length ? { state: 'finished' } : draft
    return route.fulfill({ json: { meeting: true, busy: false, notes: [], guide, reflection } })
  })
  await page.route('**/v0/meeting/*/finish', route => {
    expect(route.request().method()).toBe('POST')
    const choice = route.request().postDataJSON()
    finished.push(choice)
    delete profile.resume
    profile.name = choice.selected.includes('name') ? 'Jo' : ''
    reflection = { mode: choice.mode, state: choice.mode === 'skip' ? 'skipped' : 'queued', count: 0 }
    return route.fulfill({ json: reflection })
  })
  await page.route('**/v0/meeting/*/review', route => {
    expect(route.request().method()).toBe('POST')
    const choice = route.request().postDataJSON()
    reviews.push(choice)
    reflection = { mode: choice.mode, state: choice.mode === 'skip' ? 'skipped' : 'queued', count: 0 }
    return route.fulfill({ json: reflection })
  })
  await page.goto('/today')
  await expect(page.getByText('What should I call you?', { exact: true })).toBeVisible()
  await field(page).fill('I’m Jo. I’m editing a short film, usually in the morning.')
  await field(page).press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await firstAnswerFinished(page)
  await expect(button(page, 'Review and finish')).toBeEnabled()
  return {
    chats, finished, reviews, actions, writes,
    update(state: 'running' | 'ready') {
      reflection = { mode: 'now', state, count: state === 'ready' ? 1 : 0 }
    },
  }
}

test('Finish later resumes the same introduction at launch and accepts a subset without extra learning', async ({ page }) => {
  const { chats, finished, reviews, actions, writes } = await guidedIntroduction(page)
  const thread = page.url()
  await button(page, 'Finish later').click()
  await expect(page).toHaveURL(/\/today$/)
  await expect(page.getByRole('link', { name: 'Continue introduction' })).toBeVisible()
  await page.reload()
  await expect(page).toHaveURL(thread)
  await page.goto('/')
  await expect(page).toHaveURL(thread)
  expect(chats.size).toBe(1)
  await button(page, 'Review and finish').click()
  const dialog = page.getByRole('dialog', { name: 'What should I remember?' })
  await expect(dialog.getByRole('radio', { name: 'Skip review' })).toBeChecked()
  await expect(dialog.getByRole('status')).toContainText('only the details')
  await dialog.getByRole('checkbox', { name: /Your day/ }).uncheck()
  expect(finished).toEqual([])
  await button(page, 'Save and finish').click()
  await expect(page.getByText('Introduction complete', { exact: true })).toBeVisible()
  expect(finished).toEqual([{ revision: 3, mode: 'skip', selected: ['name', 'project'] }])
  expect(reviews).toEqual([])
  expect(actions).toEqual([])
  expect(writes).toEqual([])
  await button(page, 'Back to Today').click()
  await expect(greeting(page, 'Good morning, Jo.')).toBeVisible()
  await page.reload()
  await expect(greeting(page, 'Good morning, Jo.')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Continue introduction' })).toHaveCount(0)
})

test('on a small screen overnight review can start now and reports progress without reopening', async ({ page }, info) => {
  const { finished, reviews, update } = await guidedIntroduction(page)
  await page.setViewportSize({ width: 375, height: 560 })
  await button(page, 'Review and finish').click()
  const dialog = page.getByRole('dialog', { name: 'What should I remember?' })
  await expect(dialog).toBeInViewport()
  await dialog.getByRole('checkbox', { name: /Your focus/ }).uncheck()
  await dialog.getByText('Now', { exact: true }).click()
  await expect(dialog.getByRole('status')).toContainText('keep chatting')
  await dialog.getByText('Overnight', { exact: true }).click()
  await expect(dialog.getByRole('radio', { name: 'Overnight' })).toBeChecked()
  await expect(dialog.getByRole('status')).toContainText('3 am')
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
  await button(page, 'Save and finish').scrollIntoViewIfNeeded()
  await expect(button(page, 'Save and finish')).toBeInViewport()
  await page.screenshot({ path: info.outputPath('guided-review-mobile.png'), animations: 'disabled' })
  await button(page, 'Save and finish').click()
  await expect(page.getByText('Review scheduled for 3 am')).toBeVisible()
  expect(finished).toEqual([{ revision: 3, mode: 'overnight', selected: ['name', 'routine'] }])
  await button(page, 'Review now').click()
  await expect(page.getByText('Review starts when idle')).toBeVisible()
  expect(reviews).toEqual([{ mode: 'now' }])
  update('running')
  await expect(page.getByText('Looking for more details…')).toBeVisible({ timeout: 8_000 })
  await expect(button(page, 'Cancel review')).toBeVisible()
  update('ready')
  await expect(button(page, 'Review 1 more')).toBeVisible({ timeout: 8_000 })
  await expect(button(page, 'Cancel review')).toHaveCount(0)
})
