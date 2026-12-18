import type { Page } from '@playwright/test'
import { expect, test, VOICE_ON, voiceOn } from './fixtures'
import { asked, reminder, sse } from '../tests/helpers'
import type { Part } from '../src/core/types'

test.use({
  permissions: ['microphone'],
  launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
})

const token = 'sample-private-session'
const tid = 'disposable-private-thread'
const message = 'A disposable example for the privacy test'
const ask = reminder('consent', { warning: 'The reminder will stay after this chat ends.' })
const image = { id: 'original', kind: 'image', media_type: 'image/png' }
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64')

async function privateServer(page: Page, prompt = message) {
  const seen: string[] = []
  let turns: { user: string, turn_id: string, parts: Part[], stopped: null, user_attachments?: typeof image[] }[] = []
  await page.route('**/v0/private', async route => {
    const req = route.request()
    seen.push(req.method())
    if (req.method() === 'POST') {
      turns = []
      return route.fulfill({ status: 201, json: { thread_id: tid, token } })
    }
    expect(req.headers()['x-splash-private']).toBe(token)
    if (req.method() === 'PATCH') expect(req.postDataJSON()).toEqual({ knowledge: true })
    return route.fulfill({ status: 204 })
  })
  await page.route('**/v0/threads/' + tid + '**', async route => {
    const req = route.request()
    expect(req.headers()['x-splash-private']).toBe(token)
    if (req.url().endsWith('/attachments')) {
      seen.push('upload')
      return route.fulfill({ status: 201, json: image })
    }
    if (req.url().endsWith('/attachments/original')) {
      seen.push('image')
      return route.fulfill({ contentType: 'image/png', body: png })
    }
    if (req.url().includes('/speech?')) {
      seen.push('speech')
      return route.fulfill({ status: 204 })
    }
    if (req.url().endsWith('/messages')) {
      expect(req.postDataJSON()).toMatchObject({ text: prompt, screen: null })
      turns = [{ user: prompt, turn_id: 'one', parts: [asked(ask)], stopped: null }]
      if (req.postDataJSON().attachments) {
        expect(req.postDataJSON().attachments).toEqual([image.id])
        turns[0].user_attachments = [image]
      }
      return route.fulfill({ contentType: 'text/event-stream', body:
        sse(1, 'turn', { turn_id: 'one' }) + sse(2, 'decision', ask) + sse(3, 'done', { stopped: null }) })
    }
    if (req.url().endsWith('/decisions/consent')) {
      expect(req.postDataJSON()).toEqual({ answer: 'no' })
      turns[0].parts = [asked(ask, 'declined')]
      return route.fulfill({ contentType: 'text/event-stream', body:
        sse(1, 'outcome', { request_id: 'consent', outcome: 'declined' }) + sse(2, 'done', { stopped: null }) })
    }
    return route.fulfill({ json: {
      thread_id: tid, turns, title: '', running: false, naming: false, deleting: false, memory: 'none',
    } })
  })
  await page.goto('/today')
  const chats = page.getByRole('button', { name: 'Chats', exact: true })
  await page.getByLabel('Message Splash').waitFor()
  if (await chats.isVisible()) await chats.click()
  await page.getByRole('navigation', { name: 'Conversations' })
    .getByRole('button', { name: 'Start private chat' }).click()
  await expect(page.getByRole('heading', { name: 'What’s on your mind?' })).toBeVisible()
  return seen
}

for (const mobile of [false, true]) {
  test(`demo keeps private chat hidden before and after status loads (${mobile ? 'sheet' : 'panel'})`, async ({ page }) => {
    if (mobile) await page.setViewportSize({ width: 375, height: 812 })
    let resolve!: () => void
    const waiting = new Promise<void>(r => { resolve = r })
    await page.route('**/v0/status', async route => {
      await waiting
      await route.fulfill({ json: { model: 'ready', away: null, version: 'test', demo_at: '2026-12-16T08:48:00' } })
    })
    await page.goto('/today')
    await page.getByLabel('Message Splash').waitFor()
    if (mobile) await page.getByRole('button', { name: 'Chats', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Settings' })).toBeVisible()
    const privateButton = page.getByRole('button', { name: 'Start private chat', includeHidden: true })
    await expect(privateButton).toHaveCount(0)
    const response = page.waitForResponse(r => r.url().endsWith('/v0/status'))
    resolve()
    await response
    await expect(page.getByRole('button', { name: 'Apps', exact: true })).toBeVisible()
    await expect(privateButton).toHaveCount(0)
    await page.getByRole('link', { name: 'Today' }).click()
    await expect(page.getByLabel('Message Splash')).toBeVisible()
    await expect(privateButton).toHaveCount(0)
  })
}

test('regular private entry is in the sidebar and protects an existing draft', async ({ page }) => {
  await page.goto('/today')
  const field = page.getByLabel('Message Splash')
  await field.fill('Keep this draft')
  await expect(page.locator('.composer-dock').getByRole('button', { name: 'Start private chat' })).toHaveCount(0)
  const start = page.getByRole('navigation', { name: 'Conversations' }).getByRole('button', { name: 'Start private chat' })
  await start.press('Enter')
  await expect(page.getByText(/Clear this draft/)).toBeVisible()
  await expect(field).toHaveValue('Keep this draft')
  await expect(field).toBeFocused()
  await page.locator('input[type=file]').setInputFiles({ name: 'draft.png', mimeType: 'image/png', buffer: png })
  await expect(page.getByRole('list', { name: 'Attached pictures' })).toBeVisible()
  await field.fill('')
  await start.click()
  await expect(field).toBeFocused()
  await expect(page.getByRole('list', { name: 'Attached pictures' })).toBeVisible()
})

test('private chat starts blank, shows consent, and keeps Today and the next private visit separate', async ({ page }) => {
  const leaks: string[] = []
  page.on('request', request => {
    const url = request.url()
    if (url.includes(token) || (request.method() === 'POST' && url.endsWith('/v0/threads'))) leaks.push(url)
    if (request.headers()['x-splash-private'] && /\/v0\/(?:storage|day|apps|threads$)/.test(url)) leaks.push(url)
  })
  const seen = await privateServer(page)
  await expect(page.getByRole('button', { name: 'End private chat' })).toHaveText('End private chat', { useInnerText: true })
  const knowledge = page.getByRole('switch', { name: 'Use my Knowledge' })
  await expect(knowledge).not.toBeChecked()
  await knowledge.click()
  await expect(knowledge).toBeChecked()
  await expect(page.getByText('Read-only access ends with this chat.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Open apps' })).toHaveCount(0)
  await expect(page.getByRole('heading', { name: 'Morning brief' })).toHaveCount(0)
  const field = page.getByPlaceholder('Message privately')
  await expect(field).toHaveAttribute('autocomplete', 'off')
  await field.fill(message)
  await field.press('Enter')
  await expect(page.getByText(ask.warning!)).toBeVisible()
  await page.getByRole('button', { name: 'No', exact: true }).click()
  await expect(page.getByText('Not added.')).toBeVisible()
  await page.getByRole('button', { name: 'Search the web', exact: true }).click()
  await expect(field).toHaveValue('Search the web for ')
  await field.fill('')
  await page.getByRole('button', { name: 'Set a reminder', exact: true }).click()
  await expect(field).toHaveValue('Remind me to ')
  await expect(page).toHaveURL(/\/today$/)
  await expect(page.getByText(message, { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'End private chat' }).click()
  await expect(page.getByRole('button', { name: 'Start private chat' })).toBeVisible()
  await expect(page.getByText('Private chat ended · No chat saved')).toBeVisible()
  const names = await page.evaluate(() => performance.getEntriesByType('resource').map(i => i.name))
  expect(names.some(url => url.includes(tid))).toBeFalsy()
  expect(seen).toEqual(['POST', 'PATCH', 'DELETE'])
  await expect(page.getByText(message)).toHaveCount(0)
  const saved = await page.evaluate(() => JSON.stringify([history.state, localStorage, sessionStorage]))
  for (const word of [token, tid, message]) expect(saved).not.toContain(word)
  await page.getByRole('button', { name: 'Start private chat' }).click()
  await expect(knowledge).not.toBeChecked()
  await expect(page.getByText(message)).toHaveCount(0)
  expect(leaks).toEqual([])
})

test('expires without letting private drafts spill into the ordinary composer', async ({ page }) => {
  await page.clock.install()
  const seen = await privateServer(page)
  await page.getByPlaceholder('Message privately').fill(message)
  await page.clock.fastForward(31 * 60_000)
  await expect(page.getByText(/Private chat ended/)).toBeVisible()
  await expect(page.getByRole('textbox')).toHaveCount(0)
  expect(seen).toEqual(['POST', 'DELETE'])
  await page.getByRole('button', { name: 'Back to Today' }).click()
  await expect(page.getByLabel('Message Splash')).toHaveValue('')
})

test('page dismissal closes the session and a reopened page cannot resume it', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 680 })
  const seen = await privateServer(page)
  await expect(page.getByRole('button', { name: 'End private chat' })).toBeInViewport()
  await page.getByPlaceholder('Message privately').fill(message)
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true })))
  await expect.poll(() => seen).toEqual(['POST', 'DELETE'])
  await expect(page.getByText(/Private chat ended/)).toBeVisible()
  await page.reload()
  await expect(page.getByLabel('Message Splash')).toHaveValue('')
})

test('private media loads with the session header, can be reused, and disappears on end', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 680 })
  await page.route('**/v0/features', route => route.fulfill({ json: {
    voice: { installed: false, on: false, state: 'off' }, pictures: { installed: true, on: true }, video: { installed: true },
  } }))
  const seen = await privateServer(page)
  await page.locator('input[type=file]').setInputFiles({ name: 'temporary.png', mimeType: 'image/png', buffer: png })
  await page.getByPlaceholder('Message privately').fill(message)
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await expect.poll(() => seen).toEqual(['POST', 'upload', 'image'])
  await page.getByRole('button', { name: 'Picture 1 of 1' }).click()
  const popup = page.getByRole('dialog')
  await expect(popup.getByRole('button', { name: 'Keep', exact: true })).toHaveCount(0)
  await expect(popup.getByRole('link', { name: 'Save' })).toHaveAttribute('href', /^blob:/)
  await popup.getByRole('button', { name: 'Animate' }).click()
  await expect(page.getByPlaceholder('Describe the motion')).toBeVisible()
  const src = await page.getByRole('list', { name: 'Attached pictures' }).locator('img').getAttribute('src')
  expect(src).toMatch(/^blob:/)
  await page.getByRole('button', { name: 'End private chat' }).click()
  await expect.poll(() => seen.at(-1)).toBe('DELETE')
  const stillReadable = await page.evaluate(url => fetch(url).then(() => true, () => false), src!)
  expect(stillReadable).toBe(false)
})

test.describe('private voice', () => {
  test('voice requests stay private, with no timing log and no open microphone after End', async ({ page }) => {
    await voiceOn(page, { ...VOICE_ON, streaming: true })
    const timingCalls: string[] = []
    page.on('request', req => { if (req.url().endsWith('/voice/timings')) timingCalls.push(req.url()) })
    await page.addInitScript(() => {
      const opened: MediaStream[] = []
      Object.assign(window, { opened })
      const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
      navigator.mediaDevices.getUserMedia = async constraints => {
        const stream = await original(constraints)
        opened.push(stream)
        return stream
      }
    })
    let closed = false
    await page.route('**/v0/voice/listen/**', route => {
      const request = route.request()
      expect(request.headers()['x-splash-private']).toBe(token)
      expect(request.headers()['x-splash-vocabulary']).toBeUndefined()
      if (request.method() === 'DELETE') {
        closed = true
        return route.fulfill({ status: 204 })
      }
      const finish = new URL(request.url()).searchParams.get('finish') === 'true'
      return route.fulfill({ json: {
        hearing: !finish, candidate: false, partial: '', pending: false,
        final: finish ? { text: message, ms: 30, review: null, error: null } : null,
      } })
    })
    const seen = await privateServer(page)
    await page.getByRole('button', { name: 'Hold to talk' }).focus()
    await page.keyboard.down(' ')
    await expect(page.getByRole('button', { name: 'Listening' })).toBeVisible()
    await page.waitForTimeout(600)
    await page.keyboard.up(' ')
    await expect(page.getByText(message, { exact: true })).toBeVisible()
    await expect.poll(() => seen).toContain('speech')
    await page.getByRole('button', { name: 'End private chat' }).click()
    await expect.poll(() => seen.at(-1)).toBe('DELETE')
    await expect.poll(() => page.evaluate(() => (window as unknown as { opened: MediaStream[] }).opened.some(s => s.active))).toBe(false)
    expect(closed).toBe(true)
    expect(timingCalls).toEqual([])
  })
})

test('a private Get to know me request on Mac never starts an introduction or reads owner notes', async ({ page }) => {
  await page.addInitScript(() => Object.assign(window, { splashDesktop: true }))
  await page.route('**/v0/profile', route => route.fulfill({ json: { name: '', onboarded: true } }))
  const seen = await privateServer(page, 'Get to know me')
  const personal: string[] = []
  page.on('request', request => {
    const path = new URL(request.url()).pathname
    if (/^\/v0\/(meeting|profile|owner)/.test(path)) personal.push(path)
  })
  const field = page.getByPlaceholder('Message privately')
  await field.fill('Get to know me')
  await field.press('Enter')
  await expect(page.getByText(ask.warning!)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Back to Today' })).toHaveCount(0)
  await page.getByRole('button', { name: 'End private chat' }).click()
  await expect(page.getByText('Private chat ended · No chat saved')).toBeVisible()
  expect(seen).toEqual(['POST', 'DELETE'])
  expect(personal).toEqual([])
})
