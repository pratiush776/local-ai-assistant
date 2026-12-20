import type { Page } from '@playwright/test'
import { expect, test, voiceOn, VOICE_ON } from './fixtures'

test.use({
  viewport: { width: 1280, height: 830 },
  permissions: ['microphone'],
  launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
})

const prompts = [
  'What should I call you?',
  'What are you working on?',
  'When do you practice?',
  'What kind of answer works best for you?',
  'Let’s check what you’d like me to remember.',
]
const fields = ['name', 'project', 'routine', 'preference']
const replies = ['Ray', 'I study jazz piano.', 'I practice after dinner.', 'Keep replies short.']

// The stand-in supplies real chat streams and playback. Only the desktop profile,
// notes and microphone results are fixtures. No ordinary chat should open during setup.
async function firstVisit(page: Page, entry: 'window' | 'html' = 'window') {
  const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
  const chat = `/v0/threads/${id}`
  const meeting = `/v0/meeting/${id}`
  const sent: { text: string; voice_input?: boolean; speak?: boolean }[] = []
  const finished: { selected: string[] }[] = []
  const unexpected: string[] = []
  if (entry === 'window') {
    await page.addInitScript(() => Object.assign(window, { splashDesktop: true }))
  } else {
    // The personal server also marks its HTML if the native bridge is unavailable.
    await page.route('**/*', async route => {
      if (route.request().resourceType() !== 'document') return route.continue()
      const response = await route.fetch()
      const body = (await response.text()).replace('<html ', '<html data-splash-personal ')
      return route.fulfill({ response, body })
    })
  }
  await voiceOn(page, { ...VOICE_ON, streaming: true })
  let heardName = false
  await page.route('**/v0/voice/listen/**', route => {
    if (route.request().method() === 'DELETE') return route.fulfill({ status: 204 })
    const final = heardName ? null : { text: 'Rain', suggestion: 'Ray', review: 'name', error: null, ms: 8 }
    heardName = true
    return route.fulfill({ json: { hearing: false, candidate: false, pending: false, partial: '', final } })
  })
  await page.route('**/v0/profile', route => route.fulfill({ json: finished.length
    ? { name: finished[0].selected.includes('name') ? 'Ray' : '', onboarded: true }
    : { name: entry === 'html' ? '' : null, onboarded: false, setup: id } }))
  await page.route('**' + chat, async route => {
    const thread = await (await route.fetch()).json()
    return route.fulfill({ json: { ...thread, meeting: true } })
  })
  await page.route('**' + meeting, async route => {
    const { turns, running } = await (await page.request.get(chat)).json()
    if (turns[0]?.user === 'Don’t take notes.' && !running) {
      return route.fulfill({ json: { meeting: true, busy: false, notes: [], guide: { state: 'declined' } } })
    }
    const revision = turns.length - Number(!!running)
    const notes = fields.slice(0, revision).map((kind, index) => ({
      kind, text: replies[index], turn_id: turns[index].turn_id,
    }))
    const guide = finished.length ? { state: 'finished' } : {
      state: 'active', revision, notes, next: fields[revision] ?? null, waiting: true, prompt: prompts[revision],
    }
    return route.fulfill({ json: { meeting: true, busy: false, notes: [], guide } })
  })
  await page.route('**' + meeting + '/finish', route => {
    finished.push(route.request().postDataJSON())
    return route.fulfill({ json: { state: 'skipped', mode: 'skip', count: 0 } })
  })
  const allowed = new Set([
    '/v0/profile', '/v0/features', '/v0/voice', '/v0/settings', '/v0/status', '/v0/voice/timings',
    chat, chat + '/messages', chat + '/speech', chat + '/speech/played', chat + '/events',
    meeting, meeting + '/finish',
  ])
  page.on('request', request => {
    const path = new URL(request.url()).pathname
    if (finished.length || !path.startsWith('/v0/') || path.startsWith('/v0/voice/listen/')) return
    if (!allowed.has(path)) unexpected.push(path)
    if (path === chat + '/messages') sent.push(request.postDataJSON())
  })
  return { sent, unexpected, finished }
}

test('one protected introduction keeps a corrected spoken name and subsequent typing distinct', async ({ page }, info) => {
  const { sent, unexpected, finished } = await firstVisit(page)
  const setup = page.getByTestId('first-run')
  const field = page.getByLabel('Message Splash')
  const sidebar = page.getByRole('navigation', { name: 'Conversations' })
  const send = page.getByRole('button', { name: 'Send', exact: true })
  await page.goto('/today')
  await expect(setup).toHaveAttribute('data-step', 'name')
  await expect(setup).toContainText(prompts[0])
  await expect(sidebar).toHaveCount(0)
  await expect(page.getByRole('button', { name: /Attach pictures|New chat|Open apps|Settings|Private chat/i })).toHaveCount(0)
  await expect(page.locator('input[type=file]')).toHaveCount(0)
  await field.evaluate(el => {
    const data = new DataTransfer()
    data.items.add(new File(['test'], 'test.png', { type: 'image/png' }))
    el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
    el.dispatchEvent(new DragEvent('drop', { dataTransfer: data, bubbles: true, cancelable: true }))
  })
  await expect(send).toBeDisabled()
  await page.screenshot({ path: info.outputPath('welcome.png'), animations: 'disabled' })

  await page.getByRole('button', { name: 'Hold to talk' }).click()
  await page.getByRole('button', { name: 'Use “Ray”' }).click()
  expect(sent).toEqual([])
  await page.getByRole('button', { name: 'Send message' }).click()
  await expect(setup).toHaveAttribute('data-step', 'project', { timeout: 15_000 })
  expect(sent).toHaveLength(1)
  expect(sent[0]).toMatchObject({ text: 'Ray', voice_input: true, speak: true })
  await expect(page.getByTestId('voice-session')).toHaveAttribute('data-voice-state', 'listening', { timeout: 15_000 })
  await page.getByRole('button', { name: 'Hands-free is on. Click to turn it off' }).click()
  await expect(field).toBeVisible()

  for (let index = 1; index < replies.length; index++) {
    await field.fill(replies[index])
    await field.press('Enter')
    await expect(setup).toHaveAttribute('data-step', fields[index + 1] ?? 'review', { timeout: 10_000 })
    expect(sent).toHaveLength(index + 1)
    expect(sent[index]).toMatchObject({ text: replies[index], voice_input: false })
    expect(sent[index].speak).toBeUndefined()
    if (index === 1) {
      await page.goto('/c/other')
      await expect(setup).toHaveAttribute('data-step', 'routine')
      await expect(sidebar).toHaveCount(0)
      await page.screenshot({ path: info.outputPath('resumed.png'), animations: 'disabled' })
    }
  }

  await page.screenshot({ path: info.outputPath('before-review.png'), animations: 'disabled' })
  await page.getByRole('button', { name: 'Review and finish' }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.screenshot({ path: info.outputPath('review.png'), animations: 'disabled' })
  await page.getByRole('button', { name: 'Save and finish' }).click()
  await expect(sidebar).toBeVisible()
  await expect(setup).toHaveCount(0)
  expect(finished).toHaveLength(1)
  expect(finished[0]).toMatchObject({ revision: 4, selected: fields })
  expect(unexpected).toEqual([])
  await page.reload()
  await expect(sidebar).toBeVisible()
  await expect(setup).toHaveCount(0)
  expect(finished).toHaveLength(1)
})

test('the personal HTML marker protects a deep link during a profile failure and after retry', async ({ page }, info) => {
  const { sent, unexpected, finished } = await firstVisit(page, 'html')
  await page.setViewportSize({ width: 375, height: 560 })
  await page.route('**/v0/profile', route => route.fulfill({ status: 503 }), { times: 1 })
  await page.goto('/c/other')
  await expect(page.getByRole('alert')).toBeVisible()
  await expect(page.getByLabel('Message Splash')).toHaveCount(0)
  await page.getByRole('button', { name: 'Try again' }).click()
  const setup = page.getByTestId('first-run')
  await expect(setup).toHaveAttribute('data-step', 'name')
  const field = page.getByLabel('Message Splash')
  await expect(field).toBeInViewport()
  expect(await setup.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
  await page.screenshot({ path: info.outputPath('welcome-narrow.png'), animations: 'disabled' })

  await field.fill('Don’t take notes.')
  await field.press('Enter')
  const finish = page.getByRole('button', { name: 'Finish without notes' })
  await expect(finish).toBeEnabled({ timeout: 10_000 })
  expect(sent).toHaveLength(1)
  expect(sent[0]).toMatchObject({ text: 'Don’t take notes.', voice_input: false })
  expect(finished).toHaveLength(0)
  await page.reload()
  await expect(finish).toBeEnabled()
  await finish.click()
  await expect(page).toHaveURL(/\/today$/)
  await expect(setup).toHaveCount(0)
  expect(finished).toEqual([{ revision: 0, mode: 'skip', selected: [] }])
  expect(unexpected).toEqual([])
  await page.reload()
  await expect(page.getByRole('tab', { name: 'Overview' })).toBeVisible()
  await expect(setup).toHaveCount(0)
})
