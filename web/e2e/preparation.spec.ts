import { expect, test } from './fixtures'
import type { Preparation } from '../src/core/preparation'

const initial: Preparation = {
  epoch: 1, enabled: false, knowledge: false, hour: 3, state: 'off', topics: [], checked_at: null, count: 0, projects: [],
}

for (const mobile of [false, true]) {
  test(`Preparation switches do not send draft web searches, run progress refreshes Today (${mobile ? 'phone' : 'desktop'})`, async ({ page }) => {
    if (mobile) await page.setViewportSize({ width: 320, height: 740 })
    let data = { ...initial }
    let dayReads = 0
    page.on('request', req => { if (req.url().includes('/v0/day?')) dayReads++ })
    await page.route('**/v0/preparation', route => {
      if (route.request().method() === 'PUT') {
        expect(route.request().headers()['if-match']).toBe('"' + data.epoch + '"')
        const changes = route.request().postDataJSON()
        data = { ...data, ...changes, epoch: data.epoch! + 1, state: changes.enabled ? 'idle' : 'off' }
      }
      if (data.state === 'running') data = { ...data, state: 'ready', checked_at: new Date().toISOString() }
      return route.fulfill({ json: data })
    })
    await page.route('**/v0/preparation/run', route => {
      expect(route.request().headers()['if-match']).toBe('"' + data.epoch + '"')
      data = { ...data, state: 'running' }
      return route.fulfill({ json: data })
    })
    await page.goto('/today')
    if (mobile) await page.getByRole('button', { name: 'Chats' }).click()
    await page.getByRole('button', { name: 'Settings' }).click()
    const dialog = page.getByRole('dialog', { name: 'Settings' })
    if (!mobile) await dialog.getByRole('button', { name: 'Today', exact: true }).click()
    const area = dialog.getByRole('region', { name: 'Today', exact: true })
    const toggle = area.getByRole('switch', { name: 'Prepare my day' })
    await toggle.click()
    const topics = area.getByRole('textbox', { name: /Public web searches/ })
    await expect(topics).toBeHidden()
    await area.getByText('Public web searches', { exact: false }).first().click()
    await expect(area.getByText(/Sites may keep records/)).toBeVisible()
    await topics.fill('Outdoor light photography')
    const knowledge = area.getByRole('switch', { name: 'Use Knowledge' })
    await knowledge.click()
    await expect(knowledge).toBeChecked()
    await area.getByLabel('Daily check').selectOption('4')
    await expect.poll(() => data.hour).toBe(4)
    expect(data.topics).toEqual([])
    await area.getByRole('button', { name: 'Approve searches' }).click()
    await expect(area.getByText('1 approved')).toBeVisible()
    expect(data.topics).toEqual(['Outdoor light photography'])
    const run = area.getByRole('button', { name: 'Run now' })
    await run.click()
    await expect(run).toBeDisabled()
    await expect(area.getByText('Preparing your day…')).toBeVisible()
    const before = dayReads
    await expect(area.getByText('Your day is ready.')).toBeVisible()
    await expect.poll(() => dayReads).toBeGreaterThan(before)
    expect(await dialog.evaluate(d => d.scrollWidth <= d.clientWidth)).toBe(true)
    await area.getByRole('button', { name: 'Stop searches' }).click()
    await expect(topics).toBeHidden()
    await area.getByText('Public web searches', { exact: false }).first().click()
    await expect(topics).toHaveValue('')
    await toggle.click()
    await expect(toggle).not.toBeChecked()
    expect(data.topics).toEqual([])
    expect(data.knowledge).toBe(false)
  })
}

test('The project Island saves partial progress and can undo a completed task in both profiles', async ({ page }) => {
  const edits: unknown[] = []
  await page.route('**/v0/preparation/project', route => {
    edits.push(route.request().postDataJSON())
    return route.fulfill({ json: initial })
  })
  let live = true
  await page.route('**/v0/day?offset=0&overview=true', async route => {
    const json = await (await route.fetch()).json()
    json.morning.live = live
    json.morning.findings = [
      { id: 'check-project-book', kind: 'investigation', record: 'answer', summary: 'Assemble the book · Still open',
        version: 'v1', expires_at: '2026-12-17T00:00:00', sources: [
          { title: 'Progress check', text: 'Did I assemble the book?' }, { title: 'Notebook', text: 'Cut the pages.' },
        ] },
      { id: 'research-paper', kind: 'study', summary: 'Folding a signature', version: 'v2', expires_at: '2026-12-17T00:00:00',
        web: { insight: 'Fold along the grain.', next_step: 'Try a test sheet.', limit: 'Thickness varies.', checked_on: '2026-12-16' },
        sources: [{ title: 'Paper', url: 'https://example.org/paper', text: 'Bookbinding grain direction.' }] },
    ]
    return route.fulfill({ json })
  })
  for (const personal of [true, false]) {
    live = personal
    await page.goto('/today')
    const button = (name: string) => page.getByRole('button', { name, exact: true })
    const check = page.getByRole('button', { name: /Did I assemble the book/ })
    await check.click()
    await button('Update progress').click()
    await page.getByLabel('Next step', { exact: true }).fill('Sew the binding.')
    await button('Save next step').click()
    await expect(page.getByText('Next step saved.')).toBeVisible()
    expect(edits.at(-1)).toEqual({ key: 'project-book', done: false, next_step: 'Sew the binding.' })
    await check.click()
    await button('Mark project done').click()
    await expect(button('Undo')).toBeVisible()
    expect(edits.at(-1)).toEqual({ key: 'project-book', done: true })
    await button('Undo').click()
    await expect(page.getByText('Previous progress restored.')).toBeVisible()
    expect(edits.at(-1)).toEqual({ key: 'project-book', done: false })
    await page.getByRole('button', { name: /Folding a signature/ }).click()
    await expect(page.getByText('Fold along the grain.')).toBeVisible()
    await page.getByText('Sources (1)').click()
    await expect(page.getByRole('link', { name: /Paper/ })).toHaveAttribute('href', 'https://example.org/paper')
    await expect(button('Dismiss')).toHaveCount(0)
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
      ? { ...initial, enabled: true, state: 'idle', epoch: 2 }
      : { ...initial, enabled: true, state: 'idle', topics: ['Paper grain'] },
    })
  })
  await page.goto('/today')
  await page.getByRole('button', { name: 'Settings' }).click()
  const dialog = page.getByRole('dialog', { name: 'Settings' })
  await dialog.getByRole('button', { name: 'Today', exact: true }).click()
  await expect(dialog.getByLabel('Public web searches')).toHaveValue('Paper grain')
  await dialog.getByLabel('Daily check').selectOption('8')
  await expect(dialog.getByText(/Today changed or another check/)).toBeVisible()
  await expect(dialog.getByLabel('Public web searches')).toHaveValue('')
  expect(writes).toBe(1)
})
