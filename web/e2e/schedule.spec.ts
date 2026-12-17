import type { Day } from '../src/core/day'
import { expect, test } from './fixtures'

test('Now follows the current time beyond either edge and returns keyboard focus to the hours', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/today')
  await page.getByRole('tab', { name: 'Schedule' }).click()
  const pane = page.locator('[data-day-timeline]')
  const jump = page.getByRole('button', { name: 'Now', exact: true })
  const current = pane.locator('[data-hour="08:00"]')
  await expect(page.getByRole('heading', { name: 'Schedule' })).toHaveCount(0)
  await expect(pane).toHaveAccessibleName('Schedule')
  await expect(pane).toHaveCSS('scrollbar-width', 'none')
  await expect(current).toBeInViewport()
  await expect(jump).toHaveCount(0)

  await pane.evaluate(el => { el.scrollTop = el.scrollHeight })
  await expect(jump).toBeInViewport()
  const bounds = (await pane.boundingBox())!
  expect(Math.abs((await jump.boundingBox())!.y - bounds.y)).toBeLessThan(2)

  // Crossing the whole grid in one jump must also change direction.
  await pane.evaluate(el => { el.scrollTop = 0 })
  await expect.poll(async () => {
    const box = (await jump.boundingBox())!
    return Math.abs(box.y + box.height - bounds.y - bounds.height)
  }).toBeLessThan(2)
  await jump.press('Enter')
  await expect(pane).toBeFocused()
  await expect(current).toBeInViewport()
  await expect(jump).toHaveCount(0)
})

test('calendar and reminder notes appear as plain text only in the matching Island', async ({ page }) => {
  const note = 'Return <two> keys.\nUse the side entrance.'
  await page.route('**/v0/day?offset=0&overview=true', async route => {
    const response = await route.fetch()
    const day: Day = await response.json()
    const { items } = day.morning!
    items[0].note = 'Bring a sketchbook.'
    items.push({
      kind: 'reminder', title: 'Return keys', start: day.date + 'T11:15:00', end: null, note,
      location: null, update: null, leave_at: null,
    })
    await route.fulfill({ json: day })
  })
  await page.goto('/today')
  await page.getByRole('tab', { name: 'Schedule' }).click()
  const pane = page.locator('[data-day-timeline]')
  await expect(pane).not.toContainText('Use the side entrance.')
  await expect(pane).not.toContainText('Bring a sketchbook.')

  const island = page.locator('.island-wrap')
  await pane.getByRole('button', { name: /Return keys/ }).click()
  await expect(island.getByRole('heading', { name: 'Notes' })).toBeVisible()
  await expect(island.getByText(note)).toBeVisible()
  await expect(island).not.toContainText('Bring a sketchbook.')
  await page.getByRole('button', { name: 'Close details' }).click()
  await pane.getByRole('button', { name: /Open studio/ }).click()
  await expect(island.getByText('Bring a sketchbook.')).toBeVisible()
  await expect(island).not.toContainText('Use the side entrance.')
})

test('the current minute crosses a clickable event above the card without replacing hour labels', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'light' })
  await page.route('**/v0/day?offset=0&overview=true', async route => {
    const response = await route.fetch()
    const day: Day = await response.json()
    const morning = day.morning!
    morning.at = day.date + 'T09:04:00'
    morning.items = [{ ...morning.items[0], start: day.date + 'T08:30:00', end: day.date + 'T10:00:00' }]
    await route.fulfill({ json: day })
  })
  await page.goto('/today')
  await page.getByRole('tab', { name: 'Schedule' }).click()
  const pane = page.locator('[data-day-timeline]')
  const line = pane.locator('[data-now-line]')
  await expect(line).toBeInViewport()
  await expect(line).toHaveCSS('background-image', /radial-gradient/)
  const pitch = await line.evaluate(el => parseFloat(getComputedStyle(el).backgroundSize) /
    parseFloat(getComputedStyle(document.documentElement).fontSize))
  expect(pitch).toBeCloseTo(0.4)
  await expect(line).toHaveCSS('color', 'rgb(0, 0, 0)')
  await expect(line).toHaveCSS('opacity', '0.35')
  await expect(line).toHaveCSS('pointer-events', 'none')
  await expect(line).toBeEmpty()
  await expect(pane).not.toContainText('9:04')
  const hour = pane.locator('[data-hour="09:00"] span')
  await expect(hour.last()).toBeInViewport()
  for (const width of [375, 1280]) {
    await page.setViewportSize({ width, height: 812 })
    const marker = (await line.boundingBox())!
    const rule = (await hour.first().boundingBox())!
    const label = (await hour.last().boundingBox())!
    const spacing = await line.evaluate(el => parseFloat(getComputedStyle(el).backgroundSize))
    const overhang = spacing * (width === 375 ? 1 : 1.5)
    expect(rule.x - marker.x).toBeCloseTo(overhang, 1)
    expect(marker.x + marker.width - (rule.x + rule.width)).toBeCloseTo(overhang, 1)
    expect(await pane.evaluate(el => el.scrollWidth)).toBe(await pane.evaluate(el => el.clientWidth))
    expect(label.x + label.width).toBeLessThan(marker.x)
  }
  const card = pane.locator('[data-appointment="08:30"]')
  const layer = await card.evaluate(el => Number(getComputedStyle(el.closest('li')!).zIndex))
  expect(await line.evaluate(el => Number(getComputedStyle(el).zIndex))).toBeGreaterThan(layer)
  const box = (await line.boundingBox())!
  await page.mouse.click(box.x + box.width / 2, box.y + 1)
  await expect(page.getByRole('heading', { name: 'Open studio' })).toBeVisible()
})
