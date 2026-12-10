import { join } from 'node:path'
import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// How Splash island feels, against the stand-in backend (mock/server.mjs): Splash at rest
// in the page's own colours, and the island growing out of it as one shape that takes its
// own colours as it grows and gives them back as it comes home; the new-chat screen's
// every way of closing an app, each running the same motion; a list fading at its edges
// instead of a line; the quieter filters. Then a few screenshots for the PM, in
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

/** The new-chat screen, with nothing open over it. */
async function welcome(page: Page) {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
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
  /** Splash at home, and beside the greeting: its fill, edge and eye. */
  home: { fill: string; edge: string; eye: string; opacity: number } | null
  greeter: { fill: string; opacity: number } | null
  /** The island's surface (its face), its edge and its eyes, and how visible it is. */
  face: string | null
  edge: string | null
  eyes: string | null
  shown: number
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
    const home = document.querySelector('.splash:not([data-place])')
    const greeter = document.querySelector('.splash[data-place="greeting"]')
    const wrap = document.querySelector('.island-wrap')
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
      greeter: greeter ? { fill: background('.splash-fill', greeter)!, opacity: opacity(greeter) } : null,
      face: background('.island-face'),
      edge: background('.island'),
      eyes: background('.island-eyes .splash-eye'),
      shown: wrap ? opacity(wrap) : 0,
    }
  })
}

/** The contrast between two colours drawn as `rgb(…)`. */
function contrast(a: string, b: string): number {
  const luminance = (rgb: string) => {
    const [r, g, b] = (rgb.match(/[\d.]+/g) ?? []).slice(0, 3).map((part) => {
      const c = Number(part) / 255
      return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
    })
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
  }
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (light + 0.05) / (dark + 0.05)
}

/** What moves as the island closes on the new-chat screen, read as it starts. */
function closingMotion(page: Page) {
  return page.evaluate(() => {
    const section = document.querySelector('.island')!
    const layers = [section, ...section.querySelectorAll('.island-face, .island-content, .island-eyes')]
    const transitions = layers
      .flatMap((layer) => layer.getAnimations())
      .filter((animation) => animation instanceof CSSTransition)
      .map((animation) => `${(animation as CSSTransition).transitionProperty}`)
      .sort()
    const box = document.getElementById('message')!.closest('.max-w-column > *')!
    const greeter = document.querySelector('.splash[data-place="greeting"]')!.parentElement!
    const suggestions = [...document.querySelectorAll('button')].find((button) => button.textContent === 'Any unread mail?')!
      .parentElement!
    const steps = [document.querySelector('h1')!, greeter, suggestions]
    const length = (element: Element) =>
      element.getAnimations().map((animation) => Math.round(Number(animation.effect?.getComputedTiming().duration)))
    return {
      transitions,
      box: length(box),
      steps: steps.map(length),
      fade: length(section.parentElement!),
    }
  })
}

test.describe('Splash and the island', () => {
  for (const scheme of ['light', 'dark'] as const) {
    test(`at rest Splash is drawn in the page's paper, rule and ink, at home and beside the greeting (${scheme})`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme })
      await openNewChat(page)
      const chat = await drawn(page)
      expect(chat.home).toMatchObject({ fill: chat.paper, edge: chat.rule, eye: chat.ink, opacity: 1 })
      expect(chat.paper).not.toBe(chat.island)
      await welcome(page)
      const greeting = await drawn(page)
      expect(greeting.greeter).toMatchObject({ fill: greeting.paper, opacity: 1 })
    })
  }

  test('the island grows out of Splash as one shape in its colours, takes its own over the first third, and comes home in Splash’s', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: HEIGHT })
    await openNewChat(page)
    await openApp(page, 'Mail')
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

    await island(page, 'Mail').getByRole('button', { name: 'Close Mail' }).click()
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

  test('on the new-chat screen the island is never dark while Splash beside the greeting is in sight', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: HEIGHT })
    await welcome(page)
    await openApp(page, 'Mail')
    await holdMorph(page, 'open')
    const check = async (at: number) => {
      await seek(page, at)
      const frame = await drawn(page)
      if ((frame.greeter?.opacity ?? 0) > 0.1 && frame.shown > 0.1) {
        expect(contrast(frame.face!, frame.paper), `${at}ms: greeter ${frame.greeter?.opacity}`).toBeLessThan(1.25)
      }
    }
    for (let at = 0; at <= OPEN_MS; at += 20) await check(at)
    await letGo(page)
    await grown(page)
    await page.mouse.click(1240, 600)
    await holdMorph(page, 'closing')
    for (let at = 0; at <= CLOSE_MS; at += 20) await check(at)
    await letGo(page)
    await expect(page.locator('.island-wrap')).toHaveCount(0)
  })
})

test.describe('closing an app on the new-chat screen', () => {
  test('a press outside, Escape and the close control each run the same motion: the island folds home and the screen moves back', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: HEIGHT })
    const ways = {
      outside: () => page.mouse.click(1240, 600),
      escape: async () => {
        await island(page, 'Mail').getByRole('button', { name: 'Close Mail' }).focus()
        await page.keyboard.press('Escape')
      },
      control: () => island(page, 'Mail').getByRole('button', { name: 'Close Mail' }).click(),
    }
    const seen: Record<string, Awaited<ReturnType<typeof closingMotion>>> = {}
    for (const [name, close] of Object.entries(ways)) {
      await welcome(page)
      await openApp(page, 'Mail')
      await grown(page)
      await close()
      await holdMorph(page, 'closing')
      seen[name] = await closingMotion(page)
      await letGo(page)
      await expect(page.locator('.island-wrap')).toHaveCount(0)
    }
    const outside = seen.outside
    // The island folds (its clip, its place, its colour), its app fades, its eyes come back.
    expect(outside.transitions).toEqual(expect.arrayContaining(['background-color', 'clip-path', 'opacity', 'transform']))
    // The box glides back over the whole closing; the greeting, Splash beside it and the
    // suggestions come back; the island fades out as it comes home.
    expect(outside.box).toEqual([CLOSE_MS])
    expect(outside.steps.map((step) => step.length)).toEqual([1, 1, 1])
    expect(outside.fade).toEqual([CLOSE_MS])
    expect(seen.escape).toEqual(outside)
    expect(seen.control).toEqual(outside)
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
        text: parseFloat(style.fontSize) / rem,
        weight: style.fontWeight,
        outline: [style.borderTopColor, style.backgroundColor],
        colour: style.color,
        reach: [target(-1.3 * rem) === unchosen, target(1.3 * rem) === unchosen],
        beyond: [parseFloat(getComputedStyle(unchosen, '::before').top) / rem, parseFloat(getComputedStyle(unchosen, '::before').bottom) / rem],
        pill: getComputedStyle(indicator).backgroundColor,
        tint: probe('var(--color-tint)'),
        mutedDrawn: probe('var(--color-ink-muted)'),
        title: getComputedStyle(title).backgroundColor,
        ink: probe('var(--color-ink)'),
      }
    })
    expect(measures.height).toBeCloseTo(1.75, 2)
    expect(measures.text).toBeCloseTo(0.84375, 4)
    expect(measures.weight).toBe('500')
    expect(measures.outline).toEqual(['rgba(0, 0, 0, 0)', 'rgba(0, 0, 0, 0)'])
    expect(measures.colour).toBe(measures.mutedDrawn)
    // The target reaches 0.5rem past the tab above and below: 2.75rem in all.
    expect(measures.beyond[0]).toBeCloseTo(-0.5, 3)
    expect(measures.beyond[1]).toBeCloseTo(-0.5, 3)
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
