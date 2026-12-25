import { join } from 'node:path'
import type { Locator, Page, Request } from '@playwright/test'
import { expect, test } from './fixtures'

// The small motions of Splash island, against the stand-in backend (mock/server.mjs): a
// reminder's tick (drawn at once, held, then the row leaves and the rows close up), the
// finished day (Today ticked empty: a line, and Splash cheering once), the card that
// becomes its receipt, the tabs' one sliding indicator, and a new list's rows coming in;
// each where motion is reduced too. The stand-in's reminders are one store for every chat,
// as it starts with each test: Today lists "Return the library book", "Call the dentist"
// and "Submit the receipt".

/** The stand-in as it starts again, for a part of a test that needs Today whole. */
async function restart(page: Page) {
  expect((await page.request.post('/__reset')).status()).toBe(204)
}

/** A new, empty chat, opened. */
async function openNewChat(page: Page) {
  const created = await page.request.post('/v0/threads')
  const { thread_id: id } = (await created.json()) as { thread_id: string }
  await page.goto(`/c/${id}`)
  await expect(page.getByLabel('Message Splash')).toBeVisible()
}

const island = (page: Page, name = 'Reminders') => page.getByRole('region', { name })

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

/** Reminders, open in a new chat, at rest. */
async function openReminders(page: Page) {
  await openNewChat(page)
  await openApp(page, 'Reminders')
  await grown(page)
}

/**
 * Sends `text` from the keyboard and waits for `answer` in the conversation and for the turn
 * to end: the answer is drawn while the turn still runs, and a tick made then is refused
 * as busy.
 */
async function say(page: Page, text: string, answer: string | RegExp) {
  const field = page.getByLabel('Message Splash')
  await field.focus()
  await page.keyboard.type(text)
  await page.keyboard.press('Enter')
  await expect(page.locator('main').getByText(answer)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
}

const tick = (page: Page, text: string, done = false) =>
  island(page).getByRole('button', { name: `Mark "${text}" as ${done ? 'not done' : 'done'}` })

/** The row of the list showing `text`, the one leaving included (hidden from screen readers). */
const row = (page: Page, text: string): Locator => island(page).locator('li').filter({ hasText: text })

/** A tick sent by hand: `POST /v0/apps/{app}/items/{id}/act`. */
const ACT = '**/v0/apps/*/items/*/act'

/** The ticks the page sends from now on: the item, and the action. */
function ticksSent(page: Page): { id: string; action: string }[] {
  const sent: { id: string; action: string }[] = []
  page.on('request', (request: Request) => {
    const match = /\/v0\/apps\/[^/]+\/items\/([^/]+)\/act$/.exec(new URL(request.url()).pathname)
    if (request.method() === 'POST' && match) {
      sent.push({ id: decodeURIComponent(match[1]), action: (request.postDataJSON() as { action: string }).action })
    }
  })
  return sent
}

/** Presses a button of the conversation from the keyboard: a press there would be a press outside the island. */
async function pressInChat(page: Page, name: string) {
  await page.locator('main').getByRole('button', { name, exact: true }).focus()
  await page.keyboard.press('Enter')
}

/** A clip-path's four insets in px (top, right, bottom, left). */
const insets = (clip: string) => (/inset\(([^)]*)\)/.exec(clip)?.[1] ?? '').split(' ').slice(0, 4).map(parseFloat)

interface Leave {
  /** When the tick was pressed, when the list came again, when the row began to fade, when it was gone. */
  at: number
  listed: number
  faded: number
  gone: number
  fade: string[]
  /** The first keyframe of each row's move as the rows closed up. */
  moves: string[]
}

/**
 * Records, on the page, the way the row showing `text` leaves the Reminders list after its
 * tick (or the assistant's change): when the list came again with `next` at number 1, when
 * the row began to fade (and what its fade changes), when it was gone, and how the rows
 * under it moved.
 */
async function watchLeave(page: Page, text: string, next: string, n = 1) {
  await page.evaluate(
    ([text, next, n]) => {
      const list = document.querySelector('.island ul')!
      const seen = { at: 0, listed: 0, faded: 0, gone: 0, fade: [] as string[], moves: [] as string[] }
      ;(window as unknown as { leave: typeof seen }).leave = seen
      document.addEventListener('click', () => (seen.at ||= performance.now()), true)
      const leaving = () => [...list.children].find((li) => li.textContent?.includes(text))
      const check = () => {
        const item = leaving()
        const now = performance.now()
        if (item && !seen.listed && [...list.children].some((li) => li.textContent?.startsWith(`${n}${next}`))) {
          seen.listed = now
        }
        const fade = item?.getAnimations().find((a) => a.id === 'leave')
        if (fade && !seen.faded) {
          seen.faded = now
          seen.fade = (fade.effect as KeyframeEffect).getKeyframes().map((frame) => Object.keys(frame).filter((k) => !['offset', 'easing', 'composite', 'computedOffset'].includes(k)).join())
        }
        if (!item && seen.at && !seen.gone) {
          seen.gone = now
          for (const li of list.children) {
            for (const move of li.getAnimations()) {
              if (move.id === 'close-up') seen.moves.push(String((move.effect as KeyframeEffect).getKeyframes()[0].transform))
            }
          }
          return
        }
        requestAnimationFrame(check)
      }
      new MutationObserver(check).observe(list, { childList: true, subtree: true, characterData: true })
      requestAnimationFrame(check)
    },
    [text, next, n] as const,
  )
}

const leaveSeen = (page: Page) => page.evaluate(() => (window as unknown as { leave: Leave }).leave)

/** Counts, on the page, each time Splash cheers on the island, with its droplets then drawn. */
async function watchCheers(page: Page) {
  await page.evaluate(() => {
    const wrap = document.querySelector('.island-wrap')!
    const cheers: number[] = []
    ;(window as unknown as { cheers: number[] }).cheers = cheers
    new MutationObserver(() => {
      if (wrap.hasAttribute('data-cheer')) cheers.push(wrap.querySelectorAll('.island-kicks i').length)
    }).observe(wrap, { attributes: true, attributeFilter: ['data-cheer'] })
  })
}

const cheers = (page: Page) => page.evaluate(() => (window as unknown as { cheers: number[] }).cheers)

test('a tick shows at once, before the backend answers, and is drawn back out when it fails', async ({ page }) => {
  await openReminders(page)
  let release = () => {}
  const held = new Promise<void>((resolve) => (release = resolve))
  await page.route(ACT, async (route) => {
    await held
    await route.fulfill({ status: 502, contentType: 'application/json', body: '{"error":"unreachable"}' })
  })
  // What moves inside the row in the frame after the press.
  await page.evaluate(() => {
    document.addEventListener(
      'click',
      () =>
        requestAnimationFrame(() => {
          const item = document.querySelector('.island li:nth-child(2)')!
          ;(window as unknown as { moving: string[] }).moving = item
            .getAnimations({ subtree: true })
            .map((a) => (a as CSSTransition).transitionProperty)
        }),
      { capture: true, once: true },
    )
  })
  const dentist = row(page, 'Call the dentist')

  await tick(page, 'Call the dentist').click()
  // Before any answer: ticked, the disc filling, the check and the strike drawn in.
  await expect(tick(page, 'Call the dentist', true)).toBeVisible()
  await expect(dentist.locator('[data-check]')).toHaveClass(/\[clip-path:inset\(0\)\]/)
  await expect(dentist.locator('[data-struck]')).toHaveClass(/\[clip-path:inset\(0\)\]/)
  await expect(dentist.locator('[data-fill]')).not.toHaveClass(/opacity-0/)
  const moving = await page.evaluate(() => (window as unknown as { moving: string[] }).moving)
  expect(moving).toEqual(expect.arrayContaining(['opacity', 'scale', 'clip-path']))
  // The answer is still held: the row is pressed only once.
  await tick(page, 'Call the dentist', true).click({ force: true })

  release()
  // Failed: drawn back out, the row stays, and the line says so.
  await expect(tick(page, 'Call the dentist')).toBeVisible()
  await expect(dentist.locator('[data-check]')).toHaveClass(/\[clip-path:inset\(0_100%_0_0\)\]/)
  await expect(dentist.locator('[data-struck]')).toHaveClass(/\[clip-path:inset\(0_100%_0_0\)\]/)
  await expect(island(page).getByRole('status')).toHaveText('Could not reach Reminders.')
  await expect(island(page).locator('li')).toHaveCount(3)
})

test('a tick refused is drawn back out and says why, once', async ({ page }) => {
  await openReminders(page)
  await page.route(ACT, (route) => route.fulfill({ status: 409, contentType: 'application/json', body: '{"error":"busy"}' }))
  await tick(page, 'Call the dentist').click()
  await expect(tick(page, 'Call the dentist')).toBeVisible()
  await expect(island(page).getByRole('status')).toHaveText('Splash is busy. Try again in a moment.')
  await expect(island(page).locator('li')).toHaveCount(3)
})

test('a ticked row holds 600ms, then fades, and the rows under it close up by transform; the numbers change when the list comes', async ({ page }) => {
  await openReminders(page)
  await watchLeave(page, 'Return the library book', 'Call the dentist')

  await tick(page, 'Return the library book').click()
  // The list comes at once: the row stays in its place, ticked, off, its number gone, while
  // the row under it takes number 1.
  const leaving = row(page, 'Return the library book')
  await expect(leaving).toHaveAttribute('aria-hidden', 'true')
  await expect(tick(page, 'Call the dentist')).toHaveAttribute('id', 'reminder-tick-1')
  await expect(leaving.locator('[data-check]')).toHaveClass(/\[clip-path:inset\(0\)\]/)

  await expect.poll(async () => (await leaveSeen(page)).gone, { timeout: 5000 }).toBeGreaterThan(0)
  const seen = await leaveSeen(page)
  expect(seen.listed - seen.at).toBeLessThan(500)
  // Held about 600ms from the tick, then a fade of 140ms that changes opacity alone.
  expect(seen.faded - seen.at).toBeGreaterThanOrEqual(580)
  expect(seen.faded - seen.at).toBeLessThan(900)
  expect(seen.gone - seen.faded).toBeGreaterThanOrEqual(100)
  expect(seen.fade).toEqual(['opacity', 'opacity'])
  // The two rows under it move up from where they were: a transform, not a height.
  expect(seen.moves).toHaveLength(2)
  for (const move of seen.moves) expect(Number(/translateY\(([\d.]+)px\)/.exec(move)?.[1])).toBeGreaterThan(20)
  await expect(island(page).locator('li')).toHaveCount(2)
})

test('several rows ticked one after another each leave; Today ticked empty says so and Splash cheers once; opened empty, it only says Nothing here', async ({ page }) => {
  const ticks = ticksSent(page)
  await openReminders(page)
  await watchCheers(page)
  const app = island(page)

  for (const text of ['Return the library book', 'Call the dentist', 'Submit the receipt']) {
    await tick(page, text).click()
  }
  await expect(app.getByText('All done for today.')).toBeVisible()
  // Each tick names its own item.
  expect(ticks).toEqual([
    { id: 'reminder-1', action: 'done' },
    { id: 'reminder-2', action: 'done' },
    { id: 'reminder-3', action: 'done' },
  ])
  await expect.poll(() => cheers(page)).toEqual([4])
  await expect(page.locator('.island-wrap')).not.toHaveAttribute('data-cheer')
  await expect(page.locator('.island-kicks')).toHaveCount(0)

  // Today opened again, empty: only "Nothing here.", and no cheer.
  await app.getByRole('button', { name: 'This week', exact: true }).click()
  await expect(app.getByText('Pay the electricity bill')).toBeVisible()
  await app.getByRole('button', { name: 'Today', exact: true }).click()
  await expect(app.getByText('Nothing here.')).toBeVisible()
  await expect(app.getByText('All done for today.')).toHaveCount(0)
  expect(await cheers(page)).toEqual([4])

  // Done lists the three; one unticked there leaves Done the same way, with no cheer.
  await app.getByRole('button', { name: 'Done', exact: true }).click()
  await expect(tick(page, 'Call the dentist', true)).toBeVisible()
  await watchLeave(page, 'Call the dentist', '')
  await tick(page, 'Call the dentist', true).click()
  await expect(row(page, 'Call the dentist').locator('[data-check]')).toHaveClass(/\[clip-path:inset\(0_100%_0_0\)\]/)
  await expect(row(page, 'Call the dentist').locator('[data-struck]')).toHaveClass(/\[clip-path:inset\(0_100%_0_0\)\]/)
  await expect.poll(async () => (await leaveSeen(page)).gone, { timeout: 5000 }).toBeGreaterThan(0)
  expect(await cheers(page)).toEqual([4])
})

test("the assistant's approved change ticks its row before it leaves, and the card's receipt draws its tick; a declined card settles without", async ({ page }) => {
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await grown(page)
  await say(page, 'Please mark reminder 2 done', 'Change this reminder?')
  await expect(row(page, 'Call the dentist')).toContainText('Splash is asking about this one')
  await watchLeave(page, 'Call the dentist', 'Submit the receipt', 2)
  // How the card leaves: its animations as the receipt comes.
  await page.evaluate(() => {
    const main = document.querySelector('main')!
    new MutationObserver((_, observer) => {
      const receipt = main.querySelector('[data-receipt]')
      if (!receipt) return
      observer.disconnect()
      const card = receipt.parentElement!.querySelector(':scope > section')
      ;(window as unknown as { cardLeaves: string[] }).cardLeaves = (card?.getAnimations() ?? []).flatMap((a) =>
        (a.effect as KeyframeEffect).getKeyframes().map((frame) => `${String(frame.clipPath)}|${String(frame.opacity)}`),
      )
    }).observe(main, { childList: true, subtree: true })
  })

  await pressInChat(page, 'Change reminder')
  await expect(page.locator('main').getByText('Reminder changed')).toBeVisible()
  // The receipt's tick is drawn in, as the card closes up to its height and fades.
  await expect(page.locator('[data-receipt] [data-draw]')).toHaveCount(1)
  const leaves = await page.evaluate(() => (window as unknown as { cardLeaves: string[] }).cardLeaves)
  expect(leaves).toHaveLength(2)
  // From the whole card, opaque, to its top part as high as the receipt, faded out.
  const [whole, top] = leaves.map((frame) => {
    const [clip, opacity] = frame.split('|')
    const sides = (/^inset\(([^r]*)round /.exec(clip)?.[1] ?? '').trim().split(' ').map(parseFloat)
    return { sides: [0, 1, 2, 3].map((side) => sides[side] ?? sides[side - 2] ?? sides[0]), opacity }
  })
  expect(whole).toEqual({ sides: [0, 0, 0, 0], opacity: '1' })
  expect(top.opacity).toBe('0')
  expect([top.sides[0], top.sides[1], top.sides[3]]).toEqual([0, 0, 0])
  expect(top.sides[2]).toBeGreaterThan(40)

  // The row the question was about is ticked in its place, then leaves as a tick of one's own.
  await expect(row(page, 'Call the dentist').locator('[data-check]')).toHaveClass(/\[clip-path:inset\(0\)\]/)
  await expect.poll(async () => (await leaveSeen(page)).gone, { timeout: 5000 }).toBeGreaterThan(0)
  const seen = await leaveSeen(page)
  expect(seen.gone - seen.listed).toBeGreaterThanOrEqual(600)
  await expect(island(page).locator('li')).toHaveCount(2)

  // Declined: the receipt comes with nothing drawn, and the row stays.
  await restart(page)
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await grown(page)
  await say(page, 'Please delete reminder 2', "This can't be undone.")
  await pressInChat(page, 'No')
  await expect(page.locator('main').getByText('Not deleted')).toBeVisible()
  await expect(page.locator('[data-draw]')).toHaveCount(0)
  await expect(tick(page, 'Call the dentist')).toBeVisible()
  await expect(island(page).locator('li')).toHaveCount(3)
})

test("Today emptied by the assistant's approved change says it is all done, and Splash does not cheer", async ({ page }) => {
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await grown(page)
  await watchCheers(page)
  for (const text of ['Return the library book', 'Submit the receipt']) await tick(page, text).click()
  await expect(island(page).locator('li')).toHaveCount(1)
  await say(page, 'Please mark reminder 1 done', 'Change this reminder?')
  await pressInChat(page, 'Change reminder')
  await expect(island(page).getByText('All done for today.')).toBeVisible()
  await page.waitForTimeout(800)
  expect(await cheers(page)).toEqual([])
  await expect(page.locator('.island-wrap')).not.toHaveAttribute('data-cheer')
})

test('the tabs have one indicator: it moves to the tab pressed at once, before its list comes, and turns from where it is when another is pressed on the way', async ({ page }) => {
  await openReminders(page)
  const app = island(page)
  const indicator = page.locator('[data-tab-indicator]')
  const tab = (name: string) => app.getByRole('button', { name, exact: true })
  await expect(indicator).toHaveCount(1)
  await indicator.evaluate((element) => ((window as unknown as { indicator: Element }).indicator = element))
  /** The indicator's left inset, and the chosen tab's left. */
  const where = () =>
    indicator.evaluate((element) => ({
      clip: getComputedStyle(element).clipPath,
      left: (element.parentElement!.querySelector('[aria-pressed="true"]') as HTMLElement).offsetLeft,
      same: element === (window as unknown as { indicator: Element }).indicator,
      sliding: element.getAnimations().filter((a) => a instanceof CSSTransition).map((a) => (a as CSSTransition).transitionProperty),
    }))
  const at = async () => {
    const now = await where()
    return Math.abs(insets(now.clip)[3] - now.left) < 1 && now.sliding.length === 0
  }
  const slides = () =>
    page.waitForFunction(() =>
      document.querySelector('[data-tab-indicator]')?.getAnimations().some((a) => a instanceof CSSTransition && a.transitionProperty === 'clip-path'),
    )
  await expect.poll(at).toBe(true)

  // Pressed: chosen, and the indicator on its way, while the list it asked for is held.
  let release = () => {}
  const held = new Promise<void>((resolve) => (release = resolve))
  await page.route('**/v0/apps/reminders/items?tab=week', async (route) => {
    await held
    await route.continue()
  })
  await tab('This week').click()
  await expect(tab('This week')).toHaveAttribute('aria-pressed', 'true')
  await expect(tab('Today')).toHaveAttribute('aria-pressed', 'false')
  await slides()
  await expect(app.getByText('Return the library book')).toBeVisible()
  expect((await where()).same).toBe(true)
  release()
  await expect(app.getByText('Pay the electricity bill')).toBeVisible()
  await expect.poll(at).toBe(true)
  await page.unrouteAll({ behavior: 'ignoreErrors' })

  // Later, its slide held part way; then Done.
  await tab('Later').click()
  await page.waitForFunction(
    () => {
      const slide = document
        .querySelector('[data-tab-indicator]')
        ?.getAnimations()
        .find((a) => a instanceof CSSTransition)
      if (!slide) return false
      slide.pause()
      slide.currentTime = 25
      return true
    },
    null,
    { polling: 'raf' },
  )
  const between = insets((await where()).clip)[3]
  const lefts = await app.getByRole('group', { name: 'Lists' }).getByRole('button').evaluateAll((buttons) =>
    buttons.map((button) => (button as HTMLElement).offsetLeft),
  )
  expect(between).toBeGreaterThan(lefts[1] + 2)
  expect(between).toBeLessThan(lefts[2] - 2)
  await page.evaluate(() => {
    const element = document.querySelector('[data-tab-indicator]')!
    new MutationObserver((_, observer) => {
      const turn = element.getAnimations().find((a) => a instanceof CSSTransition && a.playState === 'running') as CSSTransition | undefined
      ;(window as unknown as { turnFrom: string }).turnFrom = String((turn?.effect as KeyframeEffect | undefined)?.getKeyframes()[0]?.clipPath)
      observer.disconnect()
    }).observe(element, { attributes: true, attributeFilter: ['style'] })
  })
  await tab('Done').click()
  await expect.poll(() => page.evaluate(() => (window as unknown as { turnFrom?: string }).turnFrom)).toBeTruthy()
  const from = insets(await page.evaluate(() => (window as unknown as { turnFrom: string }).turnFrom))[3]
  // It turns from where it was, between the two, not from either tab.
  expect(Math.abs(from - between)).toBeLessThan(2)
  await expect(app.getByText('Water the plants')).toBeVisible()
  await expect.poll(at).toBe(true)
  expect((await where()).same).toBe(true)
  await expect(indicator).toHaveCount(1)
})

test("a new list's rows come in one after another; not as the island opens, nor rows already seen", async ({ page }) => {
  await openNewChat(page)
  // What each row of each list put in the island does as it comes.
  await page.evaluate(() => {
    const arrivals: { text: string; delay: number; frames: string }[][] = []
    ;(window as unknown as { arrivals: typeof arrivals }).arrivals = arrivals
    // A list drawn anew, or rows drawn into the list already there.
    new MutationObserver((records) => {
      const drawn = new Map<Element, Element[]>()
      for (const record of records) {
        for (const node of record.addedNodes) {
          if (!(node instanceof Element)) continue
          const parent = node.parentElement
          if (node.matches('li') && parent?.matches('.island ul') && !drawn.has(parent)) drawn.set(parent, [])
          if (node.matches('li') && parent?.matches('.island ul')) drawn.get(parent)!.push(node)
          for (const list of [node, ...node.querySelectorAll('ul')].filter((e) => e.matches('.island ul'))) {
            drawn.set(list, [...list.children])
          }
        }
      }
      for (const rows of drawn.values()) {
        arrivals.push(
          rows.map((li) => {
            const [move] = li.getAnimations()
            const timing = move?.effect?.getTiming()
            return {
              text: (li.textContent ?? '').slice(0, 24),
              delay: Number(timing?.delay ?? -1),
              frames: move ? (move.effect as KeyframeEffect).getKeyframes().map((f) => `${String(f.opacity)} ${String(f.transform)}`).join(' > ') : '',
            }
          }),
        )
      }
    }).observe(document.body, { childList: true, subtree: true })
  })
  const arrivals = () => page.evaluate(() => (window as unknown as { arrivals: { text: string; delay: number; frames: string }[][] }).arrivals)
  await openApp(page, 'Mail')
  await grown(page)
  const mail = island(page, 'Mail')
  // As the island opens, its app fades in with it: the rows themselves do not move.
  expect((await arrivals()).flat().every((row) => row.frames === '')).toBe(true)

  const before = (await arrivals()).length
  await mail.getByRole('button', { name: 'Unread', exact: true }).click()
  // The list on the screen may be drawn again while Unread is on its way: its rows were
  // seen already, and stay still.
  await expect.poll(async () => (await arrivals()).slice(before).some((list) => list.length > 8)).toBe(true)
  const pressed = (await arrivals()).slice(before)
  const unread = pressed.find((list) => list.length > 8)!
  expect(pressed.filter((list) => list !== unread).flat().every((row) => row.frames === '')).toBe(true)
  const shown = (await arrivals()).length
  const moving = unread.filter((row) => row.frames !== '')
  expect(moving).toHaveLength(8)
  expect(moving.map((row) => row.delay)).toEqual([0, 30, 60, 90, 120, 150, 180, 210])
  expect(moving[0].frames).toBe('0 translateY(0.375rem) > 1 none')

  // An email opened, then back: the list's rows were seen already, and stay still.
  await mail.getByRole('listitem').first().getByRole('button').click()
  await expect(mail.getByRole('heading', { level: 3 })).toBeVisible()
  await mail.getByRole('button', { name: 'Back to Unread' }).click()
  await expect.poll(async () => (await arrivals()).length).toBeGreaterThan(shown)
  expect((await arrivals()).slice(shown).flat().every((row) => row.frames === '')).toBe(true)
})

test("a batch's rows come in as the list loads more: the first eight of them, one after another; the rows already there stay still", async ({ page }) => {
  await openNewChat(page)
  await openApp(page, 'Mail')
  await grown(page)
  const mail = island(page, 'Mail')
  const search = mail.getByLabel('Search mail')
  await search.fill('subscribed')
  await search.press('Enter')
  const rows = page.locator('.island-scroll [data-row]')
  await expect(rows).toHaveCount(25)
  // The search's own rows have come in.
  await page.waitForFunction(() =>
    document
      .querySelector('.island-scroll ul')
      ?.getAnimations({ subtree: true })
      .every((animation) => animation.playState !== 'running'),
  )
  await page.evaluate(() => {
    const list = document.querySelector('.island-scroll ul')!
    const came: { n: number; delay: number; frames: string }[] = []
    ;(window as unknown as { came: typeof came }).came = came
    new MutationObserver((_, observer) => {
      if (list.children.length <= 25) return
      observer.disconnect()
      for (const li of list.children) {
        const move = li.getAnimations().find((a) => a.id === 'arrive')
        came.push({
          n: Number((li as HTMLElement).dataset.row),
          delay: Number(move?.effect?.getTiming().delay ?? -1),
          frames: move ? (move.effect as KeyframeEffect).getKeyframes().map((f) => `${String(f.opacity)} ${String(f.transform)}`).join(' > ') : '',
        })
      }
    }).observe(list, { childList: true })
  })
  await page.locator('.island-scroll').first().evaluate((box) => box.scrollTo({ top: box.scrollHeight }))
  await expect(rows).toHaveCount(50)
  const came = await page.evaluate(() => (window as unknown as { came: { n: number; delay: number; frames: string }[] }).came)
  const moving = came.filter((row) => row.frames !== '')
  expect(moving.map((row) => row.n)).toEqual([26, 27, 28, 29, 30, 31, 32, 33])
  expect(moving.map((row) => row.delay)).toEqual([0, 30, 60, 90, 120, 150, 180, 210])
  expect(moving[0].frames).toBe('0 translateY(0.375rem) > 1 none')
})

test('where motion is reduced: the tick and the strike are at once, a row leaving only fades, the day finished has its line alone, and nothing slides or rises', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await openReminders(page)
  await watchCheers(page)
  const app = island(page)

  // The tabs: the indicator moves at once; the new rows only fade in, together.
  await app.getByRole('button', { name: 'This week', exact: true }).click()
  await expect(app.getByText('Pay the electricity bill')).toBeVisible()
  const sliding = await page.locator('[data-tab-indicator]').evaluate((element) => element.getAnimations().length)
  expect(sliding).toBe(0)
  const arriving = await app.locator('li').evaluateAll((items) =>
    items.flatMap((li) =>
      li.getAnimations().map((a) => `${a.effect?.getTiming().delay}:${(a.effect as KeyframeEffect).getKeyframes().map((f) => String(f.transform ?? '-')).join()}`),
    ),
  )
  expect(arriving.length).toBeGreaterThan(0)
  for (const arrival of arriving) expect(arrival).toBe('0:-,-')
  await app.getByRole('button', { name: 'Today', exact: true }).click()
  await expect(tick(page, 'Return the library book')).toBeVisible()

  // A tick: drawn at once, no transition; the row leaving fades, and nothing closes up.
  await watchLeave(page, 'Return the library book', 'Call the dentist')
  await tick(page, 'Return the library book').click()
  const drawn = await row(page, 'Return the library book').evaluate(
    (li) => li.getAnimations({ subtree: true }).filter((a) => a instanceof CSSTransition).length,
  )
  expect(drawn).toBe(0)
  await expect.poll(async () => (await leaveSeen(page)).gone, { timeout: 5000 }).toBeGreaterThan(0)
  const seen = await leaveSeen(page)
  expect(seen.fade).toEqual(['opacity', 'opacity'])
  expect(seen.moves).toEqual([])

  // Today ticked empty: the line, and no cheer.
  await tick(page, 'Call the dentist').click()
  await tick(page, 'Submit the receipt').click()
  await expect(app.getByText('All done for today.')).toBeVisible()
  await page.waitForTimeout(300)
  expect(await cheers(page)).toEqual([])

  // A card answered: its receipt at once, nothing drawn.
  await restart(page)
  await openNewChat(page)
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  await grown(page)
  await say(page, 'Please delete reminder 2', "This can't be undone.")
  await pressInChat(page, 'Delete reminder')
  await expect(page.locator('main').getByText('Reminder deleted')).toBeVisible()
  await expect(page.locator('main section[role="group"]')).toHaveCount(0)
  const draw = await page.locator('[data-draw]').evaluate((element) => element.getAnimations().length)
  expect(draw).toBe(0)
})

/**
 * Holds a frame for a screenshot: waits for the animations under `selector` (those with the
 * id `id`, when given) to run, pauses each as soon as it is seen, and sets it `ms` from its
 * start. Called again, it moves the frames held there. Not the playback rate of DevTools:
 * changed while an animation runs, it can throw that animation far before its start, and a
 * clip's transition is drawn ahead of a slowed timeline.
 */
async function holdAt(page: Page, selector: string, ms: number, id = '') {
  await page.waitForFunction(
    ([where, at, name]) => {
      const held = [...document.querySelectorAll(where)]
        .flatMap((element) => element.getAnimations({ subtree: true }))
        .filter((a) => a.playState === 'running' || a.playState === 'paused')
        .filter((a) => a.effect?.getComputedTiming().endTime !== Infinity && (!name || a.id === name))
      for (const a of held) {
        a.pause()
        a.currentTime = at
      }
      return held.length > 0
    },
    [selector, ms, id] as const,
    { polling: 'raf' },
  )
}

/** Lets the frames held under `selector` play to their ends at once. */
async function letGo(page: Page, selector: string) {
  await page.evaluate((where) => {
    for (const element of document.querySelectorAll(where)) {
      for (const a of element.getAnimations({ subtree: true })) if (a.playState === 'paused') a.finish()
    }
  }, selector)
}

test('screenshots: the tick drawing, a row leaving, the finished day, a card settling and the tab indicator mid-slide, at 640, light', async ({ page }) => {
  test.setTimeout(120_000)
  await page.setViewportSize({ width: 640, height: 820 })
  const shot = async (name: string) => {
    const box = (await page.locator('.island').boundingBox())!
    await page.screenshot({
      path: join(screens(), `${name}.png`),
      clip: { x: box.x, y: box.y, width: box.width, height: Math.min(box.height, 420) },
    })
  }

  await openReminders(page)
  // The tick drawing, its answer held: four frames over its 180ms, the early ones close
  // together, as its ease-out does most of the drawing early.
  let release = () => {}
  const held = new Promise<void>((resolve) => (release = resolve))
  await page.route(ACT, async (route) => {
    await held
    await route.continue()
  })
  await tick(page, 'Submit the receipt').click()
  for (const [index, ms] of [0, 12, 30, 180].entries()) {
    await holdAt(page, '.island li', ms)
    await shot(`tick-${index + 1}-${ms}ms`)
  }
  await letGo(page, '.island li')
  release()
  await expect(island(page).locator('li')).toHaveCount(2)
  await page.unrouteAll({ behavior: 'ignoreErrors' })

  // A row leaving: held, ticked, the number under it changed; half faded; the row under it
  // halfway up; settled.
  await tick(page, 'Return the library book').click()
  await expect(row(page, 'Return the library book')).toHaveAttribute('aria-hidden', 'true')
  await page.waitForTimeout(300)
  await shot('leaving-1-held')
  await holdAt(page, '.island li', 70, 'leave')
  await shot('leaving-2-fading')
  await letGo(page, '.island li')
  await holdAt(page, '.island li', 100, 'close-up')
  await shot('leaving-3-closing-up')
  await letGo(page, '.island li')
  await expect(island(page).locator('li')).toHaveCount(1)
  await shot('leaving-4-settled')

  // The finished day: the last row held; the line rising as Splash's eyes come over the
  // title; squinting, the droplets out; the title back and the line there.
  await tick(page, 'Call the dentist').click()
  await page.waitForTimeout(300)
  await shot('finished-1-last-row')
  await holdAt(page, '.island-wrap[data-cheer]', 70)
  await shot('finished-2-eyes-come')
  await holdAt(page, '.island-wrap[data-cheer]', 250)
  await shot('finished-3-squint')
  await letGo(page, '.island-wrap')
  await expect(page.locator('.island-wrap')).not.toHaveAttribute('data-cheer')
  await shot('finished-4-done')

  // The tab indicator, 25ms into its 200ms slide to Done (its ease-out halfway there).
  await island(page).getByRole('button', { name: 'Done', exact: true }).click()
  await holdAt(page, '[data-tab-indicator]', 25)
  await holdAt(page, '.island', 25)
  await shot('tabs-mid-slide')
  await letGo(page, '.island')

  // A card settling into its receipt, in a chat with more above it: the card; 40ms into
  // closing up, its receipt's tick drawing; the receipt.
  await restart(page)
  await openNewChat(page)
  await say(page, 'Show me my latest email', 'Here are your 5 latest emails.')
  await say(page, 'What are my reminders today?', 'You have 3 reminders today.')
  // The number said next is a row in sight: the island has opened on its list.
  await grown(page)
  await say(page, 'Please delete reminder 2', "This can't be undone.")
  await page.getByLabel('Message Splash').blur()
  const card = page.locator('main section[role="group"]')
  const cardShot = async (name: string) => {
    const box = (await card.or(page.locator('[data-receipt]')).first().boundingBox())!
    await page.screenshot({
      path: join(screens(), `${name}.png`),
      clip: { x: 0, y: Math.max(box.y - 120, 0), width: 640, height: 820 - Math.max(box.y - 120, 0) },
    })
  }
  await cardShot('card-1-asked')
  await pressInChat(page, 'Delete reminder')
  const settling = 'main div:has(> [data-receipt])'
  await holdAt(page, settling, 40)
  await cardShot('card-2-closing-up')
  await letGo(page, settling)
  await expect(card).toHaveCount(0)
  await cardShot('card-3-receipt')
})

const screens = () => join(test.info().project.testDir, '..', 'test-results', 'apps-island-grey', 'reward')
