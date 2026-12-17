import type { Page } from '@playwright/test'
import type { Day, Morning } from '../src/core/day'
import { expect, test } from './fixtures'

// The stand-in supplies Apps. Give Today a single upcoming event in the practical overview.
async function openToday(page: Page, overrides: Partial<Morning> = {}) {
  const date = '2026-12-16'
  const day: Day = {
    date, today: date, now: '08:48', revision: 1, seed: null, review: null,
    proposal: null, accepted: null, proposal_stale: false, accepted_stale: false,
    morning: {
      practical: true, name: 'Mira', at: date + 'T08:48:00', revision: 1, phase: 'brief',
      ideas: [], exercise: null, nudge: null, next_time: null, can_start: false, minutes_free: 72,
      mail_available: true, night_status: 'ready',
      items: [{
        kind: 'event', item_id: 'studio', title: 'Open studio', start: date + 'T10:00:00', end: date + 'T11:00:00',
        location: 'Workshop 2', leave_at: null, update: null,
      }],
      ...overrides,
    },
  }
  await page.route('**/v0/day?offset=0', (route) => route.fulfill({ json: day }))
  await page.goto('/today')
  const card = page.getByRole('button', { name: /Open studio/ })
  await expect(card).toBeVisible()
  return card
}

async function openClock(page: Page) {
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Clock' }).click()
}

const ideas = [{
  id: 'notes', title: 'Study notes', minutes: 7, summary: 'Short review', reason: 'For the workshop.',
  slots: ['09:05'], steps: [], scheduled_at: null, completed: false, can_start: true,
}]

const outside = { position: { x: 5, y: 100 } }

test('an outside press folds Today details, nested edits and the time picker without saving', async ({ page }) => {
  const card = await openToday(page, { ideas })
  const day = page.locator('[data-day-scroll]')
  const wrap = page.locator('.island-wrap')
  const composer = page.getByRole('textbox', { name: 'Message Splash' })
  await card.click()
  await expect(wrap).toHaveAttribute('data-grown', '')
  await composer.click()
  await composer.fill('A draft')
  await expect(wrap).toHaveAttribute('data-grown', '')
  await day.click(outside)
  await expect(wrap).toHaveCount(0)
  await expect(composer).toHaveValue('A draft')

  await card.click()
  const edit = page.getByRole('button', { name: 'Edit', exact: true })
  await edit.click()
  const title = page.getByRole('textbox', { name: 'Title' })
  await title.fill('Unsaved')
  await title.press('Escape')
  await expect(edit).toBeFocused()
  await edit.click()
  await expect(title).toHaveValue('Open studio')
  await day.click(outside)
  await expect(wrap).toHaveCount(0)

  await page.getByRole('button', { name: /Study notes/ }).click()
  await page.getByRole('button', { name: 'Add to calendar' }).click()
  await page.getByLabel('Start time').click()
  await expect(page.getByRole('button', { name: 'Close time picker' })).toBeVisible()
  await day.click(outside)
  await expect(wrap).toHaveCount(0)
})

test('Escape returns to details from a question, an outside press folds both', async ({ page }) => {
  await openToday(page, { findings: [{
    id: 'guide', kind: 'study', idea_id: null, summary: 'Compare two methods.',
    expires_at: '2026-12-18T09:00:00', version: 'v3', sources: [],
  }] })
  await page.getByRole('button', { name: /Compare two methods/ }).click()
  const ask = page.getByRole('button', { name: 'Ask Splash', exact: true })
  const field = page.getByRole('textbox', { name: 'Ask about this finding' })
  await ask.click()
  await field.fill('Draft')
  await field.press('Escape')
  await expect(ask).toBeFocused()
  await ask.click()
  await expect(field).toHaveValue('Draft')
  await page.locator('[data-day-scroll]').click(outside)
  await expect(page.locator('.splash')).not.toHaveAttribute('data-away', '')
  await expect(ask).toBeHidden()
})

test.describe('touch dismissal', () => {
  test.use({ hasTouch: true })
  test('opening Apps from the narrow chats sheet preserves the day panel underneath', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 760 })
    const card = await openToday(page)
    await card.tap()
    const wrap = page.locator('.island-wrap')
    await expect(wrap).toHaveAttribute('data-grown', '')
    await page.getByRole('button', { name: 'Chats', exact: true }).tap()
    await page.getByRole('button', { name: 'Apps', exact: true }).tap()
    await page.getByRole('menuitem', { name: 'Clock' }).tap()
    const close = page.getByRole('button', { name: 'Close Clock' })
    await expect(close).toBeVisible()
    await expect(wrap).toHaveAttribute('data-grown', '')
    await close.tap()
    await expect(page.getByRole('heading', { name: 'Open studio' })).toBeFocused()
  })

  test('a tap outside dismisses a notice and a day panel, a touch that scrolls does not', async ({ page }) => {
    const card = await openToday(page, { phase: 'offer', nudge: 'notes', can_start: true, ideas })
    const day = page.locator('[data-day-scroll]')
    const wrap = page.locator('.island-wrap')
    await expect(wrap).toHaveAttribute('data-grown', '')
    await day.tap(outside)
    await expect(wrap).toHaveCount(0)
    await expect(page.getByRole('button', { name: /Study notes/ })).toBeVisible()
    await card.tap()
    await expect(wrap).toHaveAttribute('data-grown', '')
    await day.dispatchEvent('pointerdown', { pointerType: 'touch' })
    await day.dispatchEvent('pointercancel', { pointerType: 'touch' })
    await day.dispatchEvent('click')
    await expect(wrap).toHaveAttribute('data-grown', '')
    await day.tap(outside)
    await expect(wrap).toHaveCount(0)
  })
})

test('Today, Splash and the open Island share the compact scale', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const card = await openToday(page)
  const greeting = page.getByRole('heading', { level: 1 })
  expect(parseFloat(await greeting.evaluate(el => getComputedStyle(el).fontSize))).toBeCloseTo(27, 1)
  expect((await page.locator('.splash-body').boundingBox())!.width).toBeCloseTo(30.24, 1)
  expect((await page.getByRole('tabpanel').boundingBox())!.width).toBeCloseTo(777.6, 1)
  await card.click()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-grown', '')
  expect((await page.locator('.island').boundingBox())!.width).toBeCloseTo(720, 1)
  const close = page.getByRole('button', { name: 'Close Details' })
  expect((await close.boundingBox())!.width).toBeCloseTo(39.6, 1)
  expect((await close.locator('svg').boundingBox())!.width).toBeCloseTo(14.4, 1)
})

for (const reducedMotion of ['no-preference', 'reduce'] as const) {
  test(`Today details and Apps open and close with the same motion (${reducedMotion})`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion })
    const card = await openToday(page)
    const wrap = page.locator('.island-wrap')
    const splash = page.locator('.splash')
    // Record completed changes to the shell. A phase alone can pass even if nothing moves.
    const moves = await page.evaluateHandle(() => {
      const seen: { phase: string | null; property: string; duration: number }[] = []
      document.addEventListener('transitionend', (event) => {
        const section = event.target
        if (!(section instanceof Element) || !section.matches('.island')) return
        if (!['clip-path', 'opacity'].includes(event.propertyName)) return
        seen.push({
          phase: section.closest('.island-wrap')!.getAttribute('data-phase'),
          property: event.propertyName,
          duration: event.elapsedTime,
        })
      })
      return seen
    })
    const property = reducedMotion === 'reduce' ? 'opacity' : 'clip-path'
    const timings = []
    for (const name of ['Details', 'Apps']) {
      if (name === 'Details') await card.click()
      else await page.getByRole('button', { name: 'Apps', exact: true }).click()
      const region = page.getByRole('region', { name })
      await expect(region).toBeVisible()
      await expect(wrap).toHaveAttribute('data-grown', '')
      await expect(splash).toHaveAttribute('data-away', '')
      await region.getByRole('button', { name: name === 'Apps' ? 'Close apps' : 'Close Details' }).click()
      await expect(wrap).toHaveCount(0)
      await expect(splash).not.toHaveAttribute('data-away', '')
      if (name === 'Details') await expect(card).toBeFocused()
      const changes = await moves.evaluate(seen => seen.splice(0))
      expect(changes.map(change => [change.phase, change.property]), name).toEqual([
        ['open', property], ['closing', property],
      ])
      timings.push(changes.map(change => change.duration))
    }
    expect(timings[0]).toEqual(timings[1])
  })
}

test('Apps switches the open Today island to Clock and back to the same details', async ({ page }) => {
  const card = await openToday(page)
  await card.click()
  const wrap = page.locator('.island-wrap')
  const heading = page.getByRole('heading', { name: 'Open studio' })
  await expect(heading).toBeFocused()
  await expect(wrap).toHaveAttribute('data-grown', '')
  const phases = await wrap.evaluateHandle((element) => {
    const seen: string[] = []
    new MutationObserver(() => seen.push(element.getAttribute('data-phase')!))
      .observe(element, { attributes: true, attributeFilter: ['data-phase'] })
    return seen
  })
  await openClock(page)
  const close = page.getByRole('button', { name: 'Close Clock' })
  await expect(close).toBeVisible()
  await expect(wrap).toHaveAttribute('data-grown', '')
  await close.click()
  await expect(heading).toBeFocused()
  await expect(wrap).toHaveAttribute('data-grown', '')
  // Going via Apps must never collapse the day to Splash or replace its island.
  const changes = await phases.jsonValue()
  expect(changes).toContain('pill')
  expect(changes).not.toContain('closing')
  expect(changes.at(-1)).toBe('open')
  await page.keyboard.press('Escape')
  await expect(wrap).toHaveCount(0)
  await expect(card).toBeFocused()
})

test('the Today toggle separates the greeting and the brief, with direct links and optional source details', async ({ page }) => {
  await openToday(page, {
    ideas, mail_available: false, findings: [{
      id: 'guide', kind: 'study', idea_id: null, summary: 'Compare two methods.', carried: true,
      expires_at: '2026-12-18T09:00:00', version: 'v3', sources: [],
    }],
  })
  const toggle = page.getByRole('tablist', { name: 'Today' })
  const overview = toggle.getByRole('tab', { name: 'Overview' })
  const schedule = toggle.getByRole('tab', { name: 'Schedule' })
  const greeting = await page.getByRole('heading', { level: 1 }).boundingBox()
  const brief = page.getByRole('heading', { name: 'Morning brief' })
  const tabs = await toggle.boundingBox()
  expect(tabs!.y).toBeGreaterThan(greeting!.y + greeting!.height)
  expect((await brief.boundingBox())!.y).toBeGreaterThan(tabs!.y + tabs!.height)
  await expect(page.getByText('More to explore')).toHaveCount(0)
  const coverage = page.getByText(/didn’t check Mail overnight/)
  await expect(coverage).toBeHidden()
  await page.getByRole('button', { name: 'Brief sources' }).click()
  await expect(coverage).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(coverage).toBeHidden()
  const field = page.getByLabel('Message Splash')
  await field.fill('Draft')
  await overview.press('ArrowRight')
  await expect(schedule).toHaveAttribute('aria-selected', 'true')
  await expect(brief).toBeHidden()
  await schedule.press('ArrowLeft')
  await expect(overview).toHaveAttribute('aria-selected', 'true')
  await expect(field).toHaveValue('Draft')
  const next = await page.getByRole('button', { name: /Up next/ }).boundingBox()
  const suggestion = await page.getByRole('button', { name: /Suggested/ }).boundingBox()
  expect(suggestion!.y).toBeGreaterThan(next!.y + next!.height)
  await page.getByRole('button', { name: /Compare two methods/ }).click()
  await expect(page.getByRole('button', { name: 'Close details' })).toBeVisible()
})
