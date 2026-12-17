import { join } from 'node:path'
import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// Switching the app open in the island goes through the pill: the island folds in its
// place into a pill with Splash's eyes, holds there for its beat, then opens out of it. The
// switch is the page's own: nothing is sent for it. Against the stand-in backend
// (mock/server.mjs); the pill is held here by stopping the page's transitions once folded.

/** A new, empty chat, opened. Returns its id. */
async function openNewChat(page: Page): Promise<string> {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  await expect(page.getByLabel('Message Splash')).toBeVisible()
  return id
}

const island = (page: Page, name: string) => page.getByRole('region', { name })
const wrap = (page: Page) => page.locator('.island-wrap')

/** An app from the Apps menu of the docked panel, by mouse. */
async function openApp(page: Page, name: string) {
  await page.getByRole('button', { name: 'Apps', exact: true }).click()
  await page.getByRole('menuitem', { name }).click()
}

/** Another app from the popup under the current app's name, by mouse. */
async function switchTo(page: Page, from: string, to: string) {
  await island(page, from).getByRole('button', { name: `Switch app, current: ${from}` }).click()
  await page.getByRole('menuitemradio', { name: to }).click()
}

/** Waits until no transition of the island's morph runs. (Splash's eyes on it blink all the time.) */
async function settled(page: Page) {
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations({ subtree: true })
      .every((animation) => !(animation instanceof CSSTransition) || animation.playState !== 'running'),
  )
}

/** Waits for the island's morph to end, open. */
async function grown(page: Page) {
  await expect(wrap(page)).toHaveAttribute('data-phase', 'open')
  await settled(page)
}

/** The writes the page sends from now on: every request but a read. */
function writesSent(page: Page): string[] {
  const sent: string[] = []
  page.on('request', (request) => {
    if (request.method() !== 'GET') sent.push(`${request.method()} ${new URL(request.url()).pathname}`)
  })
  return sent
}

/** One frame of the island, as recorded on the page. */
interface Frame {
  phase: string
  unfolding: boolean
  drawer: boolean
  /** The app the island draws (its region's name). */
  app: string
  /** The box its clip shows, in px, on the page. */
  x: number
  y: number
  width: number
  height: number
  /** How visible the app inside is, and Splash's eyes on it. */
  content: number
  eyes: number
  /** A transition of the island's clip runs. */
  clipping: boolean
  /** It has folded into the pill. */
  folded: boolean
  /** When, in ms: the frame's time, on the animations' clock. */
  t: number
}

/** The box the island's clip shows on the page, in px, and its corner. */
interface Box {
  x: number
  y: number
  width: number
  height: number
  radius: number
}

/**
 * Defines, on every page from now on, `islandBox()` (the box the island's clip shows) and
 * `recordFrames()`, which records a `Frame` on every frame into `frames`.
 */
async function frameTools(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as {
      islandBox: () => Box
      recordFrames: () => void
      frames: unknown[]
    }
    /** A length of the clip (`50%`, `calc(…)`), in px against `size`, the box's width or height. */
    const resolve = (value: string, size: number, axis: 'width' | 'height') => {
      const holder = document.createElement('div')
      holder.style.cssText = `position:fixed;visibility:hidden;width:${size}px;height:${size}px`
      const probe = document.createElement('div')
      probe.style.cssText = `position:absolute;${axis === 'width' ? 'height' : 'width'}:0`
      probe.style[axis] = value
      holder.append(probe)
      document.body.append(holder)
      const px = axis === 'width' ? probe.getBoundingClientRect().width : probe.getBoundingClientRect().height
      holder.remove()
      return px
    }
    w.islandBox = () => {
      const section = document.querySelector<HTMLElement>('.island')!
      const clip = getComputedStyle(section).clipPath
      const [inner, round = '0px'] = clip.slice(clip.indexOf('(') + 1, clip.lastIndexOf(')')).split(' round ')
      // The insets, split on the spaces outside any brackets.
      const parts: string[] = []
      let depth = 0
      let part = ''
      for (const char of inner) {
        if (char === '(') depth += 1
        if (char === ')') depth -= 1
        if (char === ' ' && depth === 0) {
          if (part) parts.push(part)
          part = ''
        } else part += char
      }
      if (part) parts.push(part)
      const [top, right = top, bottom = top, left = right] = parts
      const width = section.offsetWidth
      const height = section.offsetHeight
      const box = section.getBoundingClientRect()
      return {
        x: box.left + resolve(left, width, 'width'),
        y: box.top + resolve(top, height, 'height'),
        width: width - resolve(left, width, 'width') - resolve(right, width, 'width'),
        height: height - resolve(top, height, 'height') - resolve(bottom, height, 'height'),
        radius: resolve(round.split(' ')[0], width, 'width'),
      }
    }
    w.recordFrames = () => {
      w.frames = []
      const loop = (t: number) => {
        const wrapper = document.querySelector('.island-wrap')
        const section = document.querySelector<HTMLElement>('.island')
        if (wrapper && section) {
          w.frames.push({
            phase: wrapper.getAttribute('data-phase'),
            unfolding: wrapper.hasAttribute('data-unfolding'),
            folded: wrapper.hasAttribute('data-folded'),
            drawer: wrapper.hasAttribute('data-drawer'),
            app: section.getAttribute('aria-label')?.replace('Splash island: ', ''),
            ...w.islandBox(),
            content: Number(getComputedStyle(section.querySelector('.island-content')!).opacity),
            eyes:
              getComputedStyle(section.querySelector('.island-eyes')!).display === 'none'
                ? 0
                : Number(getComputedStyle(section.querySelector('.island-eyes')!).opacity),
            clipping: section
              .getAnimations()
              .some((a) => a instanceof CSSTransition && a.transitionProperty === 'clip-path'),
            t,
          })
        } else {
          w.frames.push(null)
        }
        requestAnimationFrame(loop)
      }
      requestAnimationFrame(loop)
    }
  })
}

const islandBox = (page: Page) => page.evaluate(() => (window as unknown as { islandBox: () => Box }).islandBox())
const recordFrames = (page: Page) =>
  page.evaluate(() => (window as unknown as { recordFrames: () => void }).recordFrames())
const framesOf = (page: Page) =>
  page.evaluate(() => (window as unknown as { frames: (Frame | null)[] }).frames)

/** The box of the open app's title, the pill at the island's head, on the page. */
async function titleBox(page: Page, app: string) {
  return (await island(page, app).locator('[data-island-title]').boundingBox())!
}

/** `box` is `title`'s box, to within a pixel. */
function sameBox(box: { x: number; y: number; width: number; height: number }, title: typeof box, label: string) {
  for (const side of ['x', 'y', 'width', 'height'] as const) {
    expect(Math.abs(box[side] - title[side]), `${label}: ${side}`).toBeLessThanOrEqual(1)
  }
}

/** The island's running transitions, by layer and property, with their timing. */
const timings = (page: Page) =>
  page.locator('.island').evaluate((el) =>
    Object.fromEntries(
      el
        .getAnimations({ subtree: true })
        .filter((a): a is CSSTransition => a instanceof CSSTransition)
        .map((a) => {
          const timing = a.effect!.getTiming()
          const layer = (a.effect as KeyframeEffect).target as Element
          return [
            `${layer.className.split(' ')[0]} ${a.transitionProperty}`,
            {
              duration: Math.round(Number(timing.duration)),
              delay: Math.round(timing.delay ?? 0),
              easing: timing.easing?.replace(/\s/g, ''),
            },
          ]
        }),
    ),
  )

/**
 * Switches from `from` to `to` and holds the island in the pill as it has just folded, at
 * `from`'s title: every transition runs at a twentieth of its speed through the fold
 * (`folding` is called as it starts) and is stopped once folded, so the pill never opens out
 * until `release`, which runs them on at full speed.
 */
async function switchAndHold(page: Page, from: string, to: string, folding?: () => Promise<void>) {
  await island(page, from).getByRole('button', { name: `Switch app, current: ${from}` }).click()
  const item = page.getByRole('menuitemradio', { name: to })
  await expect(item).toBeVisible()
  await settled(page)
  await slowMotion(page, 0.05)
  await item.click()
  await expect(wrap(page)).toHaveAttribute('data-phase', 'pill')
  await folding?.()
  await page.waitForSelector('.island-wrap[data-folded]', { state: 'attached', timeout: 20_000 })
  await slowMotion(page, 0)
  return { release: () => slowMotion(page, 1) }
}

const EXPO = 'cubic-bezier(0.87,0,0.13,1)'
const IN_OUT = 'cubic-bezier(0.77,0,0.175,1)'
const OUT = 'cubic-bezier(0.23,1,0.32,1)'

/**
 * Every CSS transition and animation on the page runs at `rate` times its speed from now on
 * (the page's own timers do not change): to act in the middle of a morph.
 */
async function slowMotion(page: Page, rate: number) {
  const session = await page.context().newCDPSession(page)
  await session.send('Animation.enable')
  await session.send('Animation.setPlaybackRate', { playbackRate: rate })
}

/**
 * The frames from the first that draws `to` on: before it, the last frame where `from` is
 * still seen, and the first where `to` is drawn. The app leaving is out of sight before the
 * next is drawn, and the next is drawn unseen and fades in.
 */
function handOver(frames: (Frame | null)[], from: string, to: string) {
  const drawn = frames.map((frame) => frame ?? undefined)
  const first = drawn.findIndex((frame) => frame?.app === to)
  const lastSeen = drawn.findLastIndex((frame, index) => index < first && frame?.app === from && frame.content > 0.01)
  return { first, lastSeen, firstFrame: drawn[first] }
}

test('switching app folds the island in its place into its own title, holds there for its beat, then opens out of the next one’s; nothing is sent', async ({ page }) => {
  await frameTools(page)
  await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  const top = (await page.locator('.island').boundingBox())!.y
  const before = await islandBox(page)
  const mail = await titleBox(page, 'Mail')
  const sent = writesSent(page)
  await recordFrames(page)

  const held = await switchAndHold(page, 'Mail', 'Reminders', async () => {
    // It folds in 400ms on easeInOutExpo; the app leaves over its slow first half, and the
    // eyes come in as it closes round them.
    const folding = await timings(page)
    expect(folding['island clip-path']).toEqual({ duration: 400, delay: 0, easing: EXPO })
    expect(folding['island-face clip-path']).toEqual({ duration: 400, delay: 0, easing: EXPO })
    expect(folding['island-content opacity']).toEqual({ duration: 200, delay: 0, easing: IN_OUT })
    expect(folding['island-eyes opacity']).toEqual({ duration: 140, delay: 240, easing: OUT })
  })

  // The pill, held as it has folded: Mail's title, its size, its round corners and its
  // place, Splash's eyes in its middle, looking about.
  await page.waitForTimeout(300)
  await expect(wrap(page)).toHaveAttribute('data-phase', 'pill')
  const pill = await islandBox(page)
  sameBox(pill, mail, 'the pill is Mail’s title')
  expect(Math.abs(pill.radius - mail.height / 2)).toBeLessThanOrEqual(1)
  expect((await page.locator('.island').boundingBox())!.y).toBe(top)
  expect(await page.locator('.island').evaluate((el) => getComputedStyle(el).transform)).toBe('none')
  const eyes = (await page.locator('.island-eyes').boundingBox())!
  expect(Math.abs(eyes.x + eyes.width / 2 - (mail.x + mail.width / 2))).toBeLessThan(1)
  expect(Math.abs(eyes.y + eyes.height / 2 - (mail.y + mail.height / 2))).toBeLessThan(1)
  expect(await page.locator('.island-eyes').evaluate((el) => getComputedStyle(el).opacity)).toBe('1')
  expect(await page.locator('.island-content').evaluate((el) => getComputedStyle(el).opacity)).toBe('0')
  expect(
    await page
      .locator('.island-eyes .splash-eye')
      .first()
      .evaluate((el) => el.getAnimations().map((a) => (a as CSSAnimation).animationName)),
  ).toEqual(['island-wait'])
  // Folded, it draws Reminders, out of sight.
  await expect(island(page, 'Reminders')).toBeAttached()

  // Let go: the pill eases to Reminders' title, then opens out of it in 560ms on the same
  // curve, the next app fading in over the last third.
  await held.release()
  await expect(wrap(page)).toHaveAttribute('data-unfolding', '')
  await expect(wrap(page)).toHaveAttribute('data-phase', 'open')
  const opening = await timings(page)
  expect(opening['island clip-path']).toEqual({ duration: 560, delay: 0, easing: EXPO })
  expect(opening['island-content opacity']).toMatchObject({ duration: 187, delay: 373 })
  expect(opening['island-eyes opacity']).toMatchObject({ duration: 140, delay: 224 })
  await grown(page)
  await expect(island(page, 'Reminders').getByText('Call the dentist', { exact: true })).toBeVisible()
  expect(sent).toEqual([])
  const reminders = await titleBox(page, 'Reminders')
  expect(reminders.width).toBeGreaterThan(mail.width + 10)

  const frames = await framesOf(page)
  const drawn = frames.filter((frame): frame is Frame => frame !== null)
  // It opened out of Reminders' title, and never travelled or grew past where it was.
  const opened = drawn.findIndex((frame) => frame.app === 'Reminders' && frame.phase === 'open' && frame.unfolding)
  expect(opened).toBeGreaterThan(0)
  sameBox(drawn[opened - 1], reminders, 'the pill it opened out of is Reminders’ title')
  expect(drawn[opened - 1].phase).toBe('pill')
  expect(Math.min(...drawn.map((frame) => frame.width))).toBeGreaterThanOrEqual(mail.width - 1)
  expect(Math.max(...drawn.map((frame) => frame.width))).toBeLessThanOrEqual(before.width + 0.5)
  // Mail is out of sight before Reminders is drawn, which is drawn unseen and fades in.
  const { first, lastSeen, firstFrame } = handOver(frames, 'Mail', 'Reminders')
  expect(first).toBeGreaterThan(0)
  expect(lastSeen).toBeGreaterThanOrEqual(0)
  expect(lastSeen).toBeLessThan(first)
  expect(firstFrame?.content).toBe(0)
  expect(firstFrame?.phase).toBe('pill')
  // The eyes were in the pill and gone by the time it opened.
  expect(drawn.some((frame) => frame.phase === 'pill' && frame.eyes === 1)).toBe(true)
  expect(drawn.at(-1)?.eyes).toBe(0)
})

test('the assistant replacing one app with another goes through the pill too', async ({ page }) => {
  await frameTools(page)
  await openNewChat(page)
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type('What are my reminders today?')
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText('You have 3 reminders today.')).toBeVisible()
  await grown(page)
  const reminders = await titleBox(page, 'Reminders')
  await recordFrames(page)
  await page.keyboard.type("What's on tomorrow?")
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText('You have 3 events tomorrow.')).toBeVisible()
  await expect(island(page, 'Calendar').getByText('Team stand-up')).toBeVisible()
  await grown(page)

  const calendar = await titleBox(page, 'Calendar')
  const frames = await framesOf(page)
  const drawn = frames.filter((frame): frame is Frame => frame !== null)
  // It folded into Reminders' title and opened out of Calendar's.
  const folded = drawn.findIndex((frame) => frame.folded)
  sameBox(drawn[folded], reminders, 'the pill is Reminders’ title')
  const opened = drawn.findIndex((frame) => frame.unfolding)
  sameBox(drawn[opened - 1], calendar, 'the pill it opened out of is Calendar’s title')
  const { first, lastSeen, firstFrame } = handOver(frames, 'Reminders', 'Calendar')
  expect(lastSeen).toBeGreaterThanOrEqual(0)
  expect(lastSeen).toBeLessThan(first)
  expect(firstFrame?.content).toBe(0)
  // The list came at once, but the pill, folded, still held its beat (120ms) before it opened.
  expect(drawn[opened].t - drawn[folded].t).toBeGreaterThanOrEqual(100)
})

test('opening Apps during a switch reveals the drawer before the next app and lets another choice win', async ({ page }) => {
  await frameTools(page)
  await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  await recordFrames(page)

  const held = await switchAndHold(page, 'Mail', 'Reminders')
  // The drawer is in the island itself. It becomes interactive as the pill opens.
  const trigger = page.getByRole('button', { name: 'Apps', exact: true })
  await trigger.click()
  await expect(trigger).toHaveAttribute('aria-expanded', 'true')
  await held.release()
  await wrap(page).getByRole('menuitem', { name: 'Calendar' }).click()
  await expect(island(page, 'Calendar').getByText('Dentist', { exact: true })).toBeVisible()
  await grown(page)
  const apps = (await framesOf(page))
    .filter((frame) => frame?.phase === 'open' && !frame.drawer)
    .map((frame) => frame!.app)
  expect(new Set(apps)).toEqual(new Set(['Mail', 'Calendar']))
})

test('a choice while it opens out of the pill turns it back from where it is, without a jump', async ({ page }) => {
  await frameTools(page)
  await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  // Every transition at a tenth of its speed, so the next choice lands mid-way.
  await slowMotion(page, 0.1)
  await switchTo(page, 'Mail', 'Reminders')
  await expect(island(page, 'Reminders')).toBeVisible({ timeout: 15_000 })
  await expect(wrap(page)).toHaveAttribute('data-phase', 'open')
  await recordFrames(page)
  // About half-way through the opening (250ms of its 560).
  await page.waitForTimeout(2500)
  await openApp(page, 'Calendar')
  await expect(wrap(page)).toHaveAttribute('data-phase', 'pill')
  await page.waitForTimeout(1000)
  const frames = (await framesOf(page)).filter((frame): frame is Frame => frame !== null)
  const turn = frames.findIndex((frame) => frame.phase === 'pill')
  expect(turn).toBeGreaterThan(0)
  // Mid-way: well out of the pill, and not grown, when the choice came.
  const at = frames[turn - 1]
  expect(at.phase).toBe('open')
  expect(at.height).toBeGreaterThan(frames[0].height + 40)
  expect(frames.at(-1)!.height).toBeLessThan(at.height)
  // From there it folds back, frame by frame, with no jump in its size: the first frame of
  // the pill is where the last of the opening was, and it never moves faster than 20px a
  // millisecond of the animations' clock (frames carry that clock's time; it eases at up to
  // about 8; a jump is hundreds in one frame).
  for (const side of ['width', 'height'] as const) {
    const speeds = frames
      .slice(1)
      .map((frame, index) => Math.abs(frame[side] - frames[index][side]) / Math.max(frame.t - frames[index].t, 0.5))
    expect(Math.max(...speeds), side).toBeLessThan(20)
    expect(Math.abs(frames[turn][side] - at[side]), side).toBeLessThan(15)
  }
  await slowMotion(page, 1)
  await expect(island(page, 'Calendar').getByText('Dentist', { exact: true })).toBeVisible()
  await grown(page)
})

test('closing while it is the pill folds it home from there; it never opens out on the way', async ({ page }) => {
  await frameTools(page)
  await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  await recordFrames(page)

  const held = await switchAndHold(page, 'Mail', 'Reminders')
  // The empty conversation, under the island.
  await page.mouse.click(700, 560)
  await held.release()
  await expect(wrap(page)).toHaveCount(0)
  await expect(page.locator('.splash')).not.toHaveAttribute('data-away', '')
  const phases = (await framesOf(page)).map((frame) => frame?.phase ?? 'gone')
  const pillAt = phases.indexOf('pill')
  expect(pillAt).toBeGreaterThan(0)
  expect(phases.slice(pillAt).filter((phase) => phase === 'open')).toEqual([])
  expect(phases).toContain('closing')
})

test('closing while it opens out of the pill closes it from where it is', async ({ page }) => {
  await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  await slowMotion(page, 0.1)
  await switchTo(page, 'Mail', 'Reminders')
  await expect(island(page, 'Reminders')).toBeVisible({ timeout: 15_000 })
  await expect(wrap(page)).toHaveAttribute('data-phase', 'open')
  await page.waitForTimeout(500)
  await page.mouse.click(700, 560)
  await expect(wrap(page)).toHaveAttribute('data-phase', 'closing')
  await slowMotion(page, 1)
  await expect(wrap(page)).toHaveCount(0)
})

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  test('each app’s title is the pill the island folds into, to within a pixel', async ({ page }) => {
    await frameTools(page)
    await openNewChat(page)
    await openAppAnyWidth(page, 'Mail')
    const apps = ['Mail', 'Reminders', 'Calendar', 'Clock', 'Knowledge']
    for (const [index, app] of apps.entries()) {
      const next = apps[(index + 1) % apps.length]
      const title = await titleBox(page, app)
      await recordFrames(page)
      await switchTo(page, app, next)
      await expect(island(page, next)).toBeVisible()
      await grown(page)
      // The frame it folded on: the pill, before it eases to the next app's title.
      const pill = (await framesOf(page)).find((frame) => frame?.folded) as (Frame & Box) | undefined
      expect(pill, `${app} folded`).toBeDefined()
      sameBox(pill!, title, `${app}’s title`)
      expect(Math.abs(pill!.radius - title.height / 2), `${app}’s corners`).toBeLessThanOrEqual(1)
    }
  })
})

test('reduced motion switches directly between app sizes through a fade with Splash’s eyes', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await frameTools(page)
  await openNewChat(page)
  await openApp(page, 'Mail')
  await expect(wrap(page)).toHaveAttribute('data-phase', 'open')
  await settled(page)
  const mail = await islandBox(page)
  await recordFrames(page)
  await island(page, 'Mail').getByRole('button', { name: 'Switch app, current: Mail' }).click()
  await settled(page)
  sameBox(await islandBox(page), mail, 'the title popup leaves the app in place')
  await page.getByRole('menuitemradio', { name: 'Reminders' }).click()
  await expect(wrap(page)).toHaveAttribute('data-phase', 'pill')
  const fading = await timings(page)
  expect(fading['island-content opacity']).toEqual({ duration: 150, delay: 0, easing: 'linear' })
  expect(fading['island clip-path']).toBeUndefined()

  await expect(island(page, 'Reminders').getByText('Call the dentist', { exact: true })).toBeVisible()
  await settled(page)
  await expect(page.locator('.island-eyes')).toBeHidden()
  const frames = (await framesOf(page)).filter((frame): frame is Frame => frame !== null)
  // In between, a frame of the eyes alone: the app gone, Splash's eyes shown.
  expect(frames.some((frame) => frame.phase === 'pill' && frame.content === 0 && frame.eyes > 0)).toBe(true)
  // Only the two apps contribute sizes. The compact popup never resizes the island.
  const reminders = await islandBox(page)
  expect(frames.some((frame) => frame.clipping)).toBe(false)
  for (const side of ['width', 'height'] as const) {
    const sizes = (boxes: Array<Frame | Box>) => new Set(boxes.map((box) => Math.round(box[side])))
    expect(sizes(frames), side).toEqual(sizes([mail, reminders]))
  }
})

test('chosen by keyboard from the popup under the app’s name, the focus is on the new app’s name once it has opened', async ({ page }) => {
  await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  await island(page, 'Mail').getByRole('button', { name: 'Switch app, current: Mail' }).focus()
  await page.keyboard.press('Enter')
  const menu = page.getByRole('menu')
  await expect(menu.getByRole('menuitemradio')).toHaveCount(5)
  await expect(menu.getByRole('menuitemradio', { name: 'Mail' })).toBeFocused()
  await page.keyboard.press('ArrowDown')
  await expect(page.getByRole('menuitemradio', { name: 'Reminders' })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(wrap(page)).toHaveAttribute('data-phase', 'pill')
  await grown(page)
  await expect(island(page, 'Reminders').getByRole('button', { name: 'Switch app, current: Reminders' })).toBeFocused()
  // And from there Escape closes it, as from anywhere in the island.
  await page.keyboard.press('Escape')
  await expect(wrap(page)).toHaveCount(0)
})

test('a message sent while the island is the pill says the app being opened, its rows not known yet', async ({ page }) => {
  await openNewChat(page)
  const screens: unknown[] = []
  page.on('request', (request) => {
    if (request.method() === 'POST' && request.url().endsWith('/messages')) {
      screens.push((request.postDataJSON() as { screen: unknown }).screen)
    }
  })
  await openApp(page, 'Mail')
  await grown(page)
  await island(page, 'Mail').getByRole('button', { name: 'Switch app, current: Mail' }).click()
  const item = page.getByRole('menuitemradio', { name: 'Reminders' })
  await expect(item).toBeVisible()
  await settled(page)
  const send = async (text: string) => {
    await page.getByLabel('Message Splash').focus()
    await page.keyboard.type(text)
    await page.keyboard.press('Enter')
    await expect(page.locator('main').getByText(text)).toBeVisible()
  }
  const opening = { app: 'reminders', what: { tab: 'today' }, rows: [], open: null }
  // Held as it starts to fold: the island still draws Mail.
  await slowMotion(page, 0)
  await item.click()
  await expect(wrap(page)).toHaveAttribute('data-phase', 'pill')
  await expect(wrap(page)).not.toHaveAttribute('data-folded')
  await send('Hello there')
  await expect.poll(() => screens.length).toBe(1)
  expect(screens[0]).toEqual(opening)
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })

  // Held once folded: the island draws Reminders out of sight, behind the pill.
  await slowMotion(page, 0.05)
  await expect(wrap(page)).toHaveAttribute('data-folded', '', { timeout: 20_000 })
  await slowMotion(page, 0)
  await expect(wrap(page)).toHaveAttribute('data-phase', 'pill')
  await send('Hello again')
  await expect.poll(() => screens.length).toBe(2)
  expect(screens[1]).toEqual(opening)
  await slowMotion(page, 1)
  await grown(page)
  await expect(island(page, 'Reminders')).toBeVisible()
})

test('on Today its app switches through the pill too', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  await openApp(page, 'Mail')
  await grown(page)
  const phases: string[] = []
  await page.exposeFunction('phaseSeen', (phase: string) => phases.push(phase))
  await page.evaluate(() => {
    const wrapper = document.querySelector('.island-wrap')!
    new MutationObserver(() =>
      (window as unknown as { phaseSeen: (p: string) => void }).phaseSeen(wrapper.getAttribute('data-phase') ?? ''),
    ).observe(wrapper, { attributes: true, attributeFilter: ['data-phase'] })
  })
  await switchTo(page, 'Mail', 'Clock')
  await expect(island(page, 'Clock').locator('p.font-display')).toBeVisible()
  await grown(page)
  expect(phases).toEqual(['pill', 'open'])
  await expect(page).toHaveURL('/today')
})

const WIDTHS = [640, 390, 1280]
const HEIGHT = 820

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

/** Stops Splash's eyes in the pill at the start of their look about, for a still frame. */
const eyesStill = (page: Page) =>
  page.locator('.island-eyes').evaluate((eyes) => {
    // Their look about only: a transition paused would never end, and the pill opens out
    // only once its transitions have.
    for (const animation of eyes.getAnimations({ subtree: true }).filter((a) => a instanceof CSSAnimation)) {
      animation.pause()
      animation.currentTime = 0
    }
  })

/**
 * Waits until the island's clip has moved `ms` into the morph running now, on the
 * animations' clock, or the morph is over.
 */
const reached = (page: Page, ms: number) =>
  page.waitForFunction(
    (at) => {
      const clip = document
        .querySelector('.island')
        ?.getAnimations()
        .find((a) => a instanceof CSSTransition && a.transitionProperty === 'clip-path')
      return clip === undefined || Number(clip.currentTime) >= at
    },
    ms,
    { polling: 'raf' },
  )

/** An app from the Apps menu: of the docked panel, or of the chats sheet where it is not docked. */
async function openAppAnyWidth(page: Page, name: string) {
  const sheet = page.getByRole('button', { name: 'Chats', exact: true })
  if (await sheet.isVisible()) {
    await sheet.click()
    await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: 'Apps', exact: true }).click()
    await page.getByRole('menuitem', { name }).click()
  } else {
    await openApp(page, name)
  }
  await grown(page)
  await still(page)
}

/** In a new chat, Mail open, then Reminders chosen: the island folds into the pill and is held there. */
async function toPill(page: Page) {
  await openNewChat(page)
  await openAppAnyWidth(page, 'Mail')
  return switchAndHold(page, 'Mail', 'Reminders')
}

/** Where the screenshots go: beside the web app's other screenshots, not in this run's output folder. */
const screens = (name: string) => join(test.info().project.testDir, '..', 'test-results', 'apps-switch', name)

test('screenshots: a Mail → Reminders switch in eight frames at 640, 390 and 1280; the pill enlarged', async ({ page, browser, baseURL }) => {
  test.setTimeout(180_000)
  await page.emulateMedia({ colorScheme: 'light' })

  // At equal steps of time: the fold (400ms) at each quarter, the pill, the opening (560ms)
  // at each quarter. The frames are taken as the morph passes each moment, at a twentieth
  // of its speed, so within about 5ms of it: a transition held still can draw the app
  // inside at another moment than the island's edge.
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: HEIGHT })
    await openNewChat(page)
    await openAppAnyWidth(page, 'Mail')
    await switchAndHold(page, 'Mail', 'Reminders', async () => {
      await slowMotion(page, 0.05)
      for (const [index, ms] of [100, 200, 300].entries()) {
        await reached(page, ms)
        await page.screenshot({ path: screens(`${width}-${index + 1}-folding-${ms}ms.png`) })
      }
    })
    await eyesStill(page)
    await page.screenshot({ path: screens(`${width}-4-pill.png`) })
    await slowMotion(page, 0.05)
    await expect(wrap(page)).toHaveAttribute('data-unfolding', '', { timeout: 20_000 })
    await expect(wrap(page)).toHaveAttribute('data-phase', 'open')
    for (const [index, ms] of [140, 280, 420, 560].entries()) {
      await reached(page, ms)
      await page.screenshot({ path: screens(`${width}-${index + 5}-opening-${ms}ms.png`) })
    }
    await slowMotion(page, 1)
    await grown(page)
  }

  // The pill alone, enlarged: at 640, on a screen of four times the density.
  const dense = await browser.newContext({ baseURL, viewport: { width: 640, height: HEIGHT }, deviceScaleFactor: 4 })
  try {
    const close = await dense.newPage()
    await close.emulateMedia({ colorScheme: 'light' })
    await toPill(close)
    await eyesStill(close)
    // The pill is Mail's title, drawn out of sight inside it.
    const box = (await close.locator('[data-island-title]').boundingBox())!
    await close.screenshot({
      path: screens('640-pill-enlarged.png'),
      clip: { x: box.x + box.width / 2 - 90, y: box.y + box.height / 2 - 30, width: 180, height: 60 },
    })
  } finally {
    await dense.close()
  }
})

test('screenshots: Calendar’s week at 640 and 390; Clock at 640, 390 and 1280', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' })
  for (const width of [640, 390]) {
    await page.setViewportSize({ width, height: HEIGHT })
    await openNewChat(page)
    await openAppAnyWidth(page, 'Calendar')
    const app = island(page, 'Calendar')
    await app.getByRole('button', { name: 'This week', exact: true }).click()
    await expect(app.getByText('Pottery class with Maya')).toBeVisible()
    await still(page)
    await page.screenshot({ path: screens(`${width}-calendar-week.png`) })
  }
  // A Saturday afternoon, on the page's own clock.
  await page.clock.setFixedTime(new Date('2026-12-05T14:30:00'))
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: HEIGHT })
    await openNewChat(page)
    await openAppAnyWidth(page, 'Clock')
    await expect(island(page, 'Clock').getByText('Saturday, December 5')).toBeVisible()
    await page.screenshot({ path: screens(`${width}-clock.png`) })
  }
})
