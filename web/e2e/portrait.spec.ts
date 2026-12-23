import type { Page } from '@playwright/test'
import { test, expect } from './fixtures'
import { sse } from '../tests/helpers'
import type { Portrait, PortraitChoice } from '../src/core/meeting'

test.afterEach(async ({ page }) => { await page.unrouteAll({ behavior: 'wait' }) })

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const name = { id: 'n', kind: 'name' as const, text: 'Ray', evidence: ['Ray'] }
const project = {
  id: 'p', kind: 'project' as const, text: 'Learning jazz piano to play with friends.',
  evidence: ['I’ve started jazz piano.', 'I’d love to join my friends when they play.'],
}
const preference = { id: 'r', kind: 'preference' as const, text: 'Prefers short answers.', evidence: ['Keep replies short.'] }
const space = { id: 'j', name: 'Jazz piano', existing: false, description: 'Keep practice notes and songs together.', ideas: ['p'] }
const portrait: Portrait = { token: 'intro', limited: false, ideas: [name, project, preference], spaces: [space] }

test('finish the introduction with edited details, evidence and explicit Space choices', async ({ page }, info) => {
  const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
  const finished: unknown[] = []
  await page.addInitScript(() => Object.assign(window, { splashDesktop: true }))
  await page.route('**/v0/profile', route => route.fulfill({ json: finished.length
    ? { name: 'Ray', onboarded: true } : { name: '', onboarded: false, setup: id } }))
  await page.route('**/v0/threads/' + id, async route => {
    const thread = await (await route.fetch()).json()
    return route.fulfill({ json: { ...thread, meeting: true } })
  })
  const meeting = '**/v0/meeting/' + id
  await page.route(meeting, route => route.fulfill({ json: {
    meeting: true, busy: false, notes: [], guide: finished.length ? { state: 'finished' } : {
      state: 'active', revision: 4, notes: [], next: null, waiting: true, synthesis: true, prompt: 'Ready to review?',
    },
  } }))
  await page.route(meeting + '/portrait', route => {
    expect(route.request().postDataJSON()).toEqual({ revision: 4 })
    return route.fulfill({ json: portrait })
  })
  await page.route(meeting + '/finish', route => {
    finished.push(route.request().postDataJSON())
    return route.fulfill({ json: { state: 'queued', mode: 'overnight', count: 0 } })
  })
  await page.goto('/today')
  await button(page, 'Review and finish').click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('paragraph').filter({ hasText: project.text })).toBeVisible()
  await page.screenshot({ path: info.outputPath('portrait.png'), animations: 'disabled' })
  await button(page, 'Why?').nth(1).click()
  for (const words of project.evidence) await expect(dialog.getByText('“' + words + '”')).toBeVisible()
  await button(page, 'Hide source').click()
  const create = dialog.getByRole('checkbox', { name: /Create/ })
  await expect(create).not.toBeChecked()
  await create.check()
  const keep = dialog.getByRole('checkbox', { name: /Remember Learning/ })
  await keep.uncheck()
  await expect(create).toBeDisabled()
  await keep.check()
  await expect(create).not.toBeChecked()
  await button(page, 'Edit').nth(1).click()
  const field = dialog.getByLabel('Edit your focus')
  await field.fill('')
  await expect(button(page, 'Save and finish')).toBeDisabled()
  const update = 'Practicing piano for the neighborhood jam.'
  await field.fill(update)
  await button(page, 'Done').click()
  await dialog.getByRole('checkbox', { name: /Remember Prefers/ }).uncheck()
  await create.check()
  await dialog.getByLabel('Space name for Jazz piano').fill('Jam sessions')
  await dialog.getByText('1 detail to link').click()
  await expect(dialog.getByRole('listitem')).toHaveText(update)
  await dialog.getByText('Overnight', { exact: true }).click()
  expect(finished).toHaveLength(0)
  await button(page, 'Save and finish').click()
  const sidebar = page.getByRole('navigation', { name: 'Conversations' })
  await expect(sidebar).toBeVisible()
  expect(finished).toEqual([{
    revision: 4, selected: [], mode: 'overnight',
    portrait: { token: 'intro', ideas: [{ id: 'n', text: 'Ray' }, { id: 'p', text: update }], spaces: [{ id: 'j', name: 'Jam sessions' }] },
  }])
  await page.reload()
  await expect(sidebar).toBeVisible()
  await expect(page.getByTestId('first-run')).toHaveCount(0)
})

async function about(page: Page) {
  await page.addInitScript(() => Object.assign(window, { splashDesktop: true }))
  await page.route('**/v0/profile', route => route.fulfill({ json: { name: 'Ray', onboarded: true } }))
  const saved = { ...project, text: 'Learning piano.', source: project.evidence[0], revision: 1, state: 'saved' }
  const writes: PortraitChoice[] = []
  await page.route('**/v0/owner', route => route.fulfill({ json: { rebuild: true, notes: [saved] } }))
  await page.route('**/v0/owner/rebuild/apply', route => {
    writes.push(route.request().postDataJSON())
    if (writes.length === 1) return route.fulfill({ status: 409, json: { error: 'stale' } })
    saved.text = writes.at(-1)!.ideas[0].text
    saved.revision++
    return route.fulfill({ json: {} })
  })
  await page.goto('/today')
  await button(page, 'Open apps').click()
  await page.getByRole('menuitem', { name: 'Knowledge' }).click()
  await button(page, 'About me').click()
  return writes
}

test('rebuild stays a preview until applied, refreshes stale suggestions and keeps the island open', async ({ page }, info) => {
  let reads = 0
  await page.route('**/v0/owner/rebuild', route => {
    expect(route.request().postDataJSON()).toEqual({})
    return route.fulfill({ json: {
      token: String(++reads), limited: false, ideas: [{ ...project, previous: 'Learning piano.' }],
      spaces: [{ ...space, existing: true }],
    } })
  })
  const writes = await about(page)
  const rebuild = button(page, 'Rebuild my understanding')
  await expect(rebuild).toBeVisible()
  expect(reads).toBe(0)
  await button(page, 'Why?').click()
  await expect(page.getByText('“' + project.evidence[1] + '”')).toBeVisible()
  await button(page, 'Hide source').click()
  await rebuild.click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText('Currently saved')).toBeVisible()
  await page.screenshot({ path: info.outputPath('rebuild.png'), animations: 'disabled' })
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(rebuild).toBeVisible()
  expect(writes).toEqual([])
  await rebuild.click()
  await button(page, 'Apply changes').click()
  await expect(dialog.getByRole('alert')).toContainText('details changed')
  await button(page, 'Try again').click()
  await dialog.getByRole('checkbox', { name: /Link to/ }).check()
  await expect(dialog.getByRole('textbox')).toHaveCount(0)
  await button(page, 'Apply changes').click()
  await expect(page.getByText('Changes saved')).toBeVisible()
  await expect(page.getByText(project.text)).toBeVisible()
  const ideas = [{ id: 'p', text: project.text }]
  expect(writes).toEqual([
    { token: '2', ideas, spaces: [] },
    { token: '3', ideas, spaces: [{ id: 'j', name: 'Jazz piano' }] },
  ])
})

test('limited and empty reviews stay dismissible in a small window', async ({ page }, info) => {
  let reads = 0
  await page.route('**/v0/owner/rebuild', route => route.fulfill({ json: {
    token: 'limited', limited: reads++ === 0, ideas: [], spaces: [],
  } }))
  const writes = await about(page)
  await page.setViewportSize({ width: 375, height: 560 })
  await button(page, 'Rebuild my understanding').click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('status')).toContainText('only verify part')
  await expect(button(page, 'Apply changes')).toHaveCount(0)
  expect(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth)).toBeTruthy()
  await page.screenshot({ path: info.outputPath('narrow.png'), animations: 'disabled' })
  await button(page, 'Try again').click()
  await expect(dialog.getByRole('status')).toContainText('didn’t find')
  await button(page, 'Done').click()
  await expect(button(page, 'Rebuild my understanding')).toBeVisible()
  expect(writes).toEqual([])
})

test('forgetting a memory shows its current text for approval only', async ({ page }) => {
  const ref = { kind: 'memory', id: 'memory-3' }
  const decision = {
    request_id: 'forget', kind: 'memory', title: 'Forget this memory?', action: 'Forget memory',
    rows: [{ label: 'Memory', value: 'Selected in Knowledge', was: null }],
    note: 'The original chat stays. This can’t be undone.', warning: null, needs_press: true,
    refs: [ref], replaces: null,
    done: 'Memory forgotten', not_done: 'Memory kept', failed: 'Memory wasn’t removed',
  }
  const part = { type: 'decision', decision, outcome: 'waiting' }
  const request = '**/v0/threads/forget'
  await page.route(request, route => route.fulfill({ json: {
    thread_id: 'forget', title: 'Forget', running: false, naming: false, memory: 'pending', deleting: false,
    created_at: new Date().toISOString(), stats: { context_tokens: 100, window_tokens: 16384, turns: 1, summaries: 0 },
    turns: [{ turn_id: 'one', user: 'Forget this', user_attachments: [], parts: [part],
      reply_attachments: [], jobs: [], steps: [], stopped: null }],
  } }))
  const words = 'Practices piano after work.'
  let reads = 0
  await page.route('**/v0/apps/knowledge/items/memory-3', route => {
    reads++
    if (reads === 1) return route.fulfill({ status: 404, json: {} })
    return route.fulfill({ json: { ref, title: words, kind: 'memory', subtitle: null, sections: [], actions: [] } })
  })
  await page.route(request + '/decisions/forget', route => {
    expect(route.request().postDataJSON().answer).toEqual('yes')
    part.outcome = 'done'
    return route.fulfill({ contentType: 'text/event-stream', body:
      sse(1, 'outcome', { request_id: 'forget', outcome: 'done' }) + sse(2, 'done', { stopped: null }) })
  })
  await page.goto('/c/forget')
  await expect(button(page, 'Forget memory')).toBeDisabled()
  await button(page, 'Try again').click()
  await expect(page.getByText(words)).toBeVisible()
  await button(page, 'Forget memory').click()
  await expect(page.getByText('Memory forgotten')).toBeVisible()
  await expect(page.getByText(words)).toHaveCount(0)
  await page.reload()
  await expect(page.getByText('Memory forgotten')).toBeVisible()
  expect(reads).toBe(2)
})
