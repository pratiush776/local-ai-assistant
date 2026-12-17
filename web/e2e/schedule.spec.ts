import type { Day } from '../src/core/day'
import { expect, test } from './fixtures'

test('Now follows the current time beyond either edge and returns keyboard focus to the hours', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/today')
  await page.getByRole('tab', { name: 'Schedule' }).click()
  const pane = page.locator('[data-day-timeline]')
  const jump = page.getByRole('button', { name: 'Now', exact: true })
  const current = pane.locator('[data-hour="08:00"]')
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
  await page.route('**/v0/day?offset=0', async route => {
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
