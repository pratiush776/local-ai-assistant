import { join } from 'node:path'
import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// Screenshots for the PM, against the stand-in backend (mock/server.mjs): Splash island and
// Splash in both themes, and the new-chat screen changing layout, frame by frame. They are
// written beside the web app's other screenshots, in test-results/apps-island-grey.

const WIDTHS = [640, 390, 1280]
const HEIGHT = 820
const SCHEMES = ['light', 'dark'] as const

const screens = () => join(test.info().project.testDir, '..', 'test-results', 'apps-island-grey')

/** A new, empty chat, opened. */
async function openNewChat(page: Page) {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  await expect(page.getByLabel('Message Splash')).toBeVisible()
}

/** Sends `text` from the keyboard and waits for the answer. */
async function say(page: Page, text: string, answer: string | RegExp) {
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type(text)
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText(answer)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
}

/** An app from the Apps menu: of the docked panel, or, where it is not docked, of the chats sheet. */
async function openApp(page: Page, name: string) {
  const sheet = page.getByRole('button', { name: 'Chats', exact: true })
  if (await sheet.isVisible()) {
    await sheet.click()
    await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: 'Apps' }).click()
  } else {
    await page.getByRole('button', { name: 'Apps' }).click()
  }
  await page.getByRole('menuitem', { name }).click()
}

const island = (page: Page, name: string) => page.getByRole('region', { name })

/** Waits for Splash island's morph to end, open. */
async function grown(page: Page) {
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations({ subtree: true })
      .every((animation) => !(animation instanceof CSSTransition) || animation.playState !== 'running'),
  )
}

/** Waits for the fonts and for every fade and morph to end. */
async function still(page: Page) {
  await page.evaluate(async () => {
    await document.fonts.ready
    const moving = document
      .getAnimations()
      .filter((animation) => animation.effect?.getComputedTiming().iterations !== Infinity)
    await Promise.all(moving.map((animation) => animation.finished.catch(() => {})))
  })
}

/** The new-chat screen with no app open over it. */
async function welcome(page: Page) {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  const close = page.getByRole('button', { name: 'Close Mail' })
  if (await close.isVisible()) {
    await close.click()
    await expect(page.locator('.island-wrap')).toHaveCount(0)
  }
}

test('screenshots: Splash island’s apps, the switch pill, Splash at rest and the new-chat screen, at 640, 390 and 1280, light and dark', async ({ page }) => {
  test.setTimeout(400_000)

  // Each state is made in a chat of its own as it is shot: a chat read back after a reload
  // shows no island, only what was offered.
  const mailList = async () => {
    await openNewChat(page)
    await say(page, 'Show me my latest email', 'Here are your 5 latest emails.')
  }
  const mailOpen = async () => {
    await mailList()
    await grown(page)
    await island(page, 'Mail').getByRole('button', { name: /Mark Davies/ }).click()
    await expect(island(page, 'Mail').getByRole('heading', { level: 3 })).toBeVisible()
  }
  const reminders = async () => {
    await openNewChat(page)
    await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
    await say(page, 'Please delete reminder 2', "This can't be undone.")
  }
  const calendar = async () => {
    await openNewChat(page)
    await say(page, "What's on tomorrow?", 'You have 3 events tomorrow.')
  }
  const clock = async () => {
    await openNewChat(page)
    await say(page, 'What time is it?', /^It's /)
  }

  const states = [
    ['mail-list', mailList],
    ['mail-open', mailOpen],
    ['reminders-asking', reminders],
    ['calendar', calendar],
    ['clock', clock],
  ] as const
  for (const scheme of SCHEMES) {
    await page.emulateMedia({ colorScheme: scheme })
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: HEIGHT })
      const shot = (name: string) => join(screens(), `${width}-${scheme}-${name}.png`)
      let index = 1
      const next = (name: string) => shot(`${String(index++).padStart(2, '0')}-${name}`)

      for (const [name, make] of states) {
        await make()
        await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
        await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
        await still(page)
        await page.screenshot({ path: next(name) })
      }

      // The pill with Splash's eyes, held as it has folded: the page's transitions run at a
      // twentieth of their speed through the fold and stop once it has folded.
      await openNewChat(page)
      await openApp(page, 'Mail')
      await grown(page)
      await island(page, 'Mail').getByRole('button', { name: 'Switch app, current: Mail' }).click()
      await expect(page.getByRole('menuitemradio', { name: 'Reminders' })).toBeVisible()
      await still(page)
      const motion = await page.context().newCDPSession(page)
      await motion.send('Animation.enable')
      await motion.send('Animation.setPlaybackRate', { playbackRate: 0.05 })
      await page.getByRole('menuitemradio', { name: 'Reminders' }).click()
      await expect(page.locator('.island-wrap')).toHaveAttribute('data-folded', '', { timeout: 20_000 })
      await motion.send('Animation.setPlaybackRate', { playbackRate: 0 })
      await page.waitForTimeout(300)
      await page.screenshot({ path: next('switch-pill') })
      await motion.send('Animation.setPlaybackRate', { playbackRate: 1 })
      await motion.detach()

      // Splash at rest above the message box, and close up: its eyes back in the middle
      // once nothing has been done for a few seconds.
      await openNewChat(page)
      await expect(page.locator('.splash')).toBeVisible()
      await still(page)
      await page.waitForTimeout(3200)
      await page.screenshot({ path: next('splash-at-rest') })
      const form = (await page.getByLabel('Message Splash').locator('xpath=ancestor::form').boundingBox())!
      await page.screenshot({
        path: next('splash-at-rest-close'),
        clip: { x: Math.max(form.x - 16, 0), y: form.y - 64, width: Math.min(form.width + 32, width), height: form.height + 80 },
      })

      // The new-chat screen, then with an app open over it.
      await welcome(page)
      await still(page)
      await page.screenshot({ path: next('welcome') })
      await openApp(page, 'Mail')
      await grown(page)
      await still(page)
      await page.screenshot({ path: next('welcome-with-mail') })
      await island(page, 'Mail').getByRole('button', { name: 'Close Mail' }).click()
      await expect(page.locator('.island-wrap')).toHaveCount(0)
    }
  }
})

test('screenshots: the new-chat screen opening and closing an app, eight frames each at equal steps, at 1280, light and dark', async ({ page }) => {
  test.setTimeout(240_000)
  const client = await page.context().newCDPSession(page)
  await client.send('Animation.enable')
  /** The message box's own glide, read on the page: how far it is, in ms. */
  const boxAt = () =>
    page.evaluate(() => {
      const [move] = document.getElementById('message')!.closest('.max-w-column > *')!.getAnimations()
      return move ? Number(move.currentTime) : null
    })

  await page.setViewportSize({ width: 1280, height: HEIGHT })
  for (const scheme of SCHEMES) {
    await page.emulateMedia({ colorScheme: scheme })
    await welcome(page)
    await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
    await still(page)
    for (const [step, duration] of [
      ['opening', 680],
      ['closing', 520],
    ] as const) {
      // At a tenth of the speed, so each frame is taken at its time.
      if (step === 'opening') {
        await page.getByRole('button', { name: 'Apps' }).click()
        await expect(page.getByRole('menuitem', { name: 'Mail' })).toBeVisible()
        await still(page)
        await client.send('Animation.setPlaybackRate', { playbackRate: 0.1 })
        await page.getByRole('menuitem', { name: 'Mail' }).click()
      } else {
        await client.send('Animation.setPlaybackRate', { playbackRate: 0.1 })
        await page.getByRole('button', { name: 'Close Mail' }).click()
      }
      await page.waitForFunction(() =>
        document.getElementById('message')!.closest('.max-w-column > *')!.getAnimations().length > 0,
      )
      for (let frame = 0; frame < 8; frame++) {
        const at = (duration * frame) / 7
        if (frame < 7) await page.waitForFunction((time) => {
          const [move] = document.getElementById('message')!.closest('.max-w-column > *')!.getAnimations()
          return !move || Number(move.currentTime) >= time
        }, at)
        else await expect.poll(boxAt).toBeNull()
        await page.screenshot({
          path: join(screens(), `frames-${scheme}-${step}-${frame + 1}-${Math.round(at)}ms.png`),
        })
      }
      await client.send('Animation.setPlaybackRate', { playbackRate: 1 })
      if (step === 'opening') await grown(page)
      else await expect(page.locator('.island-wrap')).toHaveCount(0)
      await still(page)
    }
  }
})
