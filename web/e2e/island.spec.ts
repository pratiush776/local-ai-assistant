import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'

// Mail's island and the Splash character, against the stand-in backend (mock/server.mjs).
// The island is open exactly while the chat has a view, so each close is also read back
// from the stand-in. The fixture fails any test whose page asked another origin. The
// stand-in's Starred tab holds two emails, its Unread tab enough to scroll, and a search
// for "policy" finds a long email.

/** A new, empty chat, opened. Returns its id. */
async function openNewChat(page: Page): Promise<string> {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  await expect(page.getByLabel('Message Splash')).toBeVisible()
  return id
}

/** The chat's view as the stand-in has it. */
async function viewOf(page: Page, id: string): Promise<unknown> {
  const read = await page.request.get(`/v0/threads/${id}`)
  return ((await read.json()) as { view: unknown }).view
}

/** The clicks of one `action` the page sends from now on. */
function clicksTo(page: Page, action: string): unknown[] {
  const sent: unknown[] = []
  page.on('request', (request) => {
    if (request.method() !== 'POST' || !/\/v0\/threads\/[^/]+\/view$/.test(request.url())) return
    const body = request.postDataJSON() as { action: string }
    if (body.action === action) sent.push(body)
  })
  return sent
}

const island = (page: Page) => page.getByRole('region', { name: 'Mail' })

/** Mail from the Apps menu of the docked panel. */
async function openMail(page: Page) {
  await page.getByRole('button', { name: 'Apps' }).click()
  await page.getByRole('menuitem', { name: 'Mail' }).click()
  await expect(island(page)).toBeVisible()
}

/** Waits for the island's morph to end, open. (Splash's eyes on it blink all the time.) */
async function grown(page: Page) {
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations({ subtree: true })
      .every((animation) => !(animation instanceof CSSTransition) || animation.playState !== 'running'),
  )
}

/** The island is gone and the chat has no view; Splash is home. */
async function closed(page: Page, id: string) {
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await expect(page.locator('.splash')).not.toHaveAttribute('data-away', '')
  expect(await viewOf(page, id)).toBeNull()
}

test('Splash is no launcher: a press on it opens nothing', async ({ page }) => {
  const id = await openNewChat(page)
  await page.locator('.splash').click()
  await page.waitForTimeout(600)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  expect(await viewOf(page, id)).toBeNull()
  await expect(page.locator('.splash')).not.toHaveAttribute('role', /./)
})

test('Apps → Mail opens the island from Splash; its close button closes it', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await grown(page)
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')
  await expect(island(page).getByRole('heading', { name: 'Mail' })).toBeVisible()
  await expect(island(page)).not.toContainText('as of')
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()
  await expect(island(page)).not.toContainText('mark.davies@example.com')
  await expect(island(page).getByRole('button', { name: /billing@acme-accounting\.example/ })).toBeVisible()

  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await closed(page, id)
  await expect(page.getByLabel('Message Splash')).toBeFocused()
})

test('a press on the message box keeps it open: the field takes the focus, and a message is typed and sent with the app in view', async ({ page }) => {
  const id = await openNewChat(page)
  const closes = clicksTo(page, 'close')
  await openMail(page)
  await grown(page)
  const field = page.getByLabel('Message Splash')
  await field.click()
  await expect(field).toBeFocused()
  await page.keyboard.type('Summarize the second one')
  // Splash is the island while it is open: your typing does not bring it back.
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible() // the answer is in
  await page.waitForTimeout(400)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')
  expect(await viewOf(page, id)).not.toBeNull()
  expect(closes).toEqual([])
})

test('a press outside closes it, and so does Escape inside it', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await grown(page)
  // The empty conversation, under the island and over the message box.
  await page.mouse.click(700, 560)
  await closed(page, id)

  await openMail(page)
  await grown(page)
  await island(page).getByLabel('Search mail').focus()
  await page.keyboard.press('Escape')
  await closed(page, id)
  await expect(page.getByLabel('Message Splash')).toBeFocused()
})

test('a press while it grows turns it back home', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  await page.mouse.click(700, 400)
  await closed(page, id)
})

test('the assistant closes it: a view event with no view', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await grown(page)
  // Typed from the keyboard, so no press lands outside the island.
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type('Please close my mail')
  await page.keyboard.press('Enter')
  await expect(page.getByText('Closed Mail.')).toBeVisible()
  await closed(page, id)
  // Closed by the assistant, Mail opens again from the Apps menu.
  await openMail(page)
  await grown(page)
})

test('Mail the assistant opens grows out of Splash, and closes', async ({ page }) => {
  // The chat is reached in the app: its first message is sent from the new-chat screen.
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type('Show me my latest email')
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  const id = decodeURIComponent(new URL(page.url()).pathname.split('/c/')[1])
  // The island moves as it opens: the view came while you were in the chat.
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations()
      .some((animation) => animation instanceof CSSTransition),
  )
  await expect(page.getByText('Here are your 5 latest emails.')).toBeVisible()
  await grown(page)
  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await closed(page, id)
})

const panel = (page: Page) => page.getByRole('navigation', { name: 'Conversations' })

test('leaving a chat for another closes its app, and coming back opens nothing', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await grown(page)
  // Left from the keyboard, so no press lands outside the island first.
  await panel(page).getByRole('link', { name: 'Travel policy changes' }).focus()
  await page.keyboard.press('Enter')
  await expect(page).not.toHaveURL(new RegExp(`/c/${id}$`))
  await expect.poll(() => viewOf(page, id)).toBeNull()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  await page.goBack()
  await expect(page).toHaveURL(new RegExp(`/c/${id}$`))
  await page.waitForTimeout(600)
  await expect(page.locator('.island-wrap')).toHaveCount(0)
})

test('starting a new chat closes the app of the chat left', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await grown(page)
  await panel(page).getByRole('button', { name: 'New chat' }).focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/$/)
  await expect.poll(() => viewOf(page, id)).toBeNull()
})

test('arriving in a chat that has a view shows the island open, with no motion', async ({ page }) => {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.request.post(`/v0/threads/${id}/view`, { data: { action: 'start' } })
  await page.goto(`/c/${id}`)
  await expect(island(page)).toBeVisible()
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  const moving = await page.evaluate(() =>
    [...document.querySelectorAll('.island-wrap, .splash')]
      .flatMap((element) => element.getAnimations({ subtree: true }))
      .filter((animation) => animation instanceof CSSTransition).length,
  )
  expect(moving).toBe(0)
  await expect(page.locator('.splash')).toHaveAttribute('data-away', '')
})

/** The island's size now: shown (its clip), laid out (always the cap), its content's, and the floor. */
async function sizeOf(page: Page) {
  return page.locator('.island').evaluate((el: HTMLElement) => {
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
    const content = el.querySelector<HTMLElement>('.island-content')!
    return {
      shown: parseFloat(el.style.getPropertyValue('--island-h')),
      box: el.offsetHeight,
      content: content.offsetHeight,
      floor: 20 * rem,
      cap: Math.min(0.62 * innerHeight, innerHeight - 14 * rem),
      top: el.getBoundingClientRect().top,
    }
  })
}

const tab = (page: Page, name: string) => island(page).getByRole('button', { name, exact: true })

/** Waits until no transition of the island's clip runs. */
async function settled(page: Page) {
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations()
      .every((animation) => !(animation instanceof CSSTransition) || animation.playState !== 'running'),
  )
}

test('the island is as high as its content, between the floor and the cap', async ({ page }) => {
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  const five = await sizeOf(page)
  expect(five.box).toBeCloseTo(five.cap, 0)
  expect(five.shown).toBe(five.content)
  expect(five.shown).toBeGreaterThan(five.floor)
  expect(five.shown).toBeLessThan(five.cap)

  // Two rows: the floor holds it, so it never looks like a stub.
  await tab(page, 'Starred').click()
  await expect(island(page).getByRole('button', { name: /People Team/ })).toBeVisible()
  await settled(page)
  const two = await sizeOf(page)
  expect(two.shown).toBeCloseTo(two.floor, 0)
  expect(two.box).toBe(five.box)

  // Many rows: the cap holds it, and the rows scroll inside under the pinned head.
  await tab(page, 'Unread').click()
  await expect(island(page).getByRole('button', { name: /Insurance Desk/ })).toBeAttached()
  await settled(page)
  const many = await sizeOf(page)
  expect(many.shown).toBeCloseTo(many.cap, 0)
  const rows = island(page).locator('.island-scroll')
  expect(await rows.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true)
  await expect(rows).toHaveAttribute('data-below', '')
  await expect(rows).not.toHaveAttribute('data-above')
  const search = island(page).getByLabel('Search mail')
  const before = (await search.boundingBox())!.y
  await rows.evaluate((el) => el.scrollTo(0, el.scrollHeight))
  await expect(rows).toHaveAttribute('data-above', '')
  await expect(rows).not.toHaveAttribute('data-below')
  expect((await search.boundingBox())!.y).toBe(before)
  await expect(tab(page, 'Unread')).toBeInViewport()
  const last = (await island(page).getByRole('button', { name: /Insurance Desk/ }).boundingBox())!
  expect(last.y + last.height).toBeLessThanOrEqual(many.top + many.shown)
})

test('another list starts at its top, not where the last one was scrolled to', async ({ page }) => {
  // A window low enough that the five latest scroll too.
  await page.setViewportSize({ width: 1280, height: 560 })
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  await tab(page, 'Unread').click()
  await expect(island(page).getByRole('button', { name: /Insurance Desk/ })).toBeAttached()
  const rows = island(page).locator('.island-scroll')
  await rows.evaluate((el) => el.scrollTo(0, el.scrollHeight))
  await tab(page, 'All').click()
  await expect(island(page).getByRole('button', { name: /Insurance Desk/ })).toHaveCount(0)
  expect(await rows.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true)
  expect(await rows.evaluate((el) => el.scrollTop)).toBe(0)
  await expect(rows).not.toHaveAttribute('data-above')
})

test('a long email scrolls under its pinned subject', async ({ page }) => {
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  await island(page).getByLabel('Search mail').fill('policy')
  await island(page).getByLabel('Search mail').press('Enter')
  await island(page).getByRole('button', { name: /The new travel policy, in full/ }).click()
  const subject = island(page).getByRole('heading', { name: 'The new travel policy, in full' })
  await expect(subject).toBeVisible()
  await settled(page)
  const size = await sizeOf(page)
  expect(size.shown).toBeCloseTo(size.cap, 0)
  const body = island(page).locator('.island-scroll')
  expect(await body.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true)
  const before = (await subject.boundingBox())!.y
  await body.evaluate((el) => el.scrollTo(0, el.scrollHeight))
  await expect(body).toHaveAttribute('data-above', '')
  expect((await subject.boundingBox())!.y).toBe(before)
  await expect(island(page).getByText('The People Team', { exact: false }).last()).toBeInViewport()
})

test('a change of height eases on the clip, from where it is; the box itself never changes height', async ({ page }) => {
  await openNewChat(page)
  await openMail(page)
  await grown(page)
  await tab(page, 'Starred').click()
  await expect(island(page).getByRole('button', { name: /People Team/ })).toBeVisible()
  await settled(page)
  const from = await sizeOf(page)
  await island(page).getByRole('button', { name: /People Team/ }).click()
  // Halfway through, the shown edge is between the two heights; the box is the cap all along.
  const run = await page.locator('.island').evaluate(async (el: HTMLElement) => {
    const clip = () =>
      el.getAnimations().find((a) => a instanceof CSSTransition && a.transitionProperty === 'clip-path') as
        | CSSTransition
        | undefined
    let transition = clip()
    for (let frame = 0; !transition && frame < 120; frame++) {
      await new Promise(requestAnimationFrame)
      transition = clip()
    }
    if (!transition) return null
    const timing = transition.effect!.getTiming()
    transition.pause()
    transition.currentTime = Number(timing.duration) / 2
    const half = getComputedStyle(el).clipPath
    const box = el.offsetHeight
    transition.play()
    await transition.finished
    return { duration: timing.duration, easing: timing.easing, half, box }
  })
  expect(run).not.toBeNull()
  expect(run!.duration).toBe(400)
  expect(run!.easing?.replace(/\s/g, '')).toBe('cubic-bezier(0.32,0.72,0,1)')
  expect(run!.box).toBe(from.box)
  const to = await sizeOf(page)
  expect(to.shown).toBeGreaterThan(from.shown)
  const half = Number(/calc\(100% - ([\d.]+)px\)/.exec(run!.half)?.[1])
  expect(half).toBeGreaterThan(from.shown)
  expect(half).toBeLessThan(to.shown)
})

test('opening takes 680ms and closing 520ms, on the strong curves, the app fading in over the last third', async ({ page }) => {
  const id = await openNewChat(page)
  /** The island's running transitions, by property, with their timing. */
  const timings = () =>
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
  const IN_OUT = 'cubic-bezier(0.77,0,0.175,1)'
  const DRAWER = 'cubic-bezier(0.32,0.72,0,1)'
  const EXPO = 'cubic-bezier(0.87,0,0.13,1)'
  await page.getByRole('button', { name: 'Apps' }).click()
  await page.getByRole('menuitem', { name: 'Mail' }).click()
  await page.waitForFunction(() =>
    document.querySelector('.island')?.getAnimations().some((a) => a instanceof CSSTransition),
  )
  const opening = await timings()
  expect(opening['island transform']).toEqual({ duration: 680, delay: 0, easing: DRAWER })
  expect(opening['island clip-path']).toEqual({ duration: 680, delay: 0, easing: EXPO })
  expect(opening['island-content opacity']).toMatchObject({ duration: 227, delay: 453 })
  await grown(page)

  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await page.waitForFunction(() =>
    document.querySelector('.island')?.getAnimations().some((a) => a instanceof CSSTransition),
  )
  const closing = await timings()
  expect(closing['island transform']).toEqual({ duration: 520, delay: 0, easing: IN_OUT })
  expect(closing['island clip-path']).toEqual({ duration: 520, delay: 0, easing: EXPO })
  await closed(page, id)
})

test('a press inside the island’s box but under its shown edge is a press outside', async ({ page }) => {
  const id = await openNewChat(page)
  await openMail(page)
  await grown(page)
  await tab(page, 'Starred').click()
  await expect(island(page).getByRole('button', { name: /People Team/ })).toBeVisible()
  await settled(page)
  const size = await sizeOf(page)
  const box = (await page.locator('.island').boundingBox())!
  expect(size.top + size.shown + 40).toBeLessThan(box.y + box.height)
  await page.mouse.click(box.x + box.width / 2, size.top + size.shown + 40)
  await closed(page, id)
})

/** The chat the page's clicks on an island go to from now on, as the clicks name it. */
function clickedChats(page: Page): string[] {
  const ids: string[] = []
  page.on('request', (request) => {
    const match = /\/v0\/threads\/([^/]+)\/view$/.exec(new URL(request.url()).pathname)
    if (request.method() === 'POST' && match) ids.push(decodeURIComponent(match[1]))
  })
  return ids
}

/** A point on the screen. */
type Point = { x: number; y: number }

/** Where the island and Splash at home were on one frame, and the new-chat screen's column. */
interface Frame {
  /** The island's top centre, which is Splash's centre while it is Splash-sized. */
  island: Point
  /** The centre of Splash's body at home. */
  splash: Point
  /** The top of the message box. */
  box: number
  /** The column's own animations on that frame: what each moves, how long, on what curve. */
  moves: { what: string[]; duration: number; easing: string }[]
}

/**
 * Records, on the page, the frame the island is drawn at home on (`homeFrame`, once) and
 * then every frame while it is there (`lastFrame`, the newest).
 */
async function watchFrames(page: Page) {
  await page.evaluate(() => {
    const w = window as unknown as { homeFrame?: Frame; lastFrame?: Frame }
    const frame = (): Frame | undefined => {
      const section = document.querySelector<HTMLElement>('.island')
      const body = document.querySelector('.splash:not([data-place]) .splash-hop')
      const field = document.getElementById('message')
      if (!section || !body || !field) return undefined
      // The island is moved and scaled about its top centre (index.css, theme/island.ts).
      const drawn = section.getBoundingClientRect()
      const scale = drawn.width / section.offsetWidth
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize)
      const splash = body.getBoundingClientRect()
      const column = field.closest('.max-w-column')!
      return {
        island: { x: drawn.left + drawn.width / 2, y: drawn.top + scale * 1.05 * rem },
        splash: { x: splash.left + splash.width / 2, y: splash.top + splash.height / 2 },
        box: field.closest('form')!.getBoundingClientRect().top,
        moves: column.getAnimations().map((animation) => {
          const effect = animation.effect as KeyframeEffect
          const timing = effect.getTiming()
          return {
            what: Object.keys(effect.getKeyframes()[0]).filter((key) => !['offset', 'easing', 'composite', 'computedOffset'].includes(key)),
            duration: Number(timing.duration),
            easing: String(timing.easing),
          }
        }),
      }
    }
    new MutationObserver(() => {
      if (w.homeFrame || document.querySelector('.island-wrap')?.getAttribute('data-phase') !== 'home') return
      w.homeFrame = frame()
    }).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['data-phase'] })
    const loop = () => {
      w.lastFrame = frame() ?? w.lastFrame
      requestAnimationFrame(loop)
    }
    requestAnimationFrame(loop)
  })
}

const frameOf = (page: Page, which: 'homeFrame' | 'lastFrame') =>
  page.evaluate((key) => (window as unknown as Record<string, Frame>)[key], which)

/** How visible `locator` is: its opacity times its ancestors'. */
const seen = (locator: ReturnType<Page['locator']>) =>
  locator.evaluate((element) => {
    let opacity = 1
    for (let at: Element | null = element; at; at = at.parentElement) opacity *= Number(getComputedStyle(at).opacity)
    return opacity
  })

test('on the new-chat screen Apps → Mail opens Mail over it in a chat’s layout, growing out of Splash at home on the message box and folding back there', async ({ page }) => {
  await page.goto('/')
  const heading = page.getByRole('heading', { level: 1 })
  await expect(heading).toHaveText(/^Good /)
  const form = page.getByLabel('Message Splash').locator('xpath=ancestor::form')
  const centred = (await form.boundingBox())!
  const chats = clickedChats(page)
  await watchFrames(page)
  await openMail(page)
  await page.waitForFunction(() =>
    document
      .querySelector('.island')
      ?.getAnimations()
      .some((animation) => animation instanceof CSSTransition && animation.transitionProperty === 'transform'),
  )
  await grown(page)
  await expect(page).toHaveURL(/\/$/)

  // It grows from Splash at home, on the message box's top edge, as the box starts down
  // from the middle on Splash's travel.
  const start = await frameOf(page, 'homeFrame')
  expect(Math.abs(start.island.x - start.splash.x)).toBeLessThan(1)
  expect(Math.abs(start.island.y - start.splash.y)).toBeLessThan(1)
  expect(Math.abs(start.box - centred.y)).toBeLessThan(1)
  expect(start.splash.y).toBeLessThan(start.box)
  expect(start.box - start.splash.y).toBeLessThan(30)
  expect(start.moves).toEqual([{ what: ['transform'], duration: 560, easing: expect.stringContaining('cubic-bezier') }])

  // Open: the greeting has stepped away, the box is at the bottom under the island, and
  // Splash is the island.
  await expect.poll(() => seen(heading)).toBe(0)
  const bottom = (await form.boundingBox())!
  expect(bottom.y).toBeGreaterThan(centred.y + 100)
  await expect(page.locator('.splash:not([data-place])')).toHaveAttribute('data-away', '')
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()
  const [id] = chats
  expect(await viewOf(page, id)).not.toBeNull()
  // It stays open: no read from before the start takes the view back.
  await page.waitForTimeout(800)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  expect(await viewOf(page, id)).not.toBeNull()

  // Closed, it folds back into Splash at home, and then the screen is centred again with
  // Splash beside the greeting.
  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await expect(page.locator('.island-wrap')).toHaveCount(0)
  const end = await frameOf(page, 'lastFrame')
  expect(Math.abs(end.island.x - end.splash.x)).toBeLessThan(4)
  expect(Math.abs(end.island.y - end.splash.y)).toBeLessThan(4)
  expect(Math.abs(end.box - bottom.y)).toBeLessThan(1)
  await expect.poll(() => seen(heading)).toBe(1)
  await expect.poll(async () => Math.abs((await form.boundingBox())!.y - centred.y)).toBeLessThan(1)
  await expect(page.locator('.splash')).toHaveCount(1)
  await expect(page.locator('.splash[data-place="greeting"]')).not.toHaveAttribute('data-away', '')
  expect(await viewOf(page, id)).toBeNull()
  await expect(page.getByLabel('Message Splash')).toBeFocused()
})

test('where motion is reduced, the new-chat screen changes layout with a fade, and nothing travels', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  await watchFrames(page)
  await openMail(page)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  const start = await frameOf(page, 'homeFrame')
  expect(start.moves).toEqual([{ what: ['opacity'], duration: 140, easing: 'linear' }])
})

test('at 640 wide, Apps → Mail in the chats sheet of the new-chat screen opens Mail over it', async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 800 })
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/^Good /)
  const chats = clickedChats(page)
  await page.getByRole('button', { name: 'Chats', exact: true }).click()
  const sheet = page.getByRole('dialog', { name: 'Chats' })
  await sheet.getByRole('button', { name: 'Apps' }).click()
  await page.getByRole('menuitem', { name: 'Mail' }).click()
  await expect(sheet).toHaveCount(0)
  await grown(page)
  await expect(page).toHaveURL(/\/$/)
  await expect(island(page).getByRole('button', { name: /Mark Davies/ })).toBeVisible()
  await page.waitForTimeout(800)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  expect(await viewOf(page, chats[0])).not.toBeNull()
})

test('Splash greets on the new-chat screen at twice its size, looks around, and goes home with the first message', async ({ page }) => {
  await page.goto('/')
  const heading = page.getByRole('heading', { level: 1 })
  await expect(heading).toHaveText(/^Good /)
  const greeter = page.locator('.splash[data-place="greeting"]')
  const rem = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize))
  const body = (await greeter.locator('.splash-hop').boundingBox())!
  const words = (await heading.boundingBox())!
  expect(body.width).toBeCloseTo(4.2 * rem, 0)
  // Beside the greeting: after its words, level with them, and the greeting keeps its left edge.
  expect(body.x).toBeGreaterThan(words.x + words.width)
  expect(body.y + body.height / 2).toBeGreaterThan(words.y)
  expect(body.y + body.height / 2).toBeLessThan(words.y + words.height)
  const form = (await page.getByLabel('Message Splash').locator('xpath=ancestor::form').boundingBox())!
  expect(words.x).toBeCloseTo(form.x, 0)

  // Its eyes follow what you do.
  await page.mouse.move(5, 5)
  await expect
    .poll(() => greeter.locator('.splash-eyes').evaluate((el: HTMLElement) => el.style.transform))
    .toMatch(/translate/)

  const field = page.getByLabel('Message Splash')
  await field.fill('Hello there')
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  const home = page.locator('.splash').first()
  await expect(home).not.toHaveAttribute('data-place', /./)
  // It travels home from the greeting, then sits there at its own size (2.1rem, give or
  // take the squash of its hop while the turn runs).
  const travels = () =>
    home.evaluate(
      (el) => el.getAnimations().filter((a) => !(a instanceof CSSTransition) && !(a instanceof CSSAnimation)).length,
    )
  expect(await travels()).toBe(1)
  await expect.poll(travels).toBe(0)
  expect((await home.locator('.splash-hop').boundingBox())!.width).toBeLessThan(3 * rem)
})

for (const viewport of [
  { width: 640, height: 800 },
  { width: 390, height: 844 },
]) {
  test(`at ${viewport.width} wide, a long list keeps the newest reply and the message box in view`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await page.goto('/')
    const field = page.getByLabel('Message Splash')
    await field.fill('Show me my latest email')
    await field.press('Enter')
    const reply = page.getByText('Here are your 5 latest emails.')
    await expect(reply).toBeVisible({ timeout: 15_000 })
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
    await grown(page)
    await tab(page, 'Unread').click()
    await expect(island(page).getByRole('button', { name: /Insurance Desk/ })).toBeAttached()
    await settled(page)
    const size = await sizeOf(page)
    expect(size.shown).toBeCloseTo(size.cap, 0)
    const bottom = size.top + size.shown
    expect((await reply.boundingBox())!.y).toBeGreaterThan(bottom)
    expect((await field.boundingBox())!.y).toBeGreaterThan(bottom)
  })
}

test('where motion is reduced, the island fades in its place and does not travel', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  const id = await openNewChat(page)
  await openMail(page)
  await expect(page.locator('.island-wrap')).toHaveAttribute('data-phase', 'open')
  const transform = await page.locator('.island').evaluate((el) => getComputedStyle(el).transform)
  expect(transform).toBe('none')
  // It fades out in its place too, and Splash is home again.
  await island(page).getByRole('button', { name: 'Close Mail' }).click()
  await closed(page, id)
})
