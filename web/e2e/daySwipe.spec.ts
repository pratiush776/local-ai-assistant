import type { Locator, Page } from '@playwright/test'
import { expect, test } from './fixtures'

test('horizontal trackpad travel switches once per gesture and keeps keyboard focus in the tablist', async ({ page }) => {
  await page.goto('/today')
  const overview = page.getByRole('tab', { name: 'Overview' })
  const schedule = page.getByRole('tab', { name: 'Schedule' })
  const panel = page.getByRole('tabpanel')
  await overview.focus()
  // Keep the short deltas and their recoil within one trackpad burst.
  await panel.evaluate(element => {
    for (const deltaX of [24, 24, 24, 24, -120]) {
      element.dispatchEvent(new WheelEvent('wheel', { deltaX, deltaY: 1, bubbles: true, cancelable: true }))
    }
  })
  await expect(schedule).toHaveAttribute('aria-selected', 'true')
  await expect(schedule).toBeFocused()
  const hours = page.locator('[data-day-timeline]')
  await hours.hover()
  await page.waitForTimeout(220) // A new gesture after the first one settles.
  await page.mouse.wheel(-100, 2)
  await expect(overview).toHaveAttribute('aria-selected', 'true')
  await expect(overview).toBeFocused()
})

test('zoom, vertical scroll, the composer and open details never switch the background panel', async ({ page }) => {
  await page.goto('/today')
  const panel = page.getByRole('tabpanel')
  const overview = page.getByRole('tab', { name: 'Overview' })
  await panel.dispatchEvent('wheel', { deltaX: 120, ctrlKey: true })
  await expect(overview).toHaveAttribute('aria-selected', 'true')
  await page.waitForTimeout(220)
  await panel.dispatchEvent('wheel', { deltaX: 90, deltaY: 180 })
  await page.getByRole('textbox', { name: 'Message Splash' }).dispatchEvent('wheel', { deltaX: 120 })
  await page.getByRole('button', { name: /Open studio/ }).click()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-grown', '')
  await panel.dispatchEvent('wheel', { deltaX: 120 })
  await expect(overview).toHaveAttribute('aria-selected', 'true')
})

test('reduced motion skips panel movement for both taps and keyboard navigation', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/today')
  const schedule = page.getByRole('tab', { name: 'Schedule' })
  await schedule.click()
  await expect(schedule).toHaveAttribute('aria-selected', 'true')
  expect(await page.getByRole('tabpanel').evaluate(panel => panel.getAnimations().length)).toBe(0)
  await schedule.press('ArrowLeft')
  await expect(page.getByRole('tab', { name: 'Overview' })).toBeFocused()
})

async function swipe(page: Page, area: Locator, dx: number, dy: number) {
  const session = await page.context().newCDPSession(page)
  const box = (await area.boundingBox())!
  const x = box.x + box.width / 2
  const y = box.y + box.height / 2
  await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
  for (const step of [0.35, 0.7, 1]) {
    await session.send('Input.dispatchTouchEvent', {
      type: 'touchMove', touchPoints: [{ x: x + dx * step, y: y + dy * step }],
    })
  }
  await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await session.detach()
}

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

  test('swiping a toast dismisses just that notice without opening the Island or changing tabs', async ({ page }) => {
    await page.goto('/today')
    const toast = page.locator('[data-toast] [data-day-detail]').first()
    await expect(toast).toBeInViewport()
    const count = await page.locator('[data-toast]').count()
    await swipe(page, toast, -25, 2)
    await expect(page.locator('[data-toast]')).toHaveCount(count)
    await expect(page.locator('.island-wrap')).toHaveCount(0)
    await swipe(page, toast, -115, 4)
    await expect(page.locator('[data-toast]')).toHaveCount(count - 1)
    await expect(page.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true')
    await expect(page.locator('.island-wrap')).toHaveCount(0)
  })

  test('a sideways swipe changes panels in either direction and a vertical swipe scrolls hours', async ({ page }) => {
    await page.goto('/today')
    const overview = page.getByRole('tab', { name: 'Overview' })
    const schedule = page.getByRole('tab', { name: 'Schedule' })
    const panel = page.getByRole('tabpanel')
    await expect(overview).toHaveAttribute('aria-selected', 'true')
    await swipe(page, panel, -30, 0)
    await expect(overview).toHaveAttribute('aria-selected', 'true')
    await swipe(page, panel, -120, 8)
    await expect(schedule).toHaveAttribute('aria-selected', 'true')
    const hours = page.locator('[data-day-timeline]')
    const before = await hours.evaluate(list => list.scrollTop)
    await swipe(page, hours, 6, -95)
    await expect.poll(() => hours.evaluate(list => list.scrollTop)).toBeGreaterThan(before)
    await expect(schedule).toHaveAttribute('aria-selected', 'true')
    await swipe(page, hours, 120, -5)
    await expect(overview).toHaveAttribute('aria-selected', 'true')
    await expect(page.locator('.island-wrap')).toHaveCount(0)
  })
})
