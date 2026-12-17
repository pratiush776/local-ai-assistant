import { join } from 'node:path'
import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// How Splash island feels, against the stand-in backend (mock/server.mjs): Splash at rest
// in the page's own colours, and the island growing out of it as one shape that takes its
// own colours as it grows and gives them back as it comes home. Check each way of
// closing an app on Today, the list fading at its edges and the quieter filters.
// Then a few screenshots for the PM, in
// test-results/apps-island-feel. A search of Mail for "Garden Weekly" finds 30 emails.

const HEIGHT = 820
const OPEN_MS = 680
const CLOSE_MS = 520

const screens = () => join(test.info().project.testDir, '..', 'test-results', 'apps-island-feel')

/** A new, empty chat, opened. */
async function openNewChat(page: Page) {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  await expect(page.getByLabel('Message Splash')).toBeVisible()
}

/** Today with no island open. */
async function openToday(page: Page) {
  await page.goto('/today')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  await still(page)
}

/** An app from the Apps menu: of the docked panel, or, where it is not docked, of the chats sheet. */
async function openApp(page: Page, name: string) {
  const sheet = page.getByRole('button', { name: 'Chats', exact: true })
  if (await sheet.isVisible()) {
    await sheet.click()
    await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: 'Apps', exact: true }).click()
  } else {
    await page.getByRole('button', { name: 'Apps', exact: true }).click()
  }
  await page.getByRole('menuitem', { name }).click()
}

const island = (page: Page, name: string) => page.getByRole('region', { name })

/** Waits for the island's morph to end, open. */
async function grown(page: Page) {
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-grown', '')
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
      .filter((animation) => animation.effect?.getComputedTiming().endTime !== Infinity)
    await Promise.all(moving.map((animation) => animation.finished.catch(() => {})))
  })
}

/**
 * Holds the island's morph from its first frame: once the island is in `phase` with its
 * transitions running, every motion on the page that ends is paused (checked each frame),
 * and kept (`held`): one set past its end is no longer listed by the page, but still
 * paused until it is let go.
 */
async function holdMorph(page: Page, phase: 'open' | 'closing') {
  await page.waitForFunction(
    (want) => {
      const wrap = document.querySelector('.island-wrap')
      const section = document.querySelector('.island')
      if (wrap?.getAttribute('data-phase') !== want || !section) return false
      if (!section.getAnimations().some((animation) => animation instanceof CSSTransition)) return false
      const held = document
        .getAnimations()
        .filter((animation) => animation.effect?.getComputedTiming().endTime !== Infinity)
      for (const animation of held) animation.pause()
      ;(window as unknown as { held: Animation[] }).held = held
      return true
    },
    phase,
    { polling: 'raf' },
  )
}

/** Sets every motion held to `ms` from its start. */
async function seek(page: Page, ms: number) {
  await page.evaluate((at) => {
    for (const animation of (window as unknown as { held: Animation[] }).held) {
      if (animation.playState === 'paused') animation.currentTime = at
    }
  }, ms)
}

/** Lets every motion held play to its end at once. */
async function letGo(page: Page) {
  await page.evaluate(() => {
    for (const animation of (window as unknown as { held: Animation[] }).held) {
      if (animation.playState === 'paused') animation.finish()
    }
  })
}

/** Colours as the page draws them: what it reads as `rgb(…)`. */
interface Drawn {
  /** The page's own paper, rule and ink, and Splash island's surface. */
  paper: string
  rule: string
  ink: string
  island: string
  /** Splash at the top of the screen. */
  home: { fill: string; edge: string; eye: string; opacity: number } | null
  /** The island's surface (its face), its edge and its eyes, and how visible it is. */
  face: string | null
  edge: string | null
  eyes: string | null
}

function drawn(page: Page): Promise<Drawn> {
  return page.evaluate(() => {
    const probe = (value: string) => {
      const element = document.createElement('div')
      element.style.background = value
      document.body.append(element)
      const colour = getComputedStyle(element).backgroundColor
      element.remove()
      return colour
    }
    const background = (selector: string, root: ParentNode = document) => {
      const element = root.querySelector(selector)
      return element ? getComputedStyle(element).backgroundColor : null
    }
    // How visible an element is, its ancestors' opacity included.
    const opacity = (element: Element | null) => {
      let seen = 1
      for (let at = element; at; at = at.parentElement) seen *= Number(getComputedStyle(at).opacity)
      return seen
    }
    const home = document.querySelector('.splash')
    return {
      paper: probe('var(--color-paper)'),
      rule: probe('var(--color-rule)'),
      ink: probe('var(--color-ink)'),
      island: probe('var(--island)'),
      home: home
        ? {
            fill: background('.splash-fill', home)!,
            edge: background('.splash-edge', home)!,
            eye: background('.splash-eye', home)!,
            opacity: opacity(home),
          }
        : null,
      face: background('.island-face'),
      edge: background('.island'),
      eyes: background('.island-eyes .splash-eye'),
    }
  })
}

/** Sample the day and message field while the island is opening or closing. */
function anchors(page: Page) {
  return page.evaluate(() => {
    const greeting = document.querySelector('[data-day-scroll] h1')!
    const form = document.getElementById('message')!.closest('form')!
    const splash = document.querySelector('.splash')!.getBoundingClientRect()
    return {
      heading: greeting.getBoundingClientRect().top,
      composer: form.getBoundingClientRect().top,
      splash: splash.top + splash.height / 2,
    }
  })
}

test.describe('Splash and the island', () => {
  for (const scheme of ['light', 'dark'] as const) {
    test(`at rest Splash is drawn in the page's paper, rule and ink, on Today and in a conversation (${scheme})`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme })
      await openNewChat(page)
      const chat = await drawn(page)
      expect(chat.home).toMatchObject({ fill: chat.paper, edge: chat.rule, eye: chat.ink, opacity: 1 })
      expect(chat.paper).not.toBe(chat.island)
      await openToday(page)
      await expect(page.locator('.splash')).toHaveCount(1)
      expect((await drawn(page)).home).toEqual(chat.home)
    })
  }

  test('the island grows out of Splash as one shape in its colours, takes its own over the first third, and comes home in Splash’s', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: HEIGHT })
    await openNewChat(page)
    await page.getByRole('button', { name: 'Open apps' }).click()
    await holdMorph(page, 'open')
    const frames: Drawn[] = []
    for (const at of [0, OPEN_MS / 6, OPEN_MS / 3 + 20, OPEN_MS]) {
      await seek(page, at)
      frames.push(await drawn(page))
    }
    // Splash at home is not drawn while the island is: one shape, never two.
    for (const frame of frames) expect(frame.home?.opacity).toBe(0)
    const [start, sixth, third, end] = frames
    // It leaves home looking as Splash did.
    expect(start).toMatchObject({ face: start.paper, edge: start.rule, eyes: start.ink })
    // Part way, between the two: one shape changing colour.
    expect(sixth.face).not.toBe(sixth.paper)
    expect(sixth.face).not.toBe(sixth.island)
    // The island's own colour by the end of the first third.
    expect(third.face).toBe(third.island)
    expect(end.face).toBe(end.island)
    await letGo(page)
    await grown(page)

    await page.getByRole('button', { name: 'Close apps' }).click()
    await holdMorph(page, 'closing')
    await seek(page, (CLOSE_MS * 2) / 3 - 20)
    const late = await drawn(page)
    expect(late.face).toBe(late.island)
    expect(late.home?.opacity).toBe(0)
    await seek(page, CLOSE_MS)
    const home = await drawn(page)
    expect(home).toMatchObject({ face: home.paper, edge: home.rule, eyes: home.ink })
    await letGo(page)
    await expect(page.locator('.island-wrap')).toHaveCount(0)
    expect((await drawn(page)).home?.opacity).toBe(1)
  })

  test('Today shows one shape throughout the morph while the greeting and composer stay put', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: HEIGHT })
    await openToday(page)
    const before = await anchors(page)
    const checkMorph = async (phase: 'open' | 'closing', duration: number) => {
      await holdMorph(page, phase)
      for (const fraction of [0, 0.25, 0.5, 0.75]) {
        await seek(page, duration * fraction)
        expect((await drawn(page)).home?.opacity).toBe(0)
        expect(await anchors(page)).toEqual(before)
      }
      await letGo(page)
    }
    await page.getByRole('button', { name: 'Apps', exact: true }).click()
    await checkMorph('open', OPEN_MS)
    await grown(page)
    await page.mouse.click(1240, 600)
    await checkMorph('closing', CLOSE_MS)
    await expect(page.locator('.island-wrap')).toHaveCount(0)
    expect((await drawn(page)).home?.opacity).toBe(1)
    expect(await anchors(page)).toEqual(before)
  })

  test('outside, Escape and the close button fold an app back into Splash the same way on Today', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: HEIGHT })
    await openToday(page)
    const closeButton = island(page, 'Mail').getByRole('button', { name: 'Close Mail' })
    const ways = {
      outside: () => page.mouse.click(1240, 600),
      escape: () => closeButton.press('Escape'),
      control: () => closeButton.click(),
    }
    for (const [name, close] of Object.entries(ways)) {
      await openApp(page, 'Mail')
      await grown(page)
      await close()
      await holdMorph(page, 'closing')
      const transitions = await page.locator('.island').evaluate((section) =>
        Object.fromEntries(section.getAnimations()
          .filter((animation): animation is CSSTransition => animation instanceof CSSTransition)
          .map((animation) => [animation.transitionProperty, Math.round(Number(animation.effect!.getTiming().duration))])),
      )
      expect(transitions, name).toMatchObject({ 'clip-path': CLOSE_MS, transform: CLOSE_MS })
      await letGo(page)
      await expect(page.locator('.island-wrap')).toHaveCount(0)
      if (name !== 'outside') await expect(page.getByLabel('Message Splash')).toBeFocused()
    }
  })
})

test.describe('a list in the island', () => {
  test('fades at its scroll edges instead of a line: at the bottom while more is below, at the top once scrolled; it ends on no line', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: HEIGHT })
    await openNewChat(page)
    await openApp(page, 'Mail')
    await grown(page)
    const list = page.locator('.island-scroll').first()
    const edges = () =>
      list.evaluate((element) => {
        const style = getComputedStyle(element)
        return {
          mask: style.maskImage,
          above: style.getPropertyValue('--fade-above').trim(),
          below: style.getPropertyValue('--fade-below').trim(),
          lines: [style.borderTopWidth, style.borderBottomWidth],
        }
      })
    // Five emails: nothing scrolls, and nothing fades.
    expect(await edges()).toMatchObject({ mask: 'none', lines: ['0px', '0px'] })

    const box = island(page, 'Mail').getByLabel('Search mail')
    await box.fill('Garden Weekly')
    await box.press('Enter')
    await expect(list.locator('[data-row]')).toHaveCount(25)
    await grown(page)
    const top = await edges()
    expect(top.mask).toContain('linear-gradient')
    expect(top).toMatchObject({ above: '0rem', below: '1.5rem', lines: ['0px', '0px'] })

    await list.evaluate((element) => element.scrollTo(0, 200))
    await expect.poll(async () => (await edges()).above).toBe('1.5rem')
    expect((await edges()).below).toBe('1.5rem')

    // At its end, all 30 in: the top fades, the bottom does not, and no line closes it.
    await expect(async () => {
      await list.evaluate((element) => element.scrollTo(0, element.scrollHeight))
      await expect(list.locator('[data-row]')).toHaveCount(30, { timeout: 500 })
    }).toPass()
    await list.evaluate((element) => element.scrollTo(0, element.scrollHeight))
    await expect.poll(async () => (await edges()).below).toBe('0rem')
    expect((await edges()).above).toBe('1.5rem')
    const end = await list.evaluate((element) => {
      const content = element.firstElementChild!
      const last = content.lastElementChild!
      const lastRow = [...content.querySelectorAll('[data-row]')].at(-1)!
      return {
        last: [getComputedStyle(last).borderTopWidth, getComputedStyle(last).borderBottomWidth],
        row: getComputedStyle(lastRow).borderBottomWidth,
      }
    })
    expect(end.row).toBe('0px')
    expect(end.last[1]).toBe('0px')
  })

  test('the end-of-list line has no line above it', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: HEIGHT })
    await openNewChat(page)
    await openApp(page, 'Mail')
    await grown(page)
    const box = island(page, 'Mail').getByLabel('Search mail')
    await box.fill('Garden Weekly')
    await box.press('Enter')
    const list = page.locator('.island-scroll').first()
    await expect(list.locator('[data-row]')).toHaveCount(25)
    // While the next batch is on its way the list ends on its loading line.
    await page.route(
      (url) => url.pathname === '/v0/apps/mail/items' && url.searchParams.has('cursor'),
      async (route) => {
        await new Promise((resolve) => setTimeout(resolve, 1500))
        await route.continue().catch(() => {})
      },
    )
    await list.evaluate((element) => element.scrollTo(0, element.scrollHeight))
    const loading = island(page, 'Mail').getByText('Loading more…')
    await expect(loading).toBeVisible()
    const line = await loading.evaluate((element) => {
      const row = element.parentElement!
      return [getComputedStyle(row).borderTopWidth, getComputedStyle(row).borderBottomWidth]
    })
    expect(line).toEqual(['0px', '0px'])
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  })
})

test.describe('the filter tabs', () => {
  test('are small muted words with no outline and a 2.75rem target; the chosen one sits on a soft tint pill; the title stays the bright control', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: HEIGHT })
    await openNewChat(page)
    await openApp(page, 'Mail')
    await grown(page)
    const app = island(page, 'Mail')
    const measures = await app.getByRole('group', { name: 'Lists' }).evaluate((group) => {
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
      const section = group.closest('.island')!
      const probe = (value: string) => {
        const element = document.createElement('div')
        element.style.background = value
        section.append(element)
        const colour = getComputedStyle(element).backgroundColor
        element.remove()
        return colour
      }
      const tabs = [...group.querySelectorAll('button')]
      const unchosen = tabs.find((tab) => tab.getAttribute('aria-pressed') === 'false')!
      const box = unchosen.getBoundingClientRect()
      const style = getComputedStyle(unchosen)
      const target = (dy: number) => document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2 + dy)
      const indicator = group.querySelector('[data-tab-indicator]')!
      const title = section.querySelector('[data-island-title]')!
      return {
        height: box.height / rem,
        text: parseFloat(style.fontSize),
        weight: style.fontWeight,
        outline: [style.borderTopColor, style.backgroundColor],
        colour: style.color,
        reach: [target(-1.3 * rem) === unchosen, target(1.3 * rem) === unchosen],
        targetHeight: parseFloat(getComputedStyle(unchosen, '::before').height) / rem,
        pill: getComputedStyle(indicator).backgroundColor,
        tint: probe('var(--color-tint)'),
        mutedDrawn: probe('var(--color-ink-muted)'),
        title: getComputedStyle(title).backgroundColor,
        ink: probe('var(--color-ink)'),
      }
    })
    expect(measures.height).toBeCloseTo(1.75, 2)
    expect(measures.text).toBeCloseTo(12, 2)
    expect(measures.weight).toBe('500')
    expect(measures.outline).toEqual(['rgba(0, 0, 0, 0)', 'rgba(0, 0, 0, 0)'])
    expect(measures.colour).toBe(measures.mutedDrawn)
    expect(measures.targetHeight).toBeCloseTo(2.75, 2)
    expect(measures.reach).toEqual([true, true])
    expect(measures.pill).toBe(measures.tint)
    expect(measures.title).toBe(measures.ink)
  })
})

test('screenshots: Splash at rest and Mail\'s list, light and dark; the tabs; a long list\'s bottom edge', async ({ page }) => {
  test.setTimeout(120_000)
  await page.setViewportSize({ width: 1280, height: HEIGHT })
  const shot = (name: string, clip?: { x: number; y: number; width: number; height: number }) =>
    page.screenshot({ path: join(screens(), `${name}.png`), clip })

  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    await openNewChat(page)
    await still(page)
    await page.waitForTimeout(3200)
    await shot(`${scheme}-splash-at-rest`)
    await openApp(page, 'Mail')
    await grown(page)
    await still(page)
    await shot(`${scheme}-mail-list`)
  }

  await page.emulateMedia({ colorScheme: 'light' })
  await shot('light-tabs-mail', await tabsClip(page))
  const box = island(page, 'Mail').getByLabel('Search mail')
  await box.fill('Garden Weekly')
  await box.press('Enter')
  const list = page.locator('.island-scroll').first()
  await expect(list.locator('[data-row]')).toHaveCount(25)
  await grown(page)
  await still(page)
  const edge = (await page.locator('.island').boundingBox())!
  const height = Number(await page.locator('.island').evaluate((element) => parseFloat(getComputedStyle(element).getPropertyValue('--island-h'))))
  await shot('light-long-list-bottom-edge', { x: edge.x, y: edge.y + height - 200, width: edge.width, height: 220 })
})

/** The island's line of tabs, with a little room round it. */
async function tabsClip(page: Page) {
  const box = (await page.locator('.island-tabs').first().boundingBox())!
  return { x: box.x - 8, y: box.y - 64, width: box.width + 16, height: box.height + 72 }
}
