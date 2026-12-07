import { join } from 'node:path'
import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// The Settings dialog and its one section, Model, against the stand-in backend
// (mock/server.mjs: three models, one that can not use tools; a switch is busy while a turn
// runs). The stand-in keeps the model chosen across tests, so none assumes which one answers.

const SPARK = 'maternion/spark-x2.6:4b'
const QWEN = 'qwen3.5:9b-q4_K_M'
const GEMMA = 'gemma3:12b'

const settingsButton = (page: Page) =>
  page.getByRole('navigation', { name: 'Conversations' }).getByRole('button', { name: 'Settings' })

const dialog = (page: Page) => page.getByRole('dialog', { name: 'Settings' })

const row = (page: Page, model: string) => dialog(page).locator('label', { hasText: model })

/** Opens Settings from the docked panel and waits for the models. */
async function openSettings(page: Page) {
  await settingsButton(page).click()
  await expect(dialog(page).getByRole('radio')).toHaveCount(3)
}

/** The model that answers, as the dialog shows it once nothing is loading. */
async function current(page: Page): Promise<string> {
  await expect(dialog(page).getByText('Loading…')).toHaveCount(0, { timeout: 10_000 })
  const checked = dialog(page).locator('label', { has: page.locator('[role="radio"][aria-checked="true"]') })
  return (await checked.locator('span.text-row').innerText()).trim()
}

/** Picks `model` and waits for it to be loaded and selected. */
async function switchTo(page: Page, model: string) {
  await row(page, model).click()
  await expect(row(page, model).getByText('Loading…')).toBeVisible()
  await expect(row(page, model).getByText('Loading…')).toHaveCount(0, { timeout: 10_000 })
  await expect(row(page, model).getByRole('radio')).toHaveAttribute('aria-checked', 'true')
}

test.describe('at 1440 wide', () => {
  test.use({ viewport: { width: 1440, height: 900 } })

  test('Settings opens from the panel and lists the models, one that can not use tools off', async ({ page }) => {
    await page.goto('/')
    await openSettings(page)
    await expect(dialog(page).getByRole('heading', { name: 'Settings' })).toBeVisible()
    await expect(dialog(page).getByRole('heading', { name: 'Model' })).toBeVisible()
    await expect(
      dialog(page).getByText(
        'The model that answers. Splash was built and measured on Spark; another model may use its tools less reliably.',
      ),
    ).toBeVisible()
    await expect(row(page, SPARK)).toContainText('4.4B · 3.5 GB')
    await expect(row(page, QWEN)).toContainText('9.7B · 6.6 GB')
    await expect(row(page, GEMMA)).toContainText("12.2B · 8.1 GB · can't use tools")
    await expect(row(page, GEMMA).getByRole('radio')).toHaveAttribute('aria-disabled', 'true')
    await expect(row(page, SPARK).getByRole('radio')).toBeEnabled()

    const before = await current(page)
    await row(page, GEMMA).click({ force: true })
    await expect(row(page, GEMMA).getByRole('radio')).toHaveAttribute('aria-checked', 'false')
    await expect(row(page, before).getByRole('radio')).toHaveAttribute('aria-checked', 'true')
    await expect(dialog(page).getByRole('alert')).toHaveCount(0)
  })

  test('picking a model loads it, then it is the selected row, also after reopening', async ({ page }) => {
    await page.goto('/')
    await openSettings(page)
    const other = (await current(page)) === SPARK ? QWEN : SPARK
    await switchTo(page, other)
    await page.keyboard.press('Escape')
    await openSettings(page)
    await expect(row(page, other).getByRole('radio')).toHaveAttribute('aria-checked', 'true')
    if (other !== SPARK) await switchTo(page, SPARK) // the stand-in as it starts, for the next tests
  })

  test('while an answer is written, a pick is refused and the selection returns', async ({ page }) => {
    await page.goto('/')
    const field = page.getByLabel('Message Splash')
    await field.fill(`Tell me something slow ${Date.now()}`)
    await field.press('Enter')
    await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()

    await openSettings(page)
    const before = await current(page)
    const other = before === SPARK ? QWEN : SPARK
    await row(page, other).click()
    await expect(dialog(page).getByRole('alert')).toHaveText(
      'Wait for the answer to finish, or stop it, then switch.',
    )
    await expect(row(page, before).getByRole('radio')).toHaveAttribute('aria-checked', 'true')
    await expect(row(page, other).getByRole('radio')).toHaveAttribute('aria-checked', 'false')

    await page.keyboard.press('Escape')
    await page.getByRole('button', { name: 'Stop' }).click()
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
  })

  test('Escape closes Settings and hands focus back to its button', async ({ page }) => {
    await page.goto('/')
    await openSettings(page)
    await page.keyboard.press('Escape')
    await expect(dialog(page)).toHaveCount(0)
    await expect(settingsButton(page)).toBeFocused()
  })
})

test('in the chats sheet, Escape closes only Settings and focus returns to its button', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await page.getByRole('button', { name: 'Chats' }).click()
  const sheet = page.getByRole('dialog', { name: 'Chats' })
  await sheet.getByRole('button', { name: 'Settings' }).click()
  await expect(dialog(page).getByRole('radio')).toHaveCount(3)
  await page.keyboard.press('Escape')
  await expect(dialog(page)).toHaveCount(0)
  await expect(sheet).toBeVisible()
  await expect(sheet.getByRole('button', { name: 'Settings' })).toBeFocused()
})

test('the open dialog fits a narrow, a half-screen and a wide window in both themes; screenshots', async ({
  page,
}) => {
  const screens = join(test.info().project.outputDir, 'screens')
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    // A phone, half of a split screen, the docked panel at its narrowest common width, full.
    for (const width of [390, 720, 1024, 1440]) {
      await page.setViewportSize({ width, height: 900 })
      await page.goto('/')
      await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
      if (width < 896) {
        await page.getByRole('button', { name: 'Chats' }).click()
        await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: 'Settings' }).click()
      } else {
        await settingsButton(page).click()
      }
      await expect(dialog(page).getByRole('radio')).toHaveCount(3)
      const sideways = await page.evaluate(() => {
        const root = document.documentElement
        return root.scrollWidth > root.clientWidth
      })
      expect(sideways, `sideways scroll at ${width}, ${scheme}`).toBe(false)
      const box = (await dialog(page).boundingBox())!
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width).toBeLessThanOrEqual(width)
      // Taken once the fonts are in and the dialog's own fade is over.
      await page.evaluate(async () => {
        await document.fonts.ready
        const fades = document
          .getAnimations()
          .filter((animation) => animation.effect?.getComputedTiming().iterations !== Infinity)
        await Promise.all(fades.map((animation) => animation.finished.catch(() => {})))
      })
      await page.screenshot({ path: join(screens, `settings-${width}-${scheme}.png`) })
    }
  }
})
