import { join } from 'node:path'
import type { Locator, Page, Request } from '@playwright/test'
import { expect, SETTINGS_AT_START, test, VOICE_ON, VOICE_READY, voiceOn } from './fixtures'

// The Settings dialog and its sections against the stand-in backend (mock/server.mjs:
// three models, one that can not use tools, a switch busy while a turn runs; spoken replies
// and the voice kept, a sample line spoken; voice not installed, pictures installed and on;
// Gmail connected, Google Calendar signed out, Google Drive not set up, Google Contacts
// connected with less than it asks for). The stand-in keeps
// what is chosen across tests, so none assumes which model answers, and each test that
// changes a setting, a switch or a connection puts it back.

const SPARK = 'maternion/spark-x2.6:4b'
const QWEN = 'qwen3.5:9b-q4_K_M'
const GEMMA = 'gemma3:12b'
/** Each model by the name it is shown by, the stand-in's `label`. */
const LABELS: Record<string, string> = { [SPARK]: 'Spark', [QWEN]: 'Qwen 3.5', [GEMMA]: 'Gemma 3' }
const SECTIONS = ['General', 'Today', 'Voice', 'Pictures', 'Connections', 'Storage', 'About'] as const
type Section = (typeof SECTIONS)[number]

const settingsButton = (page: Page) =>
  page.getByRole('navigation', { name: 'Conversations' }).getByRole('button', { name: 'Settings' })

const dialog = (page: Page) => page.getByRole('dialog', { name: 'Settings' })
const sectionList = (page: Page) =>
  dialog(page).getByRole('navigation', { name: 'Settings sections' })
const section = (page: Page, name: Section) =>
  dialog(page).getByRole('region', { name, exact: true })

const row = (page: Page, model: string) =>
  section(page, 'General').locator('label', { hasText: LABELS[model] })

/** Opens Settings from the docked panel, then `name` from the section list. */
async function open(page: Page, name: Section) {
  await settingsButton(page).click()
  await sectionList(page).getByRole('button', { name, exact: true }).click()
  await expect(section(page, name)).toBeVisible()
}

/** Opens the Model section and waits for the models. */
async function openModels(page: Page) {
  await open(page, 'General')
  await expect(section(page, 'General').getByRole('radio')).toHaveCount(3)
}

/** The model that answers, as the dialog selects it once nothing is loading. */
async function current(page: Page): Promise<string> {
  await expect(dialog(page).getByText('Loading…')).toHaveCount(0, {
    timeout: 10_000,
  })
  for (const model of Object.keys(LABELS)) {
    const checked = await row(page, model).getByRole('radio').getAttribute('aria-checked')
    if (checked === 'true') return model
  }
  throw new Error('no model is selected')
}

/** The setting `name`'s button in `where`, which shows its choice and opens its menu. */
const setting = (page: Page, where: Section, name: string) =>
  section(page, where).getByRole('button', { name: new RegExp(`^${name} `) })

/** Picks `choice` from the menu of the setting `name` in `where`, by pointer. */
async function choose(page: Page, where: Section, name: string, choice: string) {
  await setting(page, where, name).click()
  await page
    .getByRole('menu', { name })
    .getByRole('menuitemradio', { name: choice, exact: true })
    .click()
  await expect(page.getByRole('menu', { name })).toHaveCount(0)
  await expect(setting(page, where, name)).toHaveAccessibleName(`${name} ${choice}`)
}

/**
 * The box `locator` may draw in: that of the nearest box around it that clips what it
 * holds (one that scrolls), within its scroll bar.
 */
function clipOf(locator: Locator) {
  return locator.evaluate((element) => {
    let box = element.parentElement
    while (box && getComputedStyle(box).overflowY === 'visible') box = box.parentElement
    if (!box) throw new Error('nothing clips it')
    // Preserve both fractional edges. clientWidth rounds to a whole pixel,
    // so use it only to measure the inset from borders and the scrollbar.
    const { left, right } = box.getBoundingClientRect()
    const rightInset = box.offsetWidth - box.clientWidth - box.clientLeft
    return { left: left + box.clientLeft, right: right - rightInset }
  })
}

/** Picks `model` and waits for it to be loaded and selected. */
async function switchTo(page: Page, model: string) {
  await row(page, model).click()
  await expect(row(page, model).getByText('Loading…')).toBeVisible()
  await expect(row(page, model).getByText('Loading…')).toHaveCount(0, {
    timeout: 10_000,
  })
  await expect(row(page, model).getByRole('radio')).toHaveAttribute('aria-checked', 'true')
}

/** Waits until the dialog's own fades are over and the fonts are in, for a screenshot. */
async function settled(page: Page) {
  await page.evaluate(async () => {
    await document.fonts.ready
    const fades = document
      .getAnimations()
      .filter((animation) => animation.effect?.getComputedTiming().iterations !== Infinity)
    await Promise.all(fades.map((animation) => animation.finished.catch(() => {})))
  })
}

const isMessage = (request: Request) =>
  request.method() === 'POST' && /\/v0\/threads\/[^/]+\/messages$/.test(request.url())

/** The switch of the feature `name`, in its own section, named by its row. */
const switchName = (name: 'Voice' | 'Pictures') => name === 'Voice' ? 'Voice chat' : 'Picture tools'
const switchOf = (page: Page, name: 'Voice' | 'Pictures') =>
  section(page, name).getByRole('switch', { name: switchName(name), exact: true })

/** Where voice is, as `/v0/features` gives it. */
type VoiceAt = 'off' | 'loading' | 'ready' | 'away' | 'failed'

/** `/v0/voice` while voice is not ready: it lists what it speaks in, and does neither. */
const voiceAt = (state: VoiceAt) =>
  state === 'ready' ? VOICE_ON : { ...VOICE_ON, listen: false, speak: false, state }

/** `/v0/features` with voice installed and at `state` (on unless off); pictures on. */
const featuresAt = (state: VoiceAt) => ({
  ...VOICE_READY,
  voice: { installed: true, on: state !== 'off', state },
})

/** Stands in a backend whose voice is installed and at `state`. */
async function voiceStandsAt(page: Page, state: VoiceAt) {
  await page.route('**/v0/voice', (route) => route.fulfill({ json: voiceAt(state) }))
  await page.route('**/v0/features', (route) => route.fulfill({ json: featuresAt(state) }))
}

/** Puts the stand-in's pictures back on. */
async function picturesBackOn(page: Page) {
  const res = await page.request.put('/v0/features/pictures', { data: { on: true } })
  expect(res.status()).toBe(200)
}

test.describe('at 1440 wide', () => {
  test.use({ viewport: { width: 1440, height: 900 } })

  test('Settings opens on General, with the sections listed in order', async ({ page }) => {
    await page.goto('/')
    await settingsButton(page).click()
    await expect(dialog(page).getByRole('heading', { name: 'Settings' })).toBeVisible()
    await expect(sectionList(page).getByRole('button')).toHaveText([...SECTIONS])
    await expect(sectionList(page).getByRole('button', { name: 'General' })).toHaveAttribute(
      'aria-current',
      'true',
    )
    await expect(section(page, 'General')).toBeVisible()
    await expect(setting(page, 'General', 'Theme')).toBeVisible()
    for (const other of SECTIONS.slice(1)) await expect(section(page, other)).toBeHidden()
  })

  test('each section is reached by pointer, and by keyboard from the section list', async ({
    page,
  }) => {
    await page.goto('/')
    await settingsButton(page).click()
    for (const name of SECTIONS) {
      await sectionList(page).getByRole('button', { name, exact: true }).click()
      await expect(section(page, name).getByRole('heading', { name, exact: true })).toBeVisible()
      for (const other of SECTIONS.filter((s) => s !== name))
        await expect(section(page, other)).toBeHidden()
    }
    await sectionList(page).getByRole('button', { name: 'General' }).focus()
    for (const name of SECTIONS.slice(1)) {
      await page.keyboard.press('Tab')
      await expect(sectionList(page).getByRole('button', { name, exact: true })).toBeFocused()
      await page.keyboard.press('Enter')
      await expect(section(page, name)).toBeVisible()
      await expect(sectionList(page).getByRole('button', { name, exact: true })).toHaveAttribute(
        'aria-current',
        'true',
      )
    }
  })

  test('Model lists the models, one that can not use tools off', async ({ page }) => {
    await page.goto('/')
    await openModels(page)
    await expect(
      dialog(page).getByText('Used for chat and saved memories.'),
    ).toBeVisible()
    // Model identifiers remain discoverable on hover.
    for (const [model, details] of [
      [SPARK, '4.4B · 3.5 GB'],
      [QWEN, '9.7B · 6.6 GB'],
      [GEMMA, '12.2B · 8.1 GB · Tools unavailable'],
    ]) {
      const lines = row(page, model).locator('span.text-row, span.text-meta')
      await expect(lines).toHaveText([LABELS[model], details])
      await expect(lines.first()).toHaveAttribute('title', model)
      await expect(row(page, model).getByRole('radio')).toHaveAccessibleName(
        `${LABELS[model]} ${details}`,
      )
    }
    await expect(row(page, GEMMA).getByRole('radio')).toHaveAttribute('aria-disabled', 'true')
    await expect(row(page, SPARK).getByRole('radio')).toBeEnabled()

    const before = await current(page)
    await row(page, GEMMA).click({ force: true })
    await expect(row(page, GEMMA).getByRole('radio')).toHaveAttribute('aria-checked', 'false')
    await expect(row(page, before).getByRole('radio')).toHaveAttribute('aria-checked', 'true')
    await expect(dialog(page).getByRole('alert')).toHaveCount(0)
  })

  test('picking a model loads it, then it is the selected row, also after reopening', async ({
    page,
  }) => {
    await page.goto('/')
    await openModels(page)
    const other = (await current(page)) === SPARK ? QWEN : SPARK
    await switchTo(page, other)
    await page.keyboard.press('Escape')
    await openModels(page)
    await expect(row(page, other).getByRole('radio')).toHaveAttribute('aria-checked', 'true')
    if (other !== SPARK) await switchTo(page, SPARK) // the stand-in as it starts, for the next tests
  })

  test('while an answer is written, a pick is refused and the selection returns', async ({
    page,
  }) => {
    await page.goto('/')
    const field = page.getByLabel('Message Splash')
    await field.fill(`Tell me something slow ${Date.now()}`)
    await field.press('Enter')
    await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()

    await openModels(page)
    const before = await current(page)
    const other = before === SPARK ? QWEN : SPARK
    await row(page, other).click()
    await expect(dialog(page).getByRole('alert')).toHaveText(
      'Finish or stop the current reply before switching models.',
    )
    await expect(row(page, before).getByRole('radio')).toHaveAttribute('aria-checked', 'true')
    await expect(row(page, other).getByRole('radio')).toHaveAttribute('aria-checked', 'false')

    await page.keyboard.press('Escape')
    await page.getByRole('button', { name: 'Stop' }).click()
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
  })

  test('Escape closes Settings and hands focus back to its button', async ({ page }) => {
    await page.goto('/')
    await settingsButton(page).click()
    await expect(dialog(page)).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(dialog(page)).toHaveCount(0)
    await expect(settingsButton(page)).toBeFocused()
  })

  test('the theme is Light, Dark or Match the Mac, applied at once and kept over a reload', async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme: 'light' })
    await page.goto('/')
    const html = page.locator('html')
    const theme = () => setting(page, 'General', 'Theme')
    const stored = () => page.evaluate(() => localStorage.getItem('splash-theme'))
    await open(page, 'General')
    // Nothing chosen yet: the page follows the Mac.
    await expect(theme()).toHaveAccessibleName('Theme Match the Mac')
    await theme().click()
    const menu = page.getByRole('menu', { name: 'Theme' })
    await expect(menu.getByRole('menuitemradio')).toHaveText(['Light', 'Dark', 'Match the Mac'])
    await expect(menu.getByRole('menuitemradio', { name: 'Match the Mac' })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    await menu.getByRole('menuitemradio', { name: 'Dark' }).click()
    await expect(menu).toHaveCount(0)
    await expect(theme()).toHaveAccessibleName('Theme Dark')
    await expect(html).toHaveAttribute('data-theme', 'dark')
    expect(await stored()).toBe('dark')
    await page.reload()
    await expect(html).toHaveAttribute('data-theme', 'dark')
    await open(page, 'General')
    await expect(theme()).toHaveAccessibleName('Theme Dark')

    // By keyboard; Escape in the menu closes the menu, not Settings.
    await theme().focus()
    await page.keyboard.press('Enter')
    await expect(menu.getByRole('menuitemradio', { name: 'Light' })).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(menu).toHaveCount(0)
    await expect(dialog(page)).toBeVisible()
    await expect(theme()).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(menu.getByRole('menuitemradio', { name: 'Light' })).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(theme()).toHaveAccessibleName('Theme Light')
    await expect(html).toHaveAttribute('data-theme', 'light')
    await page.emulateMedia({ colorScheme: 'dark' })
    await expect(html).toHaveAttribute('data-theme', 'light') // a choice is not moved by the Mac
    await page.reload()
    await expect(html).toHaveAttribute('data-theme', 'light')

    await open(page, 'General')
    await choose(page, 'General', 'Theme', 'Match the Mac')
    await expect(html).toHaveAttribute('data-theme', 'dark')
    expect(await stored()).toBeNull()
    await page.emulateMedia({ colorScheme: 'light' })
    await expect(html).toHaveAttribute('data-theme', 'light')
    await page.reload()
    await expect(html).toHaveAttribute('data-theme', 'light')
    await page.emulateMedia({ colorScheme: 'dark' })
    await expect(html).toHaveAttribute('data-theme', 'dark')
    await open(page, 'General')
    await expect(theme()).toHaveAccessibleName('Theme Match the Mac')
  })

  test('where voice is not set up, its switch is off and can not be pressed, and no voice rows show', async ({
    page,
  }) => {
    const puts: string[] = []
    page.on('request', (request) => {
      if (request.method() === 'PUT' && request.url().includes('/v0/features/')) puts.push(request.url())
    })
    await page.goto('/')
    await open(page, 'Voice')
    const voice = section(page, 'Voice')
    await expect(voice.getByRole('heading', { name: 'Voice' })).toBeVisible()
    await expect(switchOf(page, 'Voice')).toHaveAttribute('aria-checked', 'false')
    await expect(switchOf(page, 'Voice')).toHaveAttribute('aria-disabled', 'true')
    await expect(switchOf(page, 'Voice')).toHaveAccessibleDescription('Not set up on this Mac.')
    await expect(voice.getByText('Not set up on this Mac.')).toBeVisible()
    await switchOf(page, 'Voice').click({ force: true })
    await expect(switchOf(page, 'Voice')).toHaveAttribute('aria-checked', 'false')
    await expect(voice.getByRole('button')).toHaveCount(0)
    await expect(voice.getByText('Microphone', { exact: true })).toHaveCount(0)
    await expect(voice.getByRole('alert')).toHaveCount(0)
    expect(puts).toEqual([])
  })

  test('the Voice switch shows where voice is: off, loading, ready, away, failed', async ({
    page,
  }) => {
    const voice = section(page, 'Voice')
    const rows = voice.locator('[inert]')
    const speaking = voice.getByRole('button', { name: /^Spoken replies / })
    for (const state of ['off', 'loading', 'ready', 'away', 'failed'] as const) {
      await page.unrouteAll()
      await voiceStandsAt(page, state)
      await page.goto('/')
      await open(page, 'Voice')
      const toggle = switchOf(page, 'Voice')
      await expect(toggle, state).toHaveAttribute('aria-checked', state === 'off' ? 'false' : 'true')
      await expect(toggle, state).not.toHaveAttribute('aria-disabled', 'true')
      const line = {
        off: 'Tap the mic for hands-free, or hold for one message. Speech stays on this Mac.',
        loading: 'Loading…',
        ready: 'Tap the mic for hands-free, or hold for one message. Speech stays on this Mac.',
        away: 'Paused while creating video',
        failed: 'Tap the mic for hands-free, or hold for one message. Speech stays on this Mac.',
      }[state]
      await expect(toggle, state).toHaveAccessibleDescription(line)
      if (state === 'off' || state === 'failed') {
        await expect(voice.getByText('Spoken replies'), state).toHaveCount(0)
        await expect(voice.getByText('Microphone', { exact: true }), state).toHaveCount(0)
      }
      if (state === 'failed') {
        await expect(voice.getByRole('alert')).toHaveText(
          "Voice couldn't start. Switch it off and on to try again.",
        )
      } else {
        await expect(voice.getByRole('alert'), state).toHaveCount(0)
      }
      if (state === 'ready') {
        await expect(speaking).toBeVisible()
        await expect(voice.getByText('Microphone', { exact: true })).toBeVisible()
        await expect(rows).toHaveCount(0)
      }
      if (state === 'loading' || state === 'away') {
        // The rows of the spoken answers, dimmed and out of reach; no microphone.
        await expect(rows, state).toHaveCount(1)
        await expect(rows.getByText('Spoken replies'), state).toBeVisible()
        await expect(rows, state).toHaveCSS('opacity', '0.45')
        await expect(voice.getByText('Microphone', { exact: true }), state).toHaveCount(0)
        // Out of reach: the keyboard goes past them.
        await toggle.focus()
        await page.keyboard.press('Tab')
        expect(await page.evaluate(() => document.activeElement?.closest('[inert]') ?? null), state).toBeNull()
      }
      if (state === 'loading') {
        const dot = voice.locator('.animate-breathe')
        await expect(dot).toBeVisible()
        await expect(dot).toHaveCSS('animation-duration', '1.6s')
      }
    }
  })

  test('switched on, voice loads with Settings closed too; then the microphone and the rows come, and the reads stop', async ({
    page,
  }) => {
    let state: VoiceAt = 'off'
    let reads = 0
    let loadingReads = 0
    await page.route('**/v0/voice', (route) => route.fulfill({ json: voiceAt(state) }))
    await page.route('**/v0/features', (route) => {
      reads += 1
      if (state === 'loading' && (loadingReads += 1) >= 3) state = 'ready'
      return route.fulfill({ json: featuresAt(state) })
    })
    const sent: unknown[] = []
    await page.route('**/v0/features/voice', (route) => {
      sent.push(route.request().postDataJSON())
      state = 'loading'
      return route.fulfill({ json: featuresAt('loading') })
    })
    await page.goto('/')
    await expect(page.getByRole('button', { name: /^Hold to talk/ })).toHaveCount(0)
    await open(page, 'Voice')
    await switchOf(page, 'Voice').click()
    await expect(switchOf(page, 'Voice')).toHaveAttribute('aria-checked', 'true')
    await expect(section(page, 'Voice').getByText('Loading…')).toBeVisible()
    expect(sent).toEqual([{ on: true }])

    await page.keyboard.press('Escape')
    await expect(dialog(page)).toHaveCount(0)
    await expect(page.getByRole('button', { name: /^Hold to talk/ })).toBeVisible({ timeout: 10_000 })
    const settledReads = reads
    await page.waitForTimeout(2500)
    expect(reads, 'reads after voice is ready').toBe(settledReads)

    await open(page, 'Voice')
    await expect(section(page, 'Voice').getByRole('button', { name: /^Spoken replies / })).toBeVisible()
    await expect(section(page, 'Voice').getByText('Microphone', { exact: true })).toBeVisible()
  })

  test('switched off, voice goes from Settings and from the message box', async ({ page }) => {
    let state: VoiceAt = 'ready'
    await page.route('**/v0/voice', (route) => route.fulfill({ json: voiceAt(state) }))
    await page.route('**/v0/features', (route) => route.fulfill({ json: featuresAt(state) }))
    await page.route('**/v0/features/voice', (route) => {
      state = route.request().postDataJSON().on ? 'loading' : 'off'
      return route.fulfill({ json: featuresAt(state) })
    })
    await page.goto('/')
    await expect(page.getByRole('button', { name: /^Hold to talk/ })).toBeVisible()
    await open(page, 'Voice')
    await switchOf(page, 'Voice').click()
    await expect(switchOf(page, 'Voice')).toHaveAttribute('aria-checked', 'false')
    await expect(section(page, 'Voice').getByText('Spoken replies')).toHaveCount(0)
    await page.keyboard.press('Escape')
    await expect(page.getByRole('button', { name: /^Hold to talk/ })).toHaveCount(0)
  })

  test('Pictures has its own switch, kept by the backend, and About follows it', async ({ page }) => {
    const sent: unknown[] = []
    page.on('request', (request) => {
      if (request.method() === 'PUT' && request.url().endsWith('/v0/features/pictures'))
        sent.push(request.postDataJSON())
    })
    try {
      await page.goto('/')
      await open(page, 'Pictures')
      const pictures = section(page, 'Pictures')
      await expect(pictures.getByRole('heading', { name: 'Pictures' })).toBeVisible()
      await expect(switchOf(page, 'Pictures')).toHaveAttribute('aria-checked', 'true')
      await expect(switchOf(page, 'Pictures')).toHaveAccessibleDescription(
        'Create and edit pictures on this Mac.',
      )
      await switchOf(page, 'Pictures').click()
      await expect(switchOf(page, 'Pictures')).toHaveAttribute('aria-checked', 'false')
      await expect.poll(() => sent).toEqual([{ on: false }])
      await expect(pictures.getByRole('alert')).toHaveCount(0)
      await sectionList(page).getByRole('button', { name: 'About', exact: true }).click()
      await expect(section(page, 'About').locator('dd').nth(2)).toHaveText('Off')

      await page.reload()
      await open(page, 'Pictures')
      await expect(switchOf(page, 'Pictures')).toHaveAttribute('aria-checked', 'false')
      // By keyboard: Space turns it back on.
      await switchOf(page, 'Pictures').focus()
      await page.keyboard.press('Space')
      await expect(switchOf(page, 'Pictures')).toHaveAttribute('aria-checked', 'true')
      await expect.poll(() => sent).toEqual([{ on: false }, { on: true }])
      await sectionList(page).getByRole('button', { name: 'About', exact: true }).click()
      await expect(section(page, 'About').locator('dd').nth(2)).toHaveText('On')
    } finally {
      await picturesBackOn(page)
    }
  })

  test('Pictures saves the generation preference and hides it on edit-only setups', async ({ page }) => {
    let generation = true
    let quality = 'normal'
    await page.route('**/v0/features', route => route.fulfill({ json: {
      voice: { installed: false, on: false, state: 'off' },
      pictures: { installed: true, on: true, generation, editing: true },
    } }))
    await page.route('**/v0/settings', route => {
      if (route.request().method() === 'PUT') quality = route.request().postDataJSON().picture_quality
      return route.fulfill({ json: { ...SETTINGS_AT_START, ...(generation && { picture_quality: quality }) } })
    })
    await page.goto('/')
    await open(page, 'Pictures')
    await expect(setting(page, 'Pictures', 'Generation quality')).toHaveAccessibleName('Generation quality Normal')
    await choose(page, 'Pictures', 'Generation quality', 'Quick')
    await expect.poll(() => quality).toBe('quick')
    await page.reload()
    await open(page, 'Pictures')
    await expect(setting(page, 'Pictures', 'Generation quality')).toHaveAccessibleName('Generation quality Quick')
    generation = false
    await page.reload()
    await open(page, 'Pictures')
    await expect(switchOf(page, 'Pictures')).toHaveAccessibleDescription(/Edit existing pictures/)
    await expect(setting(page, 'Pictures', 'Generation quality')).toHaveCount(0)
  })

  test('Pictures describes the installed editing capability', async ({ page }) => {
    await page.route('**/v0/features', route => route.fulfill({ json: {
      voice: { installed: false, on: false, state: 'off' },
      pictures: { installed: true, on: true, editing: false },
    } }))
    await page.goto('/')
    await open(page, 'Pictures')
    await expect(section(page, 'Pictures')).toContainText('Only basic edits')
  })

  test('where pictures are not set up, their switch is off and can not be pressed', async ({ page }) => {
    await page.route('**/v0/features', (route) =>
      route.fulfill({
        json: {
          voice: { installed: false, on: false, state: 'off' },
          pictures: { installed: false, on: false },
        },
      }),
    )
    await page.goto('/')
    await open(page, 'Pictures')
    await expect(switchOf(page, 'Pictures')).toHaveAttribute('aria-checked', 'false')
    await expect(switchOf(page, 'Pictures')).toHaveAttribute('aria-disabled', 'true')
    await expect(switchOf(page, 'Pictures')).toHaveCSS('opacity', '0.45')
    await expect(switchOf(page, 'Pictures')).toHaveAccessibleDescription('Not set up on this Mac.')
    await sectionList(page).getByRole('button', { name: 'About', exact: true }).click()
    await expect(section(page, 'About').locator('dd').nth(2)).toHaveText('Not set up')
  })

  test('while an answer is written, a switch steps back with a line; it clears on the next change', async ({
    page,
  }) => {
    try {
      await page.goto('/')
      const field = page.getByLabel('Message Splash')
      await field.fill(`Tell me something slow ${Date.now()}`)
      await field.press('Enter')
      await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible()

      await open(page, 'Pictures')
      const pictures = section(page, 'Pictures')
      await switchOf(page, 'Pictures').click()
      await expect(pictures.getByRole('alert')).toHaveText('Splash is answering. Try again in a moment.')
      await expect(switchOf(page, 'Pictures')).toHaveAttribute('aria-checked', 'true')

      await page.keyboard.press('Escape')
      await page.getByRole('button', { name: 'Stop' }).click()
      await expect(page.getByRole('button', { name: 'Send' })).toBeVisible()
      await open(page, 'Pictures')
      await switchOf(page, 'Pictures').click()
      await expect(switchOf(page, 'Pictures')).toHaveAttribute('aria-checked', 'false')
      await expect(pictures.getByRole('alert')).toHaveCount(0)
    } finally {
      await picturesBackOn(page)
    }
  })

  test("a switch the backend did not take steps back with Couldn't save that.", async ({ page }) => {
    await page.route('**/v0/features/pictures', (route) =>
      route.fulfill({ status: 500, json: { error: 'internal' } }),
    )
    await page.goto('/')
    await open(page, 'Pictures')
    await switchOf(page, 'Pictures').click()
    await expect(section(page, 'Pictures').getByRole('alert')).toHaveText("Couldn't save that.")
    await expect(switchOf(page, 'Pictures')).toHaveAttribute('aria-checked', 'true')
  })

  test('with voice, spoken replies and the microphone are shown; the choice is kept', async ({
    page,
  }) => {
    await voiceOn(page)
    await page.goto('/')
    await open(page, 'Voice')
    const voice = section(page, 'Voice')
    const replies = setting(page, 'Voice', 'Spoken replies')
    await expect(replies).toHaveAccessibleName('Spoken replies When I speak')
    await expect(voice.getByText('Microphone', { exact: true })).toBeVisible()
    await expect(voice.getByText('Hold the mic to allow access.')).toBeVisible()

    await replies.click()
    const menu = page.getByRole('menu', { name: 'Spoken replies' })
    await expect(menu.getByRole('menuitemradio')).toHaveText(['When I speak', 'Always', 'Never'])
    await expect(menu.getByRole('menuitemradio', { name: 'When I speak' })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    const saved = page.waitForRequest(
      (request) => request.method() === 'PUT' && request.url().endsWith('/v0/settings'),
    )
    await menu.getByRole('menuitemradio', { name: 'Never' }).click()
    expect((await saved).postDataJSON()).toEqual({ spoken_replies: 'never' })
    await expect(replies).toHaveAccessibleName('Spoken replies Never')
    await page.reload()
    await open(page, 'Voice')
    await expect(replies).toHaveAccessibleName('Spoken replies Never')
    await choose(page, 'Voice', 'Spoken replies', 'When I speak')
  })

  test('a typed message asks for its answer to be spoken only under Always', async ({ page }) => {
    await voiceOn(page)
    try {
      for (const [choice, speak] of [
        ['Always', true],
        ['When I speak', undefined],
        ['Never', undefined],
      ] as const) {
        await page.goto('/')
        await open(page, 'Voice')
        await choose(page, 'Voice', 'Spoken replies', choice)
        await page.keyboard.press('Escape')
        const field = page.getByLabel('Message Splash')
        await field.fill(`A short one ${Date.now()}`)
        const sent = page.waitForRequest(isMessage)
        await field.press('Enter')
        expect((await sent).postDataJSON().speak, choice).toBe(speak)
        await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({
          timeout: 15_000,
        })
      }
    } finally {
      await page.request.put('/v0/settings', {
        data: { spoken_replies: 'spoken' },
      })
    }
  })

  test('a voice, style and pace are picked from small menus, saved, and heard at once', async ({
    page,
  }) => {
    await voiceOn(page)
    const saved: unknown[] = []
    const previews: string[] = []
    page.on('request', (request) => {
      if (request.method() === 'PUT' && request.url().endsWith('/v0/settings'))
        saved.push(request.postDataJSON())
      if (request.method() === 'POST' && request.url().endsWith('/v0/voice/preview'))
        previews.push(request.headers().accept)
    })
    const voice = section(page, 'Voice')
    const hear = voice.getByRole('button', { name: 'Hear it' })
    const stop = voice.getByRole('button', { name: 'Stop' })
    try {
      await page.goto('/')
      await open(page, 'Voice')
      await expect(voice.getByRole('button', { name: 'Voice Nina' })).toBeVisible()
      await expect(voice.getByRole('button', { name: 'Style Warm' })).toBeVisible()
      await expect(voice.getByRole('button', { name: 'Pace Normal' })).toBeVisible()
      await settled(page) // the dialog has grown in
      const idle = (await hear.boundingBox())!

      // A voice, by pointer: saved, then its sample plays; Stop while it does, no shift.
      await voice.getByRole('button', { name: 'Voice Nina' }).click()
      const menu = page.getByRole('menu', { name: 'Voice' })
      await expect(menu.getByRole('menuitemradio')).toHaveText(VOICE_ON.voices.map((v) => v.label))
      await expect(menu.getByRole('menuitemradio', { name: 'Nina' })).toHaveAttribute('aria-checked', 'true')
      await menu.getByRole('menuitemradio', { name: 'Leo' }).click()
      await expect(menu).toHaveCount(0)
      await expect(voice.getByRole('button', { name: 'Voice Leo' })).toBeVisible()
      await expect(stop).toBeVisible()
      expect(saved).toEqual([{ voice: 'leo' }])
      await expect.poll(() => previews).toEqual(['text/event-stream'])
      await settled(page) // the menu has gone
      const playing = (await stop.boundingBox())!
      expect([playing.x, playing.y, playing.width, playing.height]).toEqual([
        idle.x,
        idle.y,
        idle.width,
        idle.height,
      ])
      await expect(hear).toBeVisible({ timeout: 10_000 }) // the sample is over

      // A style, by keyboard; Escape in a menu closes the menu, not Settings.
      await voice.getByRole('button', { name: 'Style Warm' }).focus()
      await page.keyboard.press('Enter')
      const styles = page.getByRole('menu', { name: 'Style' })
      await expect(styles.getByRole('menuitemradio')).toHaveCount(12)
      await expect(styles.getByRole('menuitemradio', { name: 'Whispering' })).toBeVisible()
      await page.keyboard.press('Escape')
      await expect(styles).toHaveCount(0)
      await expect(dialog(page)).toBeVisible()
      await expect(voice.getByRole('button', { name: 'Style Warm' })).toBeFocused()
      await page.keyboard.press('Enter')
      await expect(styles.getByRole('menuitemradio', { name: 'Warm' })).toBeFocused()
      await page.keyboard.press('ArrowDown')
      await page.keyboard.press('Enter')
      await expect(voice.getByRole('button', { name: 'Style Cheerful' })).toBeVisible()
      await expect.poll(() => saved.at(-1)).toEqual({ voice_style: 'cheerful' })

      // The pace: Faster, then back to Normal, which is the voice's own (null).
      await voice.getByRole('button', { name: 'Pace Normal' }).click()
      await expect(page.getByRole('menu', { name: 'Pace' }).getByRole('menuitemradio')).toHaveText([
        'Slower',
        'Normal',
        'Faster',
      ])
      await page.getByRole('menuitemradio', { name: 'Faster' }).click()
      await expect(voice.getByRole('button', { name: 'Pace Faster' })).toBeVisible()
      await expect.poll(() => saved.at(-1)).toEqual({ voice_pace: 'fast' })
      await voice.getByRole('button', { name: 'Pace Faster' }).click()
      await page.getByRole('menuitemradio', { name: 'Normal' }).click()
      await expect.poll(() => saved.at(-1)).toEqual({ voice_pace: null })
      await expect.poll(() => previews.length).toBe(4) // one sample for each choice saved

      // Hear it plays the sample again; Stop ends it.
      await stop.click()
      await expect(hear).toBeVisible()
      await hear.click()
      await expect(stop).toBeVisible()
      await expect.poll(() => previews.length).toBe(5)
      await stop.click()
      await expect(hear).toBeVisible()

      // Kept by the backend.
      await page.reload()
      await open(page, 'Voice')
      await expect(voice.getByRole('button', { name: 'Voice Leo' })).toBeVisible()
      await expect(voice.getByRole('button', { name: 'Style Cheerful' })).toBeVisible()
      await expect(voice.getByRole('button', { name: 'Pace Normal' })).toBeVisible()
    } finally {
      await page.request.put('/v0/settings', { data: SETTINGS_AT_START })
    }
  })

  test('a voice the backend did not save is put back, and no sample plays', async ({ page }) => {
    await voiceOn(page)
    await page.route('**/v0/settings', (route) =>
      route.request().method() === 'PUT'
        ? route.fulfill({ status: 422, json: { error: 'settings' } })
        : route.fallback(),
    )
    const previews: string[] = []
    page.on('request', (request) => {
      if (request.url().endsWith('/v0/voice/preview')) previews.push(request.url())
    })
    await page.goto('/')
    await open(page, 'Voice')
    const voice = section(page, 'Voice')
    await voice.getByRole('button', { name: 'Voice Nina' }).click()
    await page.getByRole('menuitemradio', { name: 'Mira' }).click()
    await expect(voice.getByRole('alert')).toHaveText("Couldn't save that.")
    await expect(voice.getByRole('button', { name: 'Voice Nina' })).toBeVisible()
    await expect(voice.getByRole('button', { name: 'Hear it' })).toBeVisible()
    expect(previews).toEqual([])
  })

  test('where the backend can listen but not speak, only the microphone is shown', async ({
    page,
  }) => {
    await voiceOn(page, {
      listen: true,
      speak: false,
      state: 'ready',
      sample_rate: null,
      voices: [],
      styles: [],
      paces: [],
    })
    await page.goto('/')
    await open(page, 'Voice')
    const voice = section(page, 'Voice')
    await expect(voice.getByText('Microphone', { exact: true })).toBeVisible()
    await expect(voice.getByRole('button')).toHaveCount(0)
  })

  test('Connections: each state in words, the client asked for in one not set up', async ({ page }) => {
    await page.goto('/')
    await open(page, 'Connections')
    const gmail = section(page, 'Connections').getByRole('group', {
      name: 'Gmail',
    })
    const calendar = section(page, 'Connections').getByRole('group', {
      name: 'Google Calendar',
    })
    const drive = section(page, 'Connections').getByRole('group', {
      name: 'Google Drive',
    })
    await expect(gmail).toContainText('Connected')
    await expect(gmail.getByRole('button')).toHaveText(['Sign out'])
    await expect(calendar).toContainText('Signed out')
    await expect(calendar.getByRole('button')).toHaveText(['Sign in', 'Use a different client'])
    await expect(drive).toContainText('Not set up')
    await expect(drive.getByLabel('Client ID')).toHaveAttribute('type', 'text')
    await expect(drive.getByLabel('Client secret')).toHaveAttribute('type', 'password')
    await expect(drive).toContainText(
      'From Google Cloud Console → APIs & Services → Credentials → your OAuth client.',
    )
    await expect(drive.getByRole('button')).toHaveText(['Save and sign in'])
    await expect(drive).not.toContainText('Terminal')
    const contacts = section(page, 'Connections').getByRole('group', {
      name: 'Google Contacts',
    })
    await expect(contacts).toContainText("Connected · can't change contacts yet")
    await expect(contacts).toContainText('Choose the same account in the browser.')
    await expect(contacts.getByRole('button')).toHaveText(['Allow changing contacts', 'Sign out'])
  })

  test('Sign in waits for the browser, can be cancelled, then is Connected', async ({ page }) => {
    await page.goto('/')
    await open(page, 'Connections')
    const calendar = section(page, 'Connections').getByRole('group', {
      name: 'Google Calendar',
    })
    try {
      await calendar.getByRole('button', { name: 'Sign in' }).click()
      await expect(calendar).toContainText('Waiting for the browser… up to 5 minutes.')
      await expect(calendar.getByRole('button')).toHaveText(['Open the sign-in page again', 'Cancel'])
      await calendar.getByRole('button', { name: 'Cancel' }).click()
      await expect(calendar).toContainText('Signed out')
      await calendar.getByRole('button', { name: 'Sign in' }).click()
      await expect(calendar).toContainText('Connected', { timeout: 10_000 })
      await expect(calendar.getByRole('button')).toHaveText(['Sign out'])
    } finally {
      await expect
        .poll(async () => (await page.request.post('/v0/connections/calendar/signout')).status(), {
          timeout: 10_000,
        })
        .toBe(200)
    }
  })

  test('A first sign-in: the client typed, sent once, then the browser sign-in', async ({ page }) => {
    await page.goto('/')
    await open(page, 'Connections')
    const drive = section(page, 'Connections').getByRole('group', { name: 'Google Drive' })
    const sent: unknown[] = []
    page.on('request', (request) => {
      if (request.url().endsWith('/connections/drive/signin')) sent.push(request.postDataJSON())
    })
    const id = drive.getByLabel('Client ID')
    const secret = drive.getByLabel('Client secret')
    const save = drive.getByRole('button', { name: 'Save and sign in' })

    await id.fill('id-1.apps.googleusercontent.com')
    await save.click()
    await expect(drive.getByRole('alert')).toHaveText('Enter both the Client ID and the Client secret.')
    expect(sent).toEqual([])

    await secret.fill(' secret-1 ')
    await secret.press('Enter')
    await expect(drive).toContainText('Waiting for the browser… up to 5 minutes.')
    expect(sent).toEqual([{ client_id: 'id-1.apps.googleusercontent.com', client_secret: 'secret-1' }])
    await expect(drive.getByLabel('Client ID')).toHaveCount(0)
    await drive.getByRole('button', { name: 'Cancel' }).click()

    // Cancelled, the client stays kept: Sign in uses it; another one can be given instead.
    await expect(drive).toContainText('Signed out')
    await expect(drive.getByRole('button')).toHaveText(['Sign in', 'Use a different client'])
    await drive.getByRole('button', { name: 'Use a different client' }).click()
    await expect(drive.getByLabel('Client ID')).toBeFocused()
    await expect(drive.getByLabel('Client ID')).toHaveValue('')
    await drive.getByRole('button', { name: 'Cancel' }).click()
    await expect(drive.getByRole('button', { name: 'Use a different client' })).toBeFocused()
    await drive.getByRole('button', { name: 'Sign in' }).click()
    await expect(drive).toContainText('Connected', { timeout: 10_000 })
    expect(sent).toHaveLength(2)
    expect(sent[1]).toBeNull()
  })

  test('Sign out asks first: Cancel changes nothing; Sign out signs out', async ({ page }) => {
    await page.goto('/')
    await open(page, 'Connections')
    const gmail = section(page, 'Connections').getByRole('group', {
      name: 'Gmail',
    })
    const signOuts: string[] = []
    page.on('request', (request) => {
      if (request.url().endsWith('/signout')) signOuts.push(request.url())
    })
    const ask = page.getByRole('alertdialog', { name: 'Sign out of Gmail?' })

    await gmail.getByRole('button', { name: 'Sign out' }).click()
    await expect(ask).toBeVisible()
    await expect(ask).toContainText('Splash stops reading your mail until you sign in again.')
    await expect(ask.getByRole('button', { name: 'Cancel' })).toBeFocused()
    await ask.getByRole('button', { name: 'Cancel' }).click()
    await expect(ask).toHaveCount(0)
    await expect(dialog(page)).toBeVisible()
    await expect(gmail).toContainText('Connected')
    expect(signOuts).toEqual([])

    try {
      await gmail.getByRole('button', { name: 'Sign out' }).click()
      await ask.getByRole('button', { name: 'Sign out' }).click()
      await expect(ask).toHaveCount(0)
      await expect(gmail).toContainText('Signed out')
      expect(signOuts).toHaveLength(1)
    } finally {
      await page.request.post('/v0/connections/gmail/signin')
      await expect
        .poll(
          async () => {
            const { connections } = await (await page.request.get('/v0/connections')).json()
            return connections.find((c: { name: string }) => c.name === 'gmail').state
          },
          { timeout: 10_000 },
        )
        .toBe('connected')
    }
  })

  test('About explains local history and external requests alongside version, model, voice, pictures and data folder', async ({
    page,
  }) => {
    await page.goto('/')
    await open(page, 'About')
    const about = section(page, 'About')
    await expect(about).toContainText('Chats are stored on this Mac.')
    await expect(about).toContainText('Web searches share your query with the search provider.')
    await expect(about).toContainText('Opening a page contacts the site.')
    await expect(about).toContainText('Connected Gmail accounts exchange mail with Google')
    await expect(about).not.toContainText('Everything stays on this Mac.')
    await expect(about.locator('dt')).toHaveText(['Model', 'Voice', 'Pictures'])
    await expect(about.getByText('Version stand-in')).toBeVisible()
    // The model by its label.
    const { current: answering } = await (await page.request.get('/v0/models')).json()
    await expect(about.locator('dd').nth(0)).toHaveText(
      new RegExp(`^${LABELS[answering]} · (ready|waking up)$`),
    )
    await expect(about.locator('dd').nth(1)).toHaveText('Not set up')
    await expect(about.locator('dd').nth(2)).toHaveText('On')
    await expect(about.getByText('/Users/someone/Splash/data')).toBeHidden()
    await about.getByText('Data folder').click()
    await expect(about.getByText('/Users/someone/Splash/data')).toBeVisible()
  })

  test('sample profiles skip account setup and local folder details', async ({ page }) => {
    await page.route('**/v0/status', async route => {
      const status = await (await route.fetch()).json()
      await route.fulfill({ json: { ...status, demo_at: '2026-12-16T08:48:00' } })
    })
    await page.goto('/')
    await open(page, 'About')
    await expect(section(page, 'About')).toContainText('Chats and changes last for this session.')
    await expect(sectionList(page).getByRole('button', { name: 'Connections' })).toHaveCount(0)
    await expect(dialog(page)).not.toContainText('Data folder')
    await expect(dialog(page)).not.toContainText('Terminal')
    await expect(dialog(page)).not.toContainText('Private chats')
  })

  test('About names where voice is: On, Off, Loading, Away', async ({ page }) => {
    for (const [state, fact] of [
      ['ready', 'On'],
      ['off', 'Off'],
      ['loading', 'Loading'],
      ['away', 'Away'],
    ] as const) {
      await page.unrouteAll()
      await voiceStandsAt(page, state)
      await page.goto('/')
      await open(page, 'About')
      await expect(section(page, 'About').locator('dd').nth(1), state).toHaveText(fact)
    }
  })
})

test('the sidebar keeps no theme switch, and its foot stays on one line at 1024', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1024, height: 800 })
  await page.goto('/')
  const panel = page.getByRole('navigation', { name: 'Conversations' })
  await expect(panel.getByRole('button', { name: /theme/i })).toHaveCount(0)
  const foot = panel.getByText('Settings', { exact: true })
  const { height, line } = await foot.evaluate((element) => ({
    height: element.getBoundingClientRect().height,
    line: parseFloat(getComputedStyle(element).lineHeight),
  }))
  expect(height).toBeLessThan(line * 1.5)
})

test('in the chats sheet, Escape closes only Settings and focus returns to its button', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await page.getByRole('button', { name: 'Chats' }).click()
  const sheet = page.getByRole('dialog', { name: 'Chats' })
  await sheet.getByRole('button', { name: 'Settings' }).click()
  await expect(section(page, 'General').getByRole('radio')).toHaveCount(3)
  await page.keyboard.press('Escape')
  await expect(dialog(page)).toHaveCount(0)
  await expect(sheet).toBeVisible()
  await expect(sheet.getByRole('button', { name: 'Settings' })).toBeFocused()
})

test('in a narrow window Settings is one page of sections, scrolled as one', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await page.getByRole('button', { name: 'Chats' }).click()
  await page
    .getByRole('dialog', { name: 'Chats' })
    .getByRole('button', { name: 'Settings' })
    .click()
  await expect(sectionList(page)).toBeHidden()
  await expect(dialog(page).getByRole('heading', { level: 3 })).toHaveText([...SECTIONS])
  const scroll = () =>
    dialog(page).evaluate((element) => ({
      top: element.scrollTop,
      more: element.scrollHeight > element.clientHeight,
    }))
  expect((await scroll()).more).toBe(true)
  await section(page, 'About').scrollIntoViewIfNeeded()
  await expect(section(page, 'About').getByText('Chats are stored on this Mac.')).toBeInViewport()
  expect((await scroll()).top).toBeGreaterThan(0)
})

test('the selected model row keeps its corners and padding at every width, its radio under the heading', async ({
  page,
}) => {
  // The focus ring reaches 2px + 2px out (index.css).
  const RING = 4
  // Half of a split screen first, then a phone and a wide window.
  for (const width of [720, 390, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    await page.goto('/')
    if (width < 896) {
      await page.getByRole('button', { name: 'Chats' }).click()
      await page
        .getByRole('dialog', { name: 'Chats' })
        .getByRole('button', { name: 'Settings' })
        .click()
    } else {
      await settingsButton(page).click()
    }
    const beside = await sectionList(page).isVisible()
    if (beside) await sectionList(page).getByRole('button', { name: 'General', exact: true }).click()
    await expect(section(page, 'General').getByRole('radio')).toHaveCount(3)
    const selected = row(page, await current(page))
    await selected.scrollIntoViewIfNeeded()
    const clip = await clipOf(selected)
    const box = (await selected.boundingBox())!
    expect(box.x, `the row's left at ${width}`).toBeGreaterThanOrEqual(clip.left)
    expect(box.x + box.width, `the row's right at ${width}`).toBeLessThanOrEqual(clip.right)
    const radio = (await selected.getByRole('radio').boundingBox())!
    const heading = (await section(page, 'General')
      .getByRole('heading', { name: 'Model', exact: true })
      .boundingBox())!
    expect(Math.abs(radio.x - heading.x), `the radio under the heading at ${width}`).toBeLessThan(1)

    // A menu button flush with the column's right edge keeps its whole focus ring.
    if (beside) await sectionList(page).getByRole('button', { name: 'General' }).click()
    const theme = setting(page, 'General', 'Theme')
    await theme.scrollIntoViewIfNeeded()
    const button = (await theme.boundingBox())!
    expect(button.x + button.width + RING, `the ring at ${width}`).toBeLessThanOrEqual(
      (await clipOf(theme)).right,
    )
  }
})

test('beside the list, scrolled to its end, the button that ends a section keeps its focus ring', async ({
  page,
}) => {
  // A short window forces the preview controls to scroll into view.
  await page.setViewportSize({ width: 720, height: 340 })
  await voiceOn(page, { ...VOICE_ON, listen: false })
  await page.goto('/')
  await page.getByRole('button', { name: 'Chats' }).click()
  await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: 'Settings' }).click()
  await sectionList(page).getByRole('button', { name: 'Voice', exact: true }).click()
  const hear = section(page, 'Voice').getByRole('button', { name: 'Hear it' })
  await setting(page, 'Voice', 'Pace').focus()
  await page.keyboard.press('Tab')
  await expect(section(page, 'Voice').getByRole('switch', { name: 'Expressive voice' })).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(hear).toBeFocused()
  await page.keyboard.press('Tab')
  const chuckle = section(page, 'Voice').getByRole('button', { name: 'Hear a chuckle' })
  await expect(chuckle).toBeFocused()
  const { scrolls, ring, end } = await chuckle.evaluate((element) => {
    let box = element.parentElement
    while (box && getComputedStyle(box).overflowY === 'visible') box = box.parentElement
    if (!box) throw new Error('nothing clips it')
    box.scrollTop = box.scrollHeight
    const style = getComputedStyle(element)
    const out = parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset)
    return {
      scrolls: box.scrollHeight > box.clientHeight,
      ring: element.getBoundingClientRect().bottom + out,
      end: box.getBoundingClientRect().top + box.clientTop + box.clientHeight,
    }
  })
  expect(scrolls).toBe(true)
  expect(ring).toBeLessThanOrEqual(end)
})

test('the Voice section fits every check width in both themes, its menus too; screenshots', async ({
  page,
}) => {
  test.setTimeout(180_000)
  await voiceOn(page)
  const screens = join(test.info().project.outputDir, 'screens')
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    // Half of a split screen first, then the rest of web/DESIGN.md's check widths.
    for (const width of [720, 320, 390, 864, 1024, 1440, 1920]) {
      await page.setViewportSize({ width, height: 900 })
      await page.goto('/')
      await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
      if (width < 896) {
        await page.getByRole('button', { name: 'Chats' }).click()
        await page
          .getByRole('dialog', { name: 'Chats' })
          .getByRole('button', { name: 'Settings' })
          .click()
      } else {
        await settingsButton(page).click()
      }
      if (await sectionList(page).isVisible()) {
        await sectionList(page).getByRole('button', { name: 'Voice', exact: true }).click()
      }
      const voice = section(page, 'Voice')
      const style = voice.getByRole('button', { name: 'Style Warm' })
      // Its controls in view: the whole section where the dialog is one page.
      await voice.getByText('Microphone', { exact: true }).scrollIntoViewIfNeeded()
      await expect(voice.getByRole('button', { name: 'Hear it' })).toBeInViewport()
      const rem = await page.evaluate(() =>
        parseFloat(getComputedStyle(document.documentElement).fontSize),
      )
      for (const control of [
        'Spoken replies When I speak',
        'Voice Nina',
        'Style Warm',
        'Pace Normal',
        'Hear it',
      ]) {
        const box = (await voice.getByRole('button', { name: control }).boundingBox())!
        // Every target is 2.75rem or more (web/DESIGN.md).
        expect(box.height, `${control} at ${width}`).toBeGreaterThanOrEqual(2.75 * rem - 0.5)
        expect(box.x + box.width, `${control} at ${width}`).toBeLessThanOrEqual(width)
      }
      const sideways = await page.evaluate(() => {
        const root = document.documentElement
        return root.scrollWidth > root.clientWidth
      })
      expect(sideways, `sideways scroll at ${width}, ${scheme}`).toBe(false)
      await settled(page)
      await page.screenshot({ path: join(screens, `voice-${width}-${scheme}.png`) })

      // The longest menu, open, inside the window.
      await style.click()
      const menu = page.getByRole('menu', { name: 'Style' })
      await expect(menu).toBeVisible()
      const box = (await menu.boundingBox())!
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width).toBeLessThanOrEqual(width)
      expect(box.y + box.height).toBeLessThanOrEqual(900)
      await settled(page)
      await page.screenshot({ path: join(screens, `voice-style-menu-${width}-${scheme}.png`) })
      await page.keyboard.press('Escape')
      await expect(menu).toHaveCount(0)
    }
  }
})

test.describe('the Voice section at 1440 wide and 200% zoom', () => {
  // As responsive.spec.ts: a 1440 by 900 window at 200% holds 720 by 450 CSS pixels.
  test.use({ viewport: { width: 720, height: 450 }, deviceScaleFactor: 2 })

  test('its controls fit and are reached by scrolling the dialog; screenshots', async ({ page }) => {
    await voiceOn(page)
    const screens = join(test.info().project.outputDir, 'screens')
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme })
      await page.goto('/')
      await page.getByRole('button', { name: 'Chats' }).click()
      await page
        .getByRole('dialog', { name: 'Chats' })
        .getByRole('button', { name: 'Settings' })
        .click()
      await sectionList(page).getByRole('button', { name: 'Voice', exact: true }).click()
      const voice = section(page, 'Voice')
      await voice.getByRole('button', { name: 'Hear it' }).scrollIntoViewIfNeeded()
      for (const control of [
        'Spoken replies When I speak',
        'Voice Nina',
        'Style Warm',
        'Pace Normal',
        'Hear it',
      ]) {
        const box = (await voice.getByRole('button', { name: control }).boundingBox())!
        expect(box.x + box.width, control).toBeLessThanOrEqual(720)
      }
      await expect(voice.getByRole('button', { name: 'Hear it' })).toBeInViewport()
      const sideways = await page.evaluate(() => {
        const root = document.documentElement
        return root.scrollWidth > root.clientWidth
      })
      expect(sideways, `sideways scroll, ${scheme}`).toBe(false)
      await settled(page)
      await page.screenshot({ path: join(screens, `voice-1440-zoom200-${scheme}.png`) })
    }
  })
})

test('every section fits a narrow, a half-screen and a wide window in both themes; screenshots', async ({
  page,
}) => {
  test.setTimeout(180_000)
  await voiceOn(page)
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
        await page
          .getByRole('dialog', { name: 'Chats' })
          .getByRole('button', { name: 'Settings' })
          .click()
      } else {
        await settingsButton(page).click()
      }
      await expect(dialog(page)).toBeVisible()
      const beside = await sectionList(page).isVisible()
      expect(beside, `section list at ${width}`).toBe(width >= 640)
      for (const name of SECTIONS) {
        if (beside) await sectionList(page).getByRole('button', { name, exact: true }).click()
        await section(page, name)
          .getByRole('heading', { name, exact: true })
          .scrollIntoViewIfNeeded()
        if (name === 'General') await expect(section(page, name).getByRole('radio')).toHaveCount(3)
        if (name === 'Connections')
          await expect(section(page, name).getByRole('group')).toHaveCount(4)
        if (name === 'Pictures') await expect(switchOf(page, 'Pictures')).toBeVisible()
        if (name === 'About')
          await expect(section(page, name).locator('dd').nth(0)).not.toHaveText('…')
        const sideways = await page.evaluate(() => {
          const root = document.documentElement
          return root.scrollWidth > root.clientWidth
        })
        expect(sideways, `sideways scroll at ${width}, ${scheme}`).toBe(false)
        const box = (await dialog(page).boundingBox())!
        expect(box.x).toBeGreaterThanOrEqual(0)
        expect(box.x + box.width).toBeLessThanOrEqual(width)
        await settled(page)
        await page.screenshot({
          path: join(screens, `settings-${name.toLowerCase()}-${width}-${scheme}.png`),
        })
      }
    }
  }
})

test('the switch rows fit every check width in both themes, the switch keeping its size', async ({
  page,
}) => {
  test.setTimeout(180_000)
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    // Half of a split screen first, then the rest of web/DESIGN.md's check widths.
    for (const width of [720, 320, 390, 864, 1024, 1440, 1920]) {
      await page.unrouteAll()
      await voiceStandsAt(page, 'loading')
      await page.setViewportSize({ width, height: 900 })
      await page.goto('/')
      await expect(page.locator('html')).toHaveAttribute('data-theme', scheme)
      if (width < 896) {
        await page.getByRole('button', { name: 'Chats' }).click()
        await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: 'Settings' }).click()
      } else {
        await settingsButton(page).click()
      }
      const rem = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize))
      for (const name of ['Voice', 'Pictures'] as const) {
        if (await sectionList(page).isVisible()) {
          await sectionList(page).getByRole('button', { name, exact: true }).click()
        }
        const toggle = switchOf(page, name)
        await toggle.scrollIntoViewIfNeeded()
        const box = (await toggle.boundingBox())!
        expect(box.width, `${name} switch width at ${width}`).toBeCloseTo(2.6 * rem, 0)
        expect(box.height, `${name} switch height at ${width}`).toBeCloseTo(1.5 * rem, 0)
        // What takes a press is 2.75rem each way (web/DESIGN.md), around the drawn track.
        const target = await toggle.evaluate((element) => {
          const style = getComputedStyle(element, '::before')
          return { width: parseFloat(style.width), height: parseFloat(style.height) }
        })
        expect(target.width, `${name} target width at ${width}`).toBeGreaterThanOrEqual(2.75 * rem - 0.5)
        expect(target.height, `${name} target height at ${width}`).toBeGreaterThanOrEqual(2.75 * rem - 0.5)
        const hit = await page.evaluate(
          ([x, y]) => document.elementFromPoint(x, y)?.closest('[role="switch"]') !== null,
          [box.x + box.width / 2, box.y - 0.5 * rem] as const,
        )
        expect(hit, `${name} pressed just above its track at ${width}`).toBe(true)
        expect(box.x + box.width, `${name} switch at ${width}`).toBeLessThanOrEqual(width)
        // The label sits left of the switch, not under it.
        const label = (await section(page, name).getByText(switchName(name), { exact: true }).boundingBox())!
        expect(label.x + label.width, `${name} label at ${width}`).toBeLessThanOrEqual(box.x)
        const sideways = await page.evaluate(() => {
          const root = document.documentElement
          return root.scrollWidth > root.clientWidth
        })
        expect(sideways, `sideways scroll at ${width}, ${scheme}`).toBe(false)
      }
    }
  }
})

test('the Voice section in each state and Pictures, at the half-screen width in both themes; screenshots', async ({
  page,
}) => {
  test.setTimeout(180_000)
  const screens = join(test.info().project.outputDir, 'screens')
  /** Opens `name` at 720 wide, beside the section list. */
  async function show(name: 'Voice' | 'Pictures') {
    await page.goto('/')
    await page.getByRole('button', { name: 'Chats' }).click()
    await page.getByRole('dialog', { name: 'Chats' }).getByRole('button', { name: 'Settings' }).click()
    await sectionList(page).getByRole('button', { name, exact: true }).click()
    await expect(switchOf(page, name)).toBeVisible()
  }
  await page.setViewportSize({ width: 720, height: 900 })
  try {
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme })
      for (const state of ['off', 'loading', 'ready', 'away', 'failed'] as const) {
        await page.unrouteAll()
        await voiceStandsAt(page, state)
        await show('Voice')
        await settled(page)
        await page.screenshot({ path: join(screens, `voice-switch-${state}-720-${scheme}.png`) })
      }
      await page.unrouteAll()
      await show('Voice') // the stand-in: voice not set up
      await expect(switchOf(page, 'Voice')).toHaveAttribute('aria-disabled', 'true')
      await settled(page)
      await page.screenshot({ path: join(screens, `voice-switch-not-set-up-720-${scheme}.png`) })

      await show('Pictures')
      await settled(page)
      await page.screenshot({ path: join(screens, `pictures-on-720-${scheme}.png`) })
      await page.route('**/v0/features/pictures', (route) =>
        route.fulfill({ status: 409, json: { error: 'busy' } }),
      )
      await switchOf(page, 'Pictures').click()
      await expect(section(page, 'Pictures').getByRole('alert')).toBeVisible()
      await switchOf(page, 'Pictures').blur()
      await settled(page)
      await page.screenshot({ path: join(screens, `pictures-busy-720-${scheme}.png`) })
      await page.unrouteAll()
      await page.route('**/v0/features', (route) =>
        route.fulfill({
          json: {
            voice: { installed: false, on: false, state: 'off' },
            pictures: { installed: false, on: false },
          },
        }),
      )
      await show('Pictures')
      await settled(page)
      await page.screenshot({ path: join(screens, `pictures-not-set-up-720-${scheme}.png`) })
      await page.unrouteAll()
    }
  } finally {
    await picturesBackOn(page)
  }
})
