import { expect, test } from './fixtures'
import type { Page } from '@playwright/test'
import type { Preparation } from '../src/core/preparation'

const initial: Preparation = { epoch: 1, hour: 3, topics: [], state: 'off', checked_at: null }
const STATES = {
  idle: 'No check yet.',
  running: 'Looking them up…',
  ready: 'Up to date.',
  partial: 'Some searches failed. Splash will try again.',
  failed: 'The searches failed. Splash will try again.',
}

async function openSection(page: Page, mobile = false) {
  await page.goto('/today')
  if (mobile) await page.getByRole('button', { name: 'Chats' }).click()
  await page.getByRole('button', { name: 'Settings' }).click()
  const dialog = page.getByRole('dialog', { name: 'Settings' })
  if (!mobile) await dialog.getByRole('button', { name: 'Today', exact: true }).click()
  return { dialog, area: dialog.getByRole('region', { name: 'Today', exact: true }) }
}

for (const mobile of [false, true]) {
  test(`An approved topic is looked up daily, a draft never is, and Today is read again after a run (${mobile ? 'phone' : 'desktop'})`, async ({ page }) => {
    if (mobile) await page.setViewportSize({ width: 320, height: 740 })
    let data = { ...initial }
    let dayReads = 0
    page.on('request', req => { if (req.url().includes('/v0/day?')) dayReads++ })
    await page.route('**/v0/preparation', route => {
      if (route.request().method() === 'PUT') {
        expect(route.request().headers()['if-match']).toBe('"' + data.epoch + '"')
        const changes = route.request().postDataJSON()
        expect(Object.keys(changes).sort()).toEqual(['hour', 'topics'])
        data = { ...data, ...changes, epoch: data.epoch! + 1, state: changes.topics.length ? 'idle' : 'off' }
      }
      if (data.state === 'running') data = { ...data, state: 'ready', checked_at: new Date().toISOString() }
      return route.fulfill({ json: data })
    })
    await page.route('**/v0/preparation/run', route => {
      expect(route.request().headers()['if-match']).toBe('"' + data.epoch + '"')
      data = { ...data, state: 'running' }
      return route.fulfill({ json: data })
    })
    const { dialog, area } = await openSection(page, mobile)
    const topics = area.getByRole('textbox', { name: 'Topics to look up' })
    const hour = area.getByLabel('Daily check')
    const run = area.getByRole('button', { name: 'Run now' })
    await expect(topics).toBeVisible()
    await expect(area.getByText('Off', { exact: true })).toBeVisible()
    await expect(area.getByText(/^Once a day Splash sends these phrases to a search provider.*Sites may keep records\. Leave out personal details\.$/)).toBeVisible()
    await expect(area.getByRole('switch')).toHaveCount(0)
    await expect(hour).toHaveCount(0)
    await expect(run).toHaveCount(0)

    await topics.fill('Outdoor light photography')
    await area.getByRole('button', { name: 'Cancel' }).click()
    await expect(topics).toHaveValue('')
    await topics.fill('Outdoor light photography')
    await area.getByRole('button', { name: 'Approve searches' }).click()
    await expect(area.getByText('1 approved')).toBeVisible()
    await expect(area.getByText(STATES.idle)).toBeVisible()
    await expect(area.getByText('Missed checks run when Splash opens again.')).toBeVisible()
    await topics.fill('Outdoor light photography\nPaper grain')
    await hour.selectOption('4')
    await expect.poll(() => data.hour).toBe(4)
    expect(data.topics).toEqual(['Outdoor light photography'])
    await area.getByRole('button', { name: 'Approve searches' }).click()
    await expect(area.getByText('2 approved')).toBeVisible()
    expect(data.topics).toEqual(['Outdoor light photography', 'Paper grain'])

    await run.click()
    await expect(run).toBeDisabled()
    await expect(area.getByText(STATES.running)).toBeVisible()
    const before = dayReads
    await expect(area.getByText(STATES.ready)).toBeVisible()
    await expect.poll(() => dayReads).toBeGreaterThan(before)
    expect(await dialog.evaluate(d => d.scrollWidth <= d.clientWidth)).toBe(true)

    await area.getByRole('button', { name: 'Stop searches' }).click()
    await expect(area.getByText('Off', { exact: true })).toBeVisible()
    await expect(topics).toHaveValue('')
    await expect(hour).toHaveCount(0)
    await expect(run).toHaveCount(0)
    expect(data).toMatchObject({ topics: [], hour: 4 })
  })
}

test('Each state of the daily check has its line', async ({ page }) => {
  let state: Preparation['state'] = 'idle'
  await page.route('**/v0/preparation', route => route.fulfill({ json: { ...initial, topics: ['Paper grain'], state } }))
  for (const [name, line] of Object.entries(STATES)) {
    state = name as Preparation['state']
    const { area } = await openSection(page)
    await expect(area.getByRole('status')).toHaveText(line)
  }
})

test('What was found stands in the brief of both profiles with its sources, and nothing to change', async ({ page }) => {
  let live = true
  await page.route('**/v0/day?offset=0&overview=true', async route => {
    const json = await (await route.fetch()).json()
    json.morning = { ...json.morning, live, mail_available: false, preparation_state: 'ready' }
    json.morning.findings = [
      { id: 'research-paper', kind: 'study', summary: 'Folding a signature', version: 'v2', expires_at: '2026-12-17T00:00:00',
        web: { insight: 'Fold along the grain.', next_step: 'Try a test sheet.', limit: 'Thickness varies.', checked_on: '2026-12-16' },
        sources: [{ title: 'Paper', url: 'https://example.org/paper', text: 'Bookbinding grain direction.' }] },
    ]
    return route.fulfill({ json })
  })
  for (const personal of [true, false]) {
    live = personal
    await page.goto('/today')
    await page.getByRole('button', { name: 'Brief sources' }).click()
    await expect(page.getByText('This brief uses your calendar, reminders, accepted plan and check-in. Settings → Today lets you add topics to look up. Mail stays separate.', { exact: true })).toBeVisible()
    await page.keyboard.press('Escape')
    await page.getByRole('button', { name: /Folding a signature/ }).click()
    await expect(page.getByText('Fold along the grain.')).toBeVisible()
    await page.getByText('Sources (1)').click()
    await expect(page.getByRole('link', { name: /Paper/ })).toHaveAttribute('href', 'https://example.org/paper')
    await expect(page.getByRole('button', { name: /^(Dismiss|Ask Splash|Update progress|Mark project done)$/ })).toHaveCount(0)
  }
})

test('A stale search grant reloads after refusal and never retries the old phrases', async ({ page }) => {
  let writes = 0
  await page.route('**/v0/preparation', route => {
    if (route.request().method() === 'PUT') {
      writes++
      expect(route.request().headers()['if-match']).toBe('"1"')
      return route.fulfill({ status: 409, json: { detail: 'Grant changed' } })
    }
    return route.fulfill({ json: writes
      ? { ...initial, epoch: 2 }
      : { ...initial, state: 'idle', topics: ['Paper grain'] },
    })
  })
  const { area } = await openSection(page)
  const topics = area.getByLabel('Topics to look up')
  await expect(topics).toHaveValue('Paper grain')
  await area.getByLabel('Daily check').selectOption('8')
  await expect(area.getByText(/Today changed or another check/)).toBeVisible()
  await expect(topics).toHaveValue('')
  await expect(area.getByLabel('Daily check')).toHaveCount(0)
  expect(writes).toBe(1)
})
