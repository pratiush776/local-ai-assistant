import type { Page } from '@playwright/test'
import type { Day, Morning } from '../src/core/day'
import { expect, test } from './fixtures'

// The stand-in supplies Apps. Give Today a single upcoming event in the practical overview.
async function openToday(page: Page, overrides: Partial<Morning> = {}, preview = /Open studio/, stale = false) {
  const date = '2026-12-16'
  const day: Day = {
    date, today: date, now: '08:48', revision: 1, seed: null, review: null,
    proposal: null, accepted: null, proposal_stale: false, accepted_stale: stale,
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
  await page.route('**/v0/day?offset=0&overview=true', (route) => route.fulfill({ json: day }))
  await page.goto('/today')
  const card = page.getByRole('button', { name: preview })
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

test('local Today keeps a draft through tomorrow and returns to the live schedule', async ({ page }) => {
  const card = await openToday(page, { live: true, name: '', mail_available: false })
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  const box = page.getByRole('textbox', { name: 'Message Splash' })
  await expect(page.getByRole('group', { name: 'Demo clock' })).toHaveCount(0)
  await box.fill('My draft')
  await expect(page.getByRole('button', { name: /^Plan\b/ })).toHaveCount(0)
  await page.getByRole('tab', { name: 'Schedule' }).click()
  const plan = button('Plan today or tomorrow')
  await expect(plan).toHaveText('Plan')
  await plan.click()
  await button('Tomorrow').click()
  await expect(button('Tomorrow')).toHaveAttribute('aria-pressed', 'true')
  await button('Back to Today').click()
  await expect(card).toBeVisible()
  await expect(plan).toHaveCount(0)
  await expect(box).toHaveValue('My draft')
  await page.getByRole('tab', { name: 'Schedule' }).click()
  await expect(page.locator('[data-appointment="10:00"]')).toBeVisible()
})

test('the sample profile keeps Plan beside the Schedule date and the demo clock separate on a small phone', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 680 })
  await page.route('**/v0/status', async route => {
    const response = await route.fetch()
    await route.fulfill({ response, json: { ...await response.json(), demo_at: '2026-12-16T08:48:00' } })
  })
  const card = await openToday(page)
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  await expect(page.getByRole('button', { name: /^Plan\b/ })).toHaveCount(0)
  await button('Demo clock').click()
  await expect(button('Reset demo')).toBeVisible()
  await page.keyboard.press('Escape')
  await page.getByRole('tab', { name: 'Schedule' }).click()
  await expect(button('Demo clock')).toBeVisible()
  const header = page.locator('[data-day-scroll] header').first()
  const plan = header.getByRole('button', { name: 'Plan today or tomorrow' })
  await expect(plan).toBeInViewport()
  const date = (await header.locator('time').boundingBox())!
  const action = (await plan.boundingBox())!
  const toggle = (await header.getByRole('tablist').boundingBox())!
  expect(action.x).toBeGreaterThanOrEqual(date.x + date.width)
  expect(action.x + action.width).toBeLessThanOrEqual(toggle.x)
  await plan.click()
  await button('Tomorrow').click()
  await expect(button('Tomorrow')).toHaveAttribute('aria-pressed', 'true')
  await button('Back to Today').click()
  await expect(card).toBeVisible()
  await expect(button('Demo clock')).toBeVisible()
})

test('a starter needs no invented free time or finish estimate', async ({ page }) => {
  const starter = await openToday(page, { live: true, name: '', minutes_free: null, suggested_id: 'notes',
    items: [], ideas }, /Suggested.*Study notes/)
  await expect(starter).toBeVisible()
  await expect(starter).not.toContainText('Finish at')
  await starter.click()
  await expect(page.getByRole('button', { name: 'Add to calendar' })).toBeVisible()
})

test('a commitment opens its Island and can jump to the matching Schedule entry', async ({ page }) => {
  const card = await openToday(page)
  await card.click()
  await expect(page.getByRole('heading', { name: 'Open studio' })).toBeVisible()
  await page.getByRole('button', { name: 'Show in Schedule' }).click()
  const event = page.locator('[data-appointment="10:00"]')
  await expect(event).toBeInViewport()
  // Scoped experiments have no live planner, even in Schedule.
  await expect(page.getByRole('button', { name: /^Plan\b/ })).toHaveCount(0)
  await event.click()
  await expect(page.getByRole('heading', { name: 'Open studio' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Show in Schedule' })).toHaveCount(0)
})

test('the stack sits inside the composer edges, remembers dismissal and keeps the event', async ({ page }) => {
  const card = await openToday(page, { ideas })
  const stack = page.getByRole('list', { name: 'Notifications' })
  const composer = page.getByRole('textbox', { name: 'Message Splash' })
  await composer.fill('Draft')
  for (const width of [375, 1440]) {
    await page.setViewportSize({ width, height: 812 })
    const box = (await stack.boundingBox())!
    const form = await composer.evaluate(el => el.closest('form')!.getBoundingClientRect().toJSON())
    expect(box.x).toBeGreaterThan(form.x)
    expect(box.x + box.width).toBeLessThan(form.right)
    expect(box.y + box.height).toBeLessThan(form.y)
    expect(form.y - (box.y + box.height)).toBeLessThan(32)
  }
  const cross = stack.getByRole('button', { name: 'Dismiss notification' })
  await expect(cross.first()).toHaveAccessibleDescription('Open studio')
  await cross.first().press('Enter')
  await expect(card).toHaveCount(0)
  await expect(cross).toHaveCount(1)
  await expect(cross).toBeFocused()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await expect(composer).toHaveValue('Draft')
  await page.getByRole('tab', { name: 'Schedule' }).click()
  await expect(page.locator('[data-appointment="10:00"]')).toContainText('Open studio')
  await page.getByRole('tab', { name: 'Overview' }).click()
  await expect(stack).not.toContainText('Open studio')
  await page.reload()
  await expect(stack).toContainText('Study notes')
  await expect(stack).not.toContainText('Open studio')
  await cross.click()
  await expect(stack).toHaveCount(0)
  await expect(page.getByRole('tab', { name: 'Overview' })).toBeFocused()
})

test('new arrivals precede unchanged toasts and one trackpad burst dismisses at most one', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  const choices = [...ideas]
  await openToday(page, { ideas: choices })
  const rows = page.locator('[data-toast]')
  await expect(rows.first()).toContainText('Open studio')
  choices[0] = { ...ideas[0], id: 'drawing', title: 'Sketch a leaf' }
  await page.reload()
  await expect(rows.first()).toContainText('Sketch a leaf')
  await expect(rows.last()).toContainText('Open studio')
  const saved = await page.evaluate(() => JSON.stringify(sessionStorage))
  expect(saved).not.toMatch(/Sketch a leaf|Open studio|Workshop 2|Short review/)
  await rows.first().dispatchEvent('wheel', { deltaX: 96, deltaY: 2 })
  await rows.last().dispatchEvent('wheel', { deltaX: 100, deltaY: 1 })
  await expect(rows).toHaveCount(1)
  await expect(rows).toContainText('Open studio')
  await expect(page.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true')
  await expect(page.locator('.island-wrap')).toHaveCount(0)
})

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
    expires_at: '2026-12-18T09:00:00', version: 'v3', sources: [{ title: 'Class handout', text: 'Contrast the options in your notes.' }],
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
  const greetingSize = await greeting.evaluate(el =>
    parseFloat(getComputedStyle(el).fontSize) / parseFloat(getComputedStyle(document.documentElement).fontSize))
  expect(greetingSize).toBeGreaterThanOrEqual(1)
  expect(greetingSize).toBeLessThanOrEqual(1.5)
  expect((await page.locator('.splash-body').boundingBox())!.width).toBeCloseTo(30.24 * 1.2, 1)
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

test('brief and related rows have a padded translucent hover without changing the type or layout', async ({ page }) => {
  const finding = {
    kind: 'study' as const, idea_id: null, expires_at: '2026-12-18T09:00:00', version: 'v3', sources: [{ title: 'Class handout', text: 'Contrast the options in your notes.' }],
  }
  await openToday(page, { findings: [
    { ...finding, id: 'notes', summary: 'Review your notes.' },
    { ...finding, id: 'guide', summary: 'Compare two methods.', carried: true },
  ] })
  const brief = page.getByRole('region', { name: 'Morning brief' })
  const related = brief.getByRole('list', { name: 'Related items' })
  for (const row of [brief.getByRole('button', { name: 'Review your notes.' }), related.getByRole('button')]) {
    const appearance = () => row.evaluate(el => {
      const style = getComputedStyle(el)
      return {
        padding: Math.min(...[style.paddingLeft, style.paddingRight, style.paddingTop, style.paddingBottom].map(parseFloat)),
        font: style.fontSize, weight: style.fontWeight, color: style.color, height: el.getBoundingClientRect().height,
      }
    })
    const before = await appearance()
    expect(before.padding).toBeGreaterThan(0)
    await expect(row).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
    await row.hover()
    // Chromium serialises translucent backgrounds as rgba(..., 0.x) or color(... / 0.x).
    await expect(row).toHaveCSS('background-color', /[,/] 0\.\d+\)$/)
    expect(await appearance()).toEqual(before)
  }
})

test('Today keeps the short heading and card timing readable on a phone', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 750 })
  const card = await openToday(page, { ideas })
  const greeting = await page.getByRole('heading', { level: 1 }).boundingBox()
  const tabs = await page.getByRole('tablist', { name: 'Today' }).boundingBox()
  expect(tabs!.x).toBeGreaterThanOrEqual(greeting!.x + greeting!.width)
  expect(tabs!.y).toBeLessThan(greeting!.y + greeting!.height)
  await expect(card).toContainText('In 1 h 12 min')
  const suggested = page.getByRole('button', { name: /Suggested/ })
  await expect(suggested).toContainText('7 min')
  await expect(suggested.locator('time')).toHaveAttribute('datetime', '08:55')
  await expect(suggested).toContainText('1 h 5 min to spare')
  for (const row of [card, suggested]) {
    expect(await row.evaluate(el => el.scrollWidth - el.clientWidth)).toBe(0)
  }
})

test.describe('Today on a touch phone', () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 375, height: 750 } })

  test('Today keeps the greeting and tabs clear of Apps, including after rotating', async ({ page }) => {
    await openToday(page)
    const greeting = page.getByRole('heading', { level: 1 })
    const switcher = page.getByRole('tablist', { name: 'Today' })
    const schedule = switcher.getByRole('tab', { name: 'Schedule' })
    // The visual pill is smaller than its touch targets.
    expect((await switcher.boundingBox())!.height).toBeLessThan(40)
    expect((await schedule.boundingBox())!.height).toBeGreaterThanOrEqual(44)
    await page.getByRole('button', { name: 'Open apps' }).tap()
    await expect(page.locator('.island-wrap')).toHaveAttribute('data-grown', '')
    for (const viewport of [{ width: 375, height: 750 }, { width: 812, height: 375 }]) {
      await page.setViewportSize(viewport)
      await expect.poll(async () => {
        const drawer = (await page.locator('.island-content').boundingBox())!
        const name = (await greeting.boundingBox())!
        const tab = (await schedule.boundingBox())!
        const pane = (await page.locator('[data-day-scroll]').boundingBox())!
        return Math.min(name.y, tab.y) > drawer.y + drawer.height &&
          Math.max(name.y + name.height, tab.y + tab.height) < pane.y + pane.height
      }).toBe(true)
    }
    await schedule.tap()
    await expect(schedule).toHaveAttribute('aria-selected', 'true')
    await expect(page.locator('.island-wrap')).toHaveCount(0)
  })
})

test('the Today pill slides beside the greeting and switches the content directly below', async ({ page }) => {
  await openToday(page, {
    ideas, mail_available: false, findings: [{
      id: 'guide', kind: 'study', idea_id: null, summary: 'Compare two methods.', carried: true,
      expires_at: '2026-12-18T09:00:00', version: 'v3', sources: [{ title: 'Class handout', text: 'Contrast the options in your notes.' }],
    }],
  })
  const toggle = page.getByRole('tablist', { name: 'Today' })
  const overview = toggle.getByRole('tab', { name: 'Overview' })
  const schedule = toggle.getByRole('tab', { name: 'Schedule' })
  const greeting = await page.getByRole('heading', { level: 1 }).boundingBox()
  const brief = page.getByRole('heading', { name: 'Morning brief' })
  const tabs = await toggle.boundingBox()
  expect(tabs!.x).toBeGreaterThanOrEqual(greeting!.x + greeting!.width)
  expect(tabs!.y).toBeLessThan(greeting!.y + greeting!.height)
  expect(tabs!.y + tabs!.height).toBeGreaterThan(greeting!.y)
  const rem = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize))
  expect(tabs!.height).toBeLessThan(2.25 * rem)
  const header = (await page.locator('[data-day-scroll] header').first().boundingBox())!
  const gap = (await brief.boundingBox())!.y - (header.y + header.height)
  expect(gap).toBeGreaterThanOrEqual(2 * rem)
  expect(gap).toBeLessThan(3 * rem)
  await expect(toggle).not.toHaveCSS('background-color', 'rgba(0, 0, 0, 0)')
  const indicator = toggle.locator('span[aria-hidden="true"]')
  const center = (part: typeof toggle) => part.evaluate(el => {
    const box = el.getBoundingClientRect()
    return box.x + box.width / 2
  })
  await expect(indicator).toBeVisible()
  await expect.poll(() => center(indicator)).toBeCloseTo(await center(overview), 0)
  expect((await overview.boundingBox())!.width).toBeCloseTo((await schedule.boundingBox())!.width, 0)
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
  await expect(schedule).toBeFocused()
  await expect.poll(() => center(indicator)).toBeCloseTo(await center(schedule), 0)
  await expect(brief).toBeHidden()
  await schedule.press('ArrowLeft')
  await expect(overview).toHaveAttribute('aria-selected', 'true')
  await expect(overview).toBeFocused()
  await expect.poll(() => center(indicator)).toBeCloseTo(await center(overview), 0)
  await expect(field).toHaveValue('Draft')
  const next = await page.getByRole('button', { name: /Up next/ }).boundingBox()
  const suggestion = await page.getByRole('button', { name: /Suggested/ }).boundingBox()
  expect(suggestion!.y).toBeGreaterThan(next!.y + next!.height)
  await page.getByRole('button', { name: /Compare two methods/ }).click()
  await expect(page.getByRole('button', { name: 'Close details' })).toBeVisible()
})

test('calendar brief reveals the reason, navigates to the relevant hour and returns to Now', async ({ page }) => {
  const day = '2026-12-16T'
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await openToday(page, {
    items: [
      { kind: 'event', title: 'Open studio', start: day + '10:00:00', end: day + '11:00:00', location: 'Workshop 2', leave_at: null, update: null },
      { kind: 'event', title: 'Rehearsal', start: day + '11:30:00', end: day + '12:30:00', location: 'Theatre', leave_at: null, update: null },
      { kind: 'reminder', title: 'Return keys', start: day + '17:00:00', end: null, location: null, leave_at: null, update: null },
    ],
    ideas: [...ideas, { ...ideas[0], id: 'later', minutes: 80, title: 'Studio cleanup', can_start: false, slots: ['13:30'] }],
  })
  const brief = page.getByRole('region', { name: 'Morning brief' })
  await brief.getByRole('button', { name: /get from Workshop 2 to Theatre/ }).click()
  await expect(page.getByRole('heading', { name: 'Time between locations' })).toBeVisible()
  await expect(page.getByText('Rehearsal', { exact: true })).toBeVisible()
  await expect(page.getByText(/Travel time isn’t/)).toBeVisible()
  await page.getByRole('button', { name: 'Close details' }).click()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await brief.getByRole('button', { name: /longest gap/ }).click()
  await expect(page.getByRole('heading', { name: 'Open time today' })).toBeVisible()
  await expect(page.getByText(/Before reminder · Return keys/)).toBeVisible()
  await page.getByRole('button', { name: 'Show in Schedule' }).click()
  await expect(page.getByRole('tab', { name: 'Schedule' })).toHaveAttribute('aria-selected', 'true')
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await expect(page.locator('[data-hour="13:00"]')).toBeInViewport()
  await expect(page.locator('[data-hour="09:00"]')).not.toBeInViewport()
  await page.getByRole('button', { name: 'Now', exact: true }).click()
  await expect(page.locator('[data-hour="09:00"]')).toBeInViewport()
  const activities = page.getByRole('list', { name: 'Proposed activities' })
  await expect(activities.getByRole('button', { name: /Study notes.*Fits now/ })).toBeInViewport()
  await expect(activities.getByRole('button', { name: /Studio cleanup.*Later/ })).toBeInViewport()
  await expect(page.getByRole('button', { name: 'Next activity' })).toHaveCount(0)
  await page.locator('[data-appointment="10:00"]').click()
  await expect(page.getByRole('heading', { name: 'Open studio' })).toBeVisible()
})

test('a reschedule shows what changed and summary-only findings have no empty Island', async ({ page }) => {
  const day = '2026-12-16T'
  const base = { idea_id: null, expires_at: day + '11:00:00', version: '1', sources: [] }
  await openToday(page, { findings: [
    { ...base, kind: 'study', id: 'note', summary: 'Bring a notebook.' },
    { ...base, kind: 'update', id: 'move', summary: 'Start time changed.', schedule_change: {
      title: 'Class', previous_start: day + '10:15:00', start: day + '10:00:00', end: day + '11:00:00', received: day + '08:40:00',
    } },
  ] })
  const brief = page.getByRole('region', { name: 'Morning brief' })
  await expect(brief.getByText('Bring a notebook.')).toBeVisible()
  await expect(brief.getByRole('button', { name: /Bring a notebook/ })).toHaveCount(0)
  await brief.getByRole('button', { name: /Class moved 15 min earlier/ }).click()
  await expect(page.getByText(/Previously/)).toContainText('10:15 AM')
  await expect(page.getByText(/Calendar updated at/)).toContainText('8:40 AM')
  await expect(page.getByText('Starts in 1 h 12 min.')).toBeVisible()
  await page.getByRole('button', { name: 'Show in Schedule' }).click()
  await expect(page.locator('[data-appointment="10:00"]')).toBeInViewport()
})

const view = 'a'.repeat(64)
const question = 'What do I need for this?'

async function submitted(page: Page) {
  const composer = page.getByRole('textbox', { name: 'Message Splash' })
  await composer.fill(question)
  const posted = page.waitForRequest(req => req.method() === 'POST' && req.url().endsWith('/messages'))
  await composer.press('Enter')
  const body = (await posted).postDataJSON()
  expect(body.text).toBe(question)
  return body.screen
}

test('the composer sends a reference to the open brief without copying its text into chat', async ({ page }) => {
  await openToday(page, { view_id: view, findings: [{
    id: 'guide', kind: 'study', idea_id: null, summary: 'Compare two methods.',
    expires_at: '2026-12-18T09:00:00', version: 'v3', sources: [{ title: 'Handout', text: 'Check your notes.' }],
  }] })
  await page.getByRole('button', { name: /Compare two methods/ }).click()
  await expect(page.getByPlaceholder('Ask about this brief item…')).toBeVisible()
  expect(await submitted(page)).toEqual({ app: 'today', view, kind: 'finding', indices: [0] })
})

test('the current schedule selection replaces a closed one and follows the original day order', async ({ page }) => {
  const date = '2026-12-16T'
  await openToday(page, { view_id: view, items: [
    { kind: 'event', title: 'Open studio', start: date + '10:00:00', end: date + '11:00:00', location: null, leave_at: null, update: null },
    { kind: 'reminder', title: 'Return keys', start: date + '11:15:00', end: null, note: 'Red tag', location: null, leave_at: null, update: null },
  ] })
  await page.getByRole('tab', { name: 'Schedule' }).click()
  await page.locator('[data-appointment="10:00"]').click()
  await expect(page.getByPlaceholder('Ask about this schedule item…')).toBeVisible()
  await page.getByRole('button', { name: 'Close details' }).click()
  await expect(page.getByPlaceholder('Message Splash')).toBeVisible()
  await page.locator('[data-appointment="11:15"]').click()
  await expect(page.getByPlaceholder('Ask about this schedule item…')).toBeVisible()
  expect(await submitted(page)).toEqual({ app: 'today', view, kind: 'item', indices: [1] })
})

test('a draft only takes the Island still visible at Send', async ({ page }) => {
  const card = await openToday(page, { view_id: view })
  await card.click()
  const field = page.getByRole('textbox', { name: 'Message Splash' })
  await expect(field).toHaveAttribute('placeholder', /schedule item/)
  await field.fill(question)
  await page.locator('[data-day-scroll]').click(outside)
  await expect(field).toHaveValue(question)
  await expect(field).toHaveAttribute('placeholder', 'Message Splash')
  expect(await submitted(page)).toBeNull()
})

test('an app covering a day selection supplies its own screen', async ({ page }) => {
  const card = await openToday(page, { view_id: view })
  await card.click()
  await expect(page.getByPlaceholder('Ask about this schedule item…')).toBeVisible()
  await openClock(page)
  await expect(page.getByPlaceholder('Message Splash')).toBeVisible()
  expect(await submitted(page)).toMatchObject({ app: 'clock' })
})

test('a detail measures the portal before opening even when the first resize notification is late', async ({ page }) => {
  // Withhold only the content observer. The first frame must be correct
  // independently of when the browser delivers resize notifications.
  await page.addInitScript(() => {
    window.ResizeObserver = class extends ResizeObserver {
      override observe(target: Element, options?: ResizeObserverOptions) {
        if (!target.matches('.island-content')) super.observe(target, options)
      }
    }
  })
  const card = await openToday(page)
  await card.click()
  const panel = page.locator('.island-wrap[data-phase=open] .island')
  const size = await panel.evaluate(el => ({
    clip: parseFloat(getComputedStyle(el).getPropertyValue('--island-h')),
    body: el.querySelector<HTMLElement>('.island-content')!.offsetHeight,
  }))
  expect(size.body).toBeGreaterThan(0)
  expect(size.clip).toBe(size.body)
})

test('switching details keeps the Island open and reversing a close reveals content immediately', async ({ page }) => {
  const card = await openToday(page, { ideas })
  await card.click()
  const wrap = page.locator('.island-wrap')
  await expect(wrap).toHaveAttribute('data-grown', '')
  const next = page.getByRole('button', { name: /Study notes/ })
  await next.hover()
  await page.mouse.down()
  await expect(wrap).toHaveAttribute('data-phase', 'open')
  await page.mouse.up()
  await expect(wrap.getByRole('heading', { name: 'Study notes' })).toBeVisible()
  await expect(wrap).toHaveAttribute('data-grown', '')
  // Reverse while the outgoing clip is still in flight.
  await page.getByRole('button', { name: 'Close details' }).click()
  await expect(wrap).toHaveAttribute('data-phase', 'closing')
  await card.click()
  await expect(wrap).toHaveAttribute('data-reopening', '')
  await expect(wrap.locator('.island-content')).toHaveCSS('transition-delay', '0s')
  await expect(wrap).toHaveAttribute('data-grown', '')
  await expect(wrap.getByRole('heading', { name: 'Open studio' })).toBeVisible()
})

test('an outdated plan explains missing blocks and offers review without rescheduling', async ({ page }) => {
  const writes: string[] = []
  page.on('request', req => {
    if (req.method() !== 'GET' && req.url().includes('/v0/day')) writes.push(req.url())
  })
  await openToday(page, { live: true }, /Open studio/, true)
  await expect(page.getByText(/Plan blocks are hidden/)).toBeVisible()
  await page.getByRole('tab', { name: 'Schedule' }).click()
  await page.getByRole('button', { name: 'Review plan' }).click()
  await expect(page.getByRole('button', { name: 'Back to Today' })).toBeVisible()
  expect(writes).toEqual([])
})

test('one reviewed request stays untimed across Overview, its Island and Schedule', async ({ page }) => {
  const findings: NonNullable<Morning['findings']> = [{
    id: 'tomorrow-cut', kind: 'pickup', idea_id: null, version: '1', expires_at: '2026-12-17T00:00:00',
    summary: 'Rough cut the opening · 20 min · after lunch',
    pickup: { revision: 2, detail: 'Open on the dog. Cut to the crowd. Return to the dog.' },
    sources: [{ title: 'Your request', text: 'Let’s try that opening tomorrow.', published: '2026-12-15T18:12:00-05:00' }],
  }]
  const edits: unknown[] = []
  await page.route('**/v0/owner/tomorrow-cut', route => {
    const change = route.request().postDataJSON()
    edits.push(change)
    if (change.action === 'edit') findings[0] = {
      ...findings[0], version: '2', summary: change.text, pickup: { revision: 3, detail: '' },
      sources: [{ title: 'Your request', text: change.text }],
    }
    else findings.splice(0, 1)
    return route.fulfill({ json: {} })
  })
  const item = await openToday(page, { live: true, items: [], findings }, /Rough cut the opening/)
  await expect(item).toContainText('20 min · after lunch')
  await item.click()
  await expect(page.getByText(/Return to the dog/)).toBeVisible()
  await expect(page.getByText(/Let’s try that opening tomorrow/)).toBeVisible()
  await page.getByRole('button', { name: 'Edit', exact: true }).click()
  await page.getByRole('textbox', { name: 'Suggestion for today' }).fill('Cut the opening · 15 min')
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByRole('button', { name: /Cut the opening/ })).toBeVisible()
  await page.getByRole('tab', { name: 'Schedule' }).click()
  const row = page.getByRole('button', { name: /Cut the opening.*No time set/ })
  await row.click()
  await expect(page.getByText(/Return to the dog/)).toHaveCount(0)
  await page.getByRole('button', { name: 'Dismiss', exact: true }).click()
  await expect(row).toHaveCount(0)
  await page.getByRole('tab', { name: 'Overview' }).click()
  await expect(page.getByRole('button', { name: /Cut the opening/ })).toHaveCount(0)
  expect(edits).toEqual([
    { action: 'edit', revision: 2, text: 'Cut the opening · 15 min' },
    { action: 'dismiss', revision: 3 },
  ])
})
