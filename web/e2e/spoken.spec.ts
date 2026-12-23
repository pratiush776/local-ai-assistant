import type { Page, Request } from '@playwright/test'
import { beatSeen, expect, test, VOICE_ON, VOICE_READY, voiceOn, watchBeat } from './fixtures'

// Settings' spoken replies and microphone capture on an explicit gesture
// against the stand-in backend with voice on and its
// words stood in for. Chromium's stand-in microphone (a tone) is allowed for the page; that
// needs a browser of its own, hence this file.

test.use({
  viewport: { width: 1440, height: 900 },
  permissions: ['microphone'],
  launchOptions: {
    args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
  },
})

const isMessage = (request: Request) =>
  request.method() === 'POST' && /\/v0\/threads\/[^/]+\/messages$/.test(request.url())

test('the working dot bridges Today, thread creation and the first reply', async ({ page }) => {
  let create!: () => void, respond!: () => void
  const pendingCreate = new Promise<void>(resolve => { create = resolve })
  const pendingResponse = new Promise<void>(resolve => { respond = resolve })
  await page.route('**/v0/threads', async route => {
    if (route.request().method() === 'POST') await pendingCreate
    return route.continue()
  })
  await page.route('**/v0/threads/*/messages', async route => {
    if (isMessage(route.request())) await pendingResponse
    return route.continue()
  })
  try {
    await page.goto('/')
    await page.getByLabel('Message Splash').fill('Show my reminders')
    await page.getByRole('button', { name: 'Send', exact: true }).click()
    const dot = page.locator('.working-dot')
    await expect(dot).toBeVisible()
    create()
    await expect(page).toHaveURL(/\/c\/[^/]+$/)
    await expect(dot).toBeVisible()
    respond()
    await expect(dot).toBeHidden()
  } finally {
    create()
    respond()
  }
})

test('switching from voice to text keeps the origin independent of spoken replies', async ({ page }) => {
  await voiceOn(page)
  await page.route('**/v0/voice/transcribe', (route) =>
    route.fulfill({ json: { text: `A spoken one ${Date.now()}`, ms: 5 } }),
  )
  const settings = page.getByRole('dialog', { name: 'Settings' })
  const voice = settings.getByRole('region', { name: 'Voice' })
  try {
    for (const [choice, speak] of [
      ['When I speak', true],
      ['Always', true],
      ['Never', undefined],
    ] as const) {
      await page.goto('/')
      await page
        .getByRole('navigation', { name: 'Conversations' })
        .getByRole('button', { name: 'Settings' })
        .click()
      await settings.getByRole('button', { name: 'Voice', exact: true }).click()
      await expect(voice.getByText('Allowed')).toBeVisible()
      await voice.getByRole('button', { name: /^Spoken replies / }).click()
      await page
        .getByRole('menu', { name: 'Spoken replies' })
        .getByRole('menuitemradio', { name: choice })
        .click()
      await expect(voice.getByRole('button', { name: /^Spoken replies / })).toHaveAccessibleName(
        `Spoken replies ${choice}`,
      )
      await page.keyboard.press('Escape')
      await expect(settings).toHaveCount(0)

      const sent = page.waitForRequest(isMessage)
      await page.getByRole('button', { name: 'Hold to talk' }).focus()
      await page.keyboard.down(' ')
      await expect(page.getByRole('button', { name: 'Listening' })).toBeVisible()
      await page.waitForTimeout(600) // held past the shortest hold
      await page.keyboard.up(' ')
      const spoken = (await sent).postDataJSON()
      expect(spoken.voice_input, choice).toBe(true)
      expect(spoken.speak, choice).toBe(speak)
      await expect(page).toHaveURL(/\/c\/[^/]+$/)
      await expect(page.getByRole('button', { name: 'Send', exact: true })).toBeVisible({ timeout: 15_000 })

      const next = page.waitForRequest(isMessage)
      const field = page.getByLabel('Message Splash')
      await field.fill('This time I typed.')
      await field.press('Enter')
      const typed = (await next).postDataJSON()
      expect(typed.voice_input, choice).toBe(false)
      expect(typed.speak, choice).toBe(choice === 'Always' ? true : undefined)
      await expect(page.getByRole('button', { name: 'Send', exact: true })).toBeVisible({ timeout: 15_000 })
    }
  } finally {
    await page.request.put('/v0/settings', { data: { spoken_replies: 'spoken' } })
  }
})

test('approval after reload follows the original input even if audio was off', async ({ page }) => {
  await voiceOn(page)
  for (const voiceInput of [true, false]) {
    const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
    // Simulate a message sent with different playback preferences before the reload.
    const seed = await page.request.post(`/v0/threads/${id}/messages`, { data: {
      text: 'Remind me Thursday at four to submit the receipt.',
      client_id: id, voice_input: voiceInput, speak: !voiceInput,
    } })
    expect(seed.ok()).toBe(true)
    await page.goto(`/c/${id}`)
    await expect(page.getByRole('button', { name: 'Hold to talk' })).toBeVisible()
    const answer = page.waitForRequest(req => req.method() === 'POST' && req.url().includes('/decisions/'))
    await page.getByRole('button', { name: 'Add reminder' }).click()
    expect(!!(await answer).postDataJSON().client_id).toBe(voiceInput)
    await expect(page.getByRole('main').getByText(/Reminder added/)).toBeVisible()
  }
})

test('what a spoken yes changed opens by itself, its row lit; after a typed one nothing opens', async ({ page }) => {
  await voiceOn(page)
  const { rows } = await (await page.request.get('/v0/apps/reminders/items?tab=today')).json()
  const screen = {
    app: 'reminders', what: { tab: 'today' }, open: null,
    rows: rows.map(({ ref, pos }: { ref: object; pos: number }) => ({ ref, pos })),
  }
  const reminders = page.getByRole('region', { name: 'Reminders' })
  for (const [voiceInput, pos] of [[false, 1], [true, 2]] as const) {
    const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
    const seed = await page.request.post(`/v0/threads/${id}/messages`, { data: {
      text: `Mark reminder ${pos} done`, client_id: id, voice_input: voiceInput, screen,
    } })
    expect(seed.ok()).toBe(true)
    await page.goto(`/c/${id}`)
    const field = page.getByLabel('Message Splash')
    await field.fill('And then')
    const yes = page.getByRole('button', { name: 'Change reminder' })
    await yes.click()
    await expect(page.getByRole('main').getByText(/Reminder changed/)).toBeVisible()
    if (!voiceInput) {
      await expect(page.getByRole('button', { name: 'Send', exact: true })).toBeVisible()
      await expect(reminders).toHaveCount(0)
      continue
    }
    const row = reminders.locator('[data-lit="on"]')
    await expect(row).toContainText(rows[pos - 1].text)
    await expect(row).toBeInViewport()
    await expect(field).toHaveValue('And then')
    expect(await reminders.evaluate((island) => island.contains(document.activeElement)), 'the focus stays').toBe(false)
    await expect(reminders.locator('[data-lit="off"]')).toHaveCount(1)
    await page.keyboard.press('Escape')
    await expect(reminders).toBeVisible()
    await reminders.getByRole('button', { name: /^Close/ }).click()
    await expect(reminders).toHaveCount(0)
  }
})

test('what opened by itself closes when the microphone goes off, and stays once touched', async ({ page }) => {
  await voiceOn(page)
  const { rows } = await (await page.request.get('/v0/apps/reminders/items?tab=today')).json()
  const screen = {
    app: 'reminders', what: { tab: 'today' }, open: null,
    rows: rows.map(({ ref, pos }: { ref: object; pos: number }) => ({ ref, pos })),
  }
  const reminders = page.getByRole('region', { name: 'Reminders' })
  for (const touched of [false, true]) {
    const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
    await page.request.post(`/v0/threads/${id}/messages`, { data: {
      text: 'Mark reminder 1 done', client_id: id, voice_input: true, screen,
    } })
    await page.goto(`/c/${id}`)
    await page.getByRole('button', { name: 'Hold to talk' }).click()
    const mic = page.getByRole('button', { name: 'Hands-free is on. Click to turn it off' })
    await expect(mic).toBeVisible()
    await page.getByRole('button', { name: 'Change reminder' }).click()
    await expect(reminders.locator('[data-lit="on"]')).toBeVisible()
    if (touched) await reminders.locator('[data-lit]').hover().then(() => page.mouse.wheel(0, 10))
    await mic.click()
    await expect(mic).toHaveCount(0)
    if (touched) {
      await page.waitForTimeout(500) // longer than the island takes to begin closing
      await expect(reminders).toBeVisible()
    } else await expect(reminders).toHaveCount(0)
  }
})

test('retrying a spoken message after a reload preserves its origin', async ({ page }) => {
  await voiceOn(page)
  const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
  const seed = page.request.post(`/v0/threads/${id}/messages`, { data: {
    text: 'Tell me something slow', client_id: id, voice_input: true,
  } })
  await page.goto(`/c/${id}`)
  await expect(page.getByRole('main').getByText('Part 1.')).toBeVisible()
  await page.getByRole('button', { name: 'Stop', exact: true }).click()
  expect((await seed).ok()).toBe(true)
  await expect(page.getByRole('button', { name: 'Try again' })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('button', { name: 'Hold to talk' })).toBeVisible()
  const send = page.waitForRequest(isMessage)
  await page.getByRole('button', { name: 'Try again' }).click()
  expect((await send).postDataJSON()).toMatchObject({ text: 'Tell me something slow', voice_input: true, speak: true })
  await page.getByRole('button', { name: 'Stop', exact: true }).click()
})

test('voice refused as busy with media keeps its origin ahead of a typed follow-up', async ({ page }) => {
  await voiceOn(page)
  const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
  const spoken = 'My first message'
  const typed = 'My second message'
  let rendering = false
  await page.route('**/v0/voice/transcribe', route => route.fulfill({ json: { text: spoken, ms: 5 } }))
  await page.route('**/v0/status', async route => {
    if (!rendering) return route.continue()
    const status = await (await route.fetch()).json()
    return route.fulfill({ json: { ...status, away: { job_id: 'job', thread_id: id, kind: 'video' } } })
  })
  await page.route('**/v0/threads/*/messages', route => {
    rendering = true
    return route.fulfill({ status: 409, json: { error: 'away' } })
  }, { times: 1 })
  await page.goto(`/c/${id}`)
  await page.getByRole('button', { name: 'Hold to talk' }).focus()
  await page.keyboard.down(' ')
  await expect(page.getByRole('button', { name: 'Listening' })).toBeVisible()
  await page.waitForTimeout(600)
  await page.keyboard.up(' ')
  await expect(page.getByRole('button', { name: 'Remove: ' + spoken })).toBeVisible()
  const sent: Request[] = []
  page.on('request', req => { if (isMessage(req)) sent.push(req) })
  const field = page.getByLabel('Message Splash')
  await field.fill(typed)
  await field.press('Enter')
  await expect(page.getByRole('button', { name: 'Remove: ' + typed })).toBeVisible()
  expect(sent).toHaveLength(0)
  rendering = false
  await expect.poll(() => sent.length, { timeout: 12_000 }).toBe(2)
  expect(sent[0].postDataJSON()).toMatchObject({ text: spoken, voice_input: true, speak: true })
  expect(sent[1].postDataJSON()).toMatchObject({ text: typed, voice_input: false })
  expect(sent[1].postDataJSON().speak).toBeUndefined()
})

test('only a deliberate press opens the device and the final transcript starts a reply', async ({
  page,
}) => {
  await voiceOn(page, { ...VOICE_ON, streaming: true })
  const requests: number[] = []
  let closed = 0
  await page.route('**/v0/voice/listen/**', route => {
    const req = route.request()
    if (req.method() === 'DELETE') {
      closed++
      return route.fulfill({ status: 204 })
    }
    const query = new URL(req.url()).searchParams
    expect(query.get('mode')).toBe('hold')
    expect(query.get('seq')).toBe(String(requests.length))
    const finish = query.get('finish') === 'true'
    requests.push(req.postDataBuffer()?.length ?? 0)
    return route.fulfill({ json: {
      hearing: !finish, partial: finish ? '' : 'Revisable words',
      pending: false, candidate: false,
      final: finish ? { text: 'Check my calendar', reopened: false, error: null, ms: 6, endpoint_ms: 32 } : null,
    } })
  })
  const records: Record<string, unknown>[] = []
  await page.route('**/v0/voice/timings', async (route) => {
    records.push(route.request().postDataJSON())
    await route.fulfill({ status: 204 })
  })
  // Each microphone the page opens is kept where the test can see whether it is on.
  await page.addInitScript(() => {
    const opened: MediaStream[] = []
    Object.assign(window, { openedMicrophones: opened })
    const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      const stream = await open(constraints)
      opened.push(stream)
      return stream
    }
  })
  const microphones = () =>
    page.evaluate(() =>
      (window as unknown as { openedMicrophones: MediaStream[] }).openedMicrophones.map(
        (stream) => stream.getTracks()[0].readyState,
      ),
    )
  await page.goto('/')
  const microphone = page.getByRole('button', { name: 'Hold to talk' })
  await expect(microphone).toBeVisible()

  await microphone.hover()
  await page.waitForTimeout(260)
  await microphone.focus()
  await page.waitForTimeout(150)
  expect(await microphones()).toEqual([])
  const sent = page.waitForRequest(isMessage)
  await page.mouse.down()
  await expect(page.getByRole('button', { name: 'Listening' })).toBeVisible()
  await expect.poll(microphones).toEqual(['live'])
  await expect(page.getByTestId('voice-session')).toContainText('Revisable words')
  expect(requests.some(size => size >= 2048 && size % 2 === 0)).toBe(true)
  await page.mouse.up()
  expect((await sent).postDataJSON()).toMatchObject({ text: 'Check my calendar', speak: true })
  await expect.poll(microphones).toEqual(['ended'])
  await expect.poll(() => closed).toBe(1)

  await expect.poll(() => records.length, { timeout: 15_000 }).toBe(1)
  const record = records[0]
  test.info().annotations.push({ type: 'record', description: JSON.stringify(record) })
  expect(record).toMatchObject({ warm: false, noise_suppression: false, endpoint_ms: 32, stt_ms: 6 })
  expect(record.press_to_capture_ms as number).toBeGreaterThanOrEqual(0)
  expect(record.first_partial_ms as number).toBeGreaterThanOrEqual(0)
  expect(await microphones()).toHaveLength(1)
})

test('hiding the desktop window closes the mic and discards an unfinished turn', async ({ page }) => {
  await voiceOn(page, { ...VOICE_ON, streaming: true })
  const sent: string[] = []
  let closed = 0
  page.on('request', req => { if (isMessage(req)) sent.push(req.postDataJSON().text) })
  await page.route('**/v0/voice/listen/**', route => {
    if (route.request().method() === 'DELETE') {
      closed++
      return route.fulfill({ status: 204 })
    }
    return route.fulfill({ json: {
      candidate: false, hearing: true, partial: 'Unfinished words', pending: false, final: null,
    } })
  })
  await page.goto('/')
  await page.getByRole('button', { name: 'Hold to talk' }).click()
  await expect(page.getByTestId('voice-session')).toContainText('Unfinished words')
  await page.evaluate(() => window.dispatchEvent(new Event('splash-window-hidden')))
  await expect(page.getByTestId('voice-session')).toHaveCount(0)
  await expect.poll(() => closed).toBe(1)
  expect(sent).toEqual([])
})

test('a click on the microphone is a click, also while the page is busy opening the sound', async ({ page }) => {
  await voiceOn(page)
  // Opening the sound takes the page longer than the shortest hold: the click is over long before.
  await page.addInitScript(() => {
    const Real = window.AudioContext
    window.AudioContext = class extends Real {
      constructor(options?: AudioContextOptions) {
        super(options)
        const until = performance.now() + 500
        while (performance.now() < until);
      }
    }
  })
  await page.goto('/')
  const microphone = page.getByRole('button', { name: 'Hold to talk' })
  const free = page.getByRole('button', { name: 'Hands-free is on. Click to turn it off' })
  await microphone.click()
  await expect(free).toBeVisible()
  await expect(page.getByText("Didn't catch that.")).toHaveCount(0)
  await free.click()
  // The same with a key, on a page opened anew; let go without waiting for the page.
  await page.reload()
  await microphone.focus()
  await Promise.all([page.keyboard.down(' '), page.keyboard.up(' ')])
  await expect(free).toBeVisible()
})

test('hands-free never submits partial words or silently replaces a typed draft', async ({ page }) => {
  await voiceOn(page, { ...VOICE_ON, streaming: true })
  const sent: string[] = []
  page.on('request', req => { if (isMessage(req)) sent.push(req.postDataJSON().text) })
  const cancelled = new Set<string>()
  let completed = false
  await page.route('**/v0/voice/listen/**', route => {
    const req = route.request()
    const url = new URL(req.url())
    if (req.method() === 'DELETE') {
      cancelled.add(url.pathname)
      return route.fulfill({ status: 204 })
    }
    const finish = url.searchParams.get('finish') === 'true'
    const final = finish && !completed
      ? { text: 'Friday at five', reopened: false, ms: 21, error: null }
      : null
    if (final) completed = true
    return route.fulfill({ json: {
      candidate: false, hearing: !completed, partial: completed ? '' : 'Thursday at four',
      pending: false, final,
    } })
  })
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.fill('Existing words')
  await page.getByRole('button', { name: 'Hold to talk' }).click()
  const strip = page.getByTestId('voice-session')
  await expect(strip).toContainText('Thursday at four')
  await expect(field).toBeHidden()
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' })
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.screenshot({ path: test.info().outputPath('hands-free-desktop.png') })
  await strip.getByRole('button', { name: 'Cancel' }).click()
  await expect.poll(() => cancelled.size).toBe(1)
  await expect(strip).toContainText('Thursday at four')
  await strip.getByRole('button', { name: 'Finish' }).click()
  const review = page.getByLabel('Review your message')
  await expect(review).toHaveValue('Friday at five')
  await review.fill('Friday at six')
  await page.getByRole('button', { name: 'Add to draft' }).click()
  await expect(field).toHaveValue('Existing words Friday at six')
  await expect.poll(() => cancelled.size).toBe(2)
  expect(sent).toEqual([])
  const message = page.waitForRequest(isMessage)
  await field.press('Enter')
  const mixed = (await message).postDataJSON()
  expect(mixed).toMatchObject({ text: 'Existing words Friday at six', voice_input: false })
  expect(mixed.speak).toBeUndefined()
})

test('a spoken message preserves the picture tray for deliberate review and send', async ({
  page,
}) => {
  await voiceOn(page)
  await page.route('**/v0/voice/transcribe', (route) =>
    route.fulfill({ json: { text: `A spoken one ${Date.now()}`, ms: 5 } }),
  )
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.fill(`A chat for pictures ${Date.now()}`)
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  // The chat's own message box, once its answer is in (the new-chat screen's may still be
  // on its way out as the address changes).
  await expect(page.getByRole('main').getByText('Here is a short answer')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })

  // A one-pixel PNG.
  const pixel = Buffer.from(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC',
    'base64',
  )
  // Dropped onto the message box.
  await page
    .locator('form')
    .filter({ has: page.getByLabel('Message Splash') })
    .evaluate((element, bytes) => {
      const data = new DataTransfer()
      data.items.add(new File([new Uint8Array(bytes)], 'pixel.png', { type: 'image/png' }))
      element.dispatchEvent(new DragEvent('drop', { dataTransfer: data, bubbles: true, cancelable: true }))
    }, [...pixel])
  const tray = page.getByRole('list', { name: 'Attached pictures' })
  await expect(tray.getByRole('listitem')).toHaveCount(1)
  await expect(tray.locator('[aria-busy="true"]')).toHaveCount(0)

  const sent: Request[] = []
  page.on('request', req => { if (isMessage(req)) sent.push(req) })
  await page.getByRole('button', { name: 'Hold to talk' }).focus()
  await page.keyboard.down(' ')
  await expect(page.getByRole('button', { name: 'Listening' })).toBeVisible()
  await page.waitForTimeout(600)
  await page.keyboard.up(' ')
  await expect(page.getByLabel('Review your message')).toHaveValue(/^A spoken one/)
  await expect(tray.getByRole('listitem')).toHaveCount(1)
  expect(sent).toHaveLength(0)

  await page.getByRole('button', { name: 'Add to draft' }).click()
  await expect(field).toHaveValue(/^A spoken one/)
  expect(sent).toHaveLength(0)
  await field.press('Enter')
  await expect.poll(() => sent.length).toBe(1)
  expect(sent[0].postDataJSON()).toMatchObject({ voice_input: true, speak: true })
  expect(sent[0].postDataJSON().attachments).toHaveLength(1)
  await expect(tray).toHaveCount(0)
})

/**
 * A listener whose words the test speaks: `says` while they are heard, `ends` when a pause has
 * ended them (`clear`: they sounded clearly like speech).
 */
async function listener(page: Page) {
  const quiet = { hearing: false, partial: '', certain: '', reopened: false }
  let now = quiet
  let final: object | null = null
  const packets: URLSearchParams[] = []
  await page.route('**/v0/voice/listen/**', route => {
    if (route.request().method() === 'DELETE') return route.fulfill({ status: 204 })
    packets.push(new URL(route.request().url()).searchParams)
    const given = final
    final = null
    return route.fulfill({ json: { candidate: false, pending: false, ...now, final: given } })
  })
  return {
    packets,
    says(partial: string, reopened = false, certain = '') {
      now = { hearing: true, partial, certain, reopened }
    },
    ends(text: string, reopened = false, clear = true) {
      now = quiet
      final = { text, reopened, clear, ms: 20, error: null, endpoint_ms: 448 }
    },
  }
}

/**
 * A chat whose question card waits, answered by the test's own words: the microphone is on,
 * and `did` holds what the page sent since.
 */
async function waitingCard(page: Page, asked: string, screen?: object) {
  await voiceOn(page, { ...VOICE_ON, streaming: true })
  const mic = await listener(page)
  const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
  await page.request.post(`/v0/threads/${id}/messages`, {
    data: { text: asked, client_id: id, voice_input: true, screen },
  })
  await page.goto(`/c/${id}`)
  const did = { messages: [] as object[], answers: [] as object[], again: 0 }
  page.on('request', req => {
    if (isMessage(req)) did.messages.push(req.postDataJSON())
    if (/\/decisions\/[^/]+$/.test(req.url())) did.answers.push(req.postDataJSON())
    if (/\/decisions\/[^/]+\/speech$/.test(req.url())) did.again += 1
  })
  await page.getByRole('button', { name: 'Hold to talk' }).click()
  const dock = page.getByTestId('voice-session')
  await expect(dock).toHaveAttribute('data-voice-state', 'listening')
  await page.waitForTimeout(600) // words begun sooner than half a second after the card are not said to it
  /** Says `words` and waits until the page has heard them. */
  const say = async (words: string, clear = true) => {
    mic.says(words)
    await expect(dock).toHaveAttribute('data-voice-state', 'hearing')
    mic.ends(words, false, clear)
    await expect(dock).not.toHaveAttribute('data-voice-state', 'hearing')
  }
  return { mic, say, did, dock, chat: page.getByRole('main') }
}

const SPOKEN = expect.any(String)

test('a card is answered by voice, and the microphone stays on', async ({ page }) => {
  for (const [words, answer, line] of [
    ['Yeah, go ahead.', 'yes', 'Reminder added'], ['No, thanks.', 'no', 'Not added'],
  ]) {
    const { mic, say, did, dock, chat } = await waitingCard(page, 'Remind me Thursday at four to submit the receipt.')
    await say('Um')
    await say('Hold on.')
    await say(words)
    await expect(chat.getByText(line)).toBeVisible()
    await expect(chat.getByRole('button', { name: 'Add reminder' })).toHaveCount(0)
    await expect(dock).toHaveAttribute('data-voice-state', 'listening')
    expect(did).toEqual({ messages: [], answers: [{ answer, client_id: SPOKEN }], again: 0 })
    expect(mic.packets.some(packet => packet.get('patience') === 'closed'), 'a longer pause ends an answer').toBe(true)
  }
})

test('a long list on the screen gives way to a card that waits, and comes back after the answer', async ({ page }) => {
  await page.setViewportSize({ width: 756, height: 700 })
  const { say, chat } = await waitingCard(page, 'What’s on this month?')
  await say("What's on this month?")
  const island = page.getByRole('region', { name: 'Calendar' })
  const end = () => island.evaluate(section =>
    section.getBoundingClientRect().top + parseFloat((section as HTMLElement).style.getPropertyValue('--island-h')))
  await expect(page.locator('.island-wrap[data-grown]')).toBeVisible()
  const full = await end()
  await say('Remind me Thursday at four to submit the receipt.')
  const card = chat.getByRole('group', { name: 'Add this reminder?' })
  await expect(card).toBeVisible()
  await expect.poll(async () => await end() < (await card.boundingBox())!.y).toBe(true)
  await expect(island.getByText('Dentist').first()).toBeInViewport()
  await page.waitForTimeout(600) // words begun sooner were not said to it
  await say('No.')
  await expect(chat.getByText('Not added')).toBeVisible()
  await expect.poll(end).toBe(full)
})

test('what is said to a card besides yes and no is a message', async ({ page }) => {
  const { say, did, chat } = await waitingCard(page, 'Remind me Thursday at four to submit the receipt.')
  await say('Make it five instead.')
  await expect(chat.getByText('5:00 PM')).toBeVisible()
  expect(did.answers).toEqual([])
  expect(did.messages).toMatchObject([{ text: 'Make it five instead.', voice_input: true, speak: true }])
  expect(did.messages[0]).not.toHaveProperty('open', true)
  await expect(chat.getByRole('button', { name: 'Add reminder' })).toHaveCount(1)
})

test('what may have been a cough is no yes: the card is asked aloud again, once', async ({ page }) => {
  const { say, did, chat } = await waitingCard(page, 'Remind me Thursday at four to submit the receipt.')
  const missed = page.getByText("Didn't catch that.")
  await say('Yeah.', false)
  await expect(missed).toBeVisible()
  await expect.poll(() => did.again).toBe(1)
  await say('Okay.', false)
  await say('Ha ha.', false)
  await expect(chat.getByRole('button', { name: 'Add reminder' })).toBeVisible()
  expect(did).toEqual({ messages: [], answers: [], again: 1 })
  await say('Yeah.')
  await expect(chat.getByText('Reminder added')).toBeVisible()
  await expect(missed).toHaveCount(0)
})

/** A card that waits for a yes to deleting something. */
async function deletingCard(page: Page) {
  const { rows } = await (await page.request.get('/v0/apps/reminders/items?tab=today')).json()
  return waitingCard(page, 'Delete reminder 1', {
    app: 'reminders', what: { tab: 'today' }, open: null,
    rows: rows.map(({ ref, pos }: { ref: object; pos: number }) => ({ ref, pos })),
  })
}

const PRESS_IT = 'Press the button on the card for this one.'

test('a card that deletes takes a press for a spoken yes; a spoken no is enough', async ({ page }) => {
  const { say, did, chat } = await deletingCard(page)
  await say('Yes, delete it.')
  await expect(page.getByText(PRESS_IT)).toBeVisible()
  await expect.poll(() => did.again).toBe(1)
  await expect(chat.getByRole('button', { name: 'Delete reminder' })).toBeVisible()
  expect(did).toEqual({ messages: [], answers: [], again: 1 })
  await say('No.')
  await expect(chat.getByText('Not deleted')).toBeVisible()
  expect(did.answers).toEqual([{ answer: 'no', client_id: SPOKEN }])
})

test('a card that deletes takes a press for a typed yes; a typed no is enough', async ({ page }) => {
  const { did, chat } = await deletingCard(page)
  await page.getByRole('button', { name: 'Hands-free is on. Click to turn it off' }).click()
  const field = page.getByLabel('Message Splash')
  await field.fill('Yes')
  await field.press('Enter')
  await expect(page.getByText(PRESS_IT)).toBeVisible()
  await expect(chat.getByRole('button', { name: 'Delete reminder' })).toBeVisible()
  await expect(field).toHaveValue('')
  await field.fill('No')
  await field.press('Enter')
  await expect(chat.getByText('Not deleted')).toBeVisible()
  expect(did).toEqual({ messages: [], answers: [{ answer: 'no' }], again: 0 })
})

test('a typed yes answers the card, silently', async ({ page }) => {
  const { did, chat, dock } = await waitingCard(page, 'Remind me Thursday at four to submit the receipt.')
  await page.getByRole('button', { name: 'Hands-free is on. Click to turn it off' }).click()
  await expect(dock).toHaveCount(0)
  const field = page.getByLabel('Message Splash')
  await field.fill('yes please')
  await field.press('Enter')
  await expect(chat.getByText('Reminder added')).toBeVisible()
  await expect(field).toHaveValue('')
  await expect(field).toBeFocused()
  expect(did).toEqual({ messages: [], answers: [{ answer: 'yes' }], again: 0 })
})

test('words begun as the card came were not said to it', async ({ page }) => {
  await voiceOn(page, { ...VOICE_ON, streaming: true })
  const mic = await listener(page)
  const answers: object[] = []
  page.on('request', req => { if (/\/decisions\/[^/]+$/.test(req.url())) answers.push(req.postDataJSON()) })
  const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
  await page.goto(`/c/${id}`)
  await page.getByRole('button', { name: 'Hold to talk' }).click()
  const dock = page.getByTestId('voice-session')
  await expect(dock).toHaveAttribute('data-voice-state', 'listening')
  const came = page.evaluate(() => new Promise<void>(resolve => {
    new MutationObserver((_, watch) => {
      if (![...document.querySelectorAll('main button')].some(button => button.textContent === 'Add reminder')) return
      watch.disconnect()
      resolve()
    }).observe(document.body, { childList: true, subtree: true })
  }))
  mic.says('Remind me Thursday at four to submit the receipt')
  await expect(dock).toHaveAttribute('data-voice-state', 'hearing')
  mic.ends('Remind me Thursday at four to submit the receipt.')
  await came
  mic.says('Yes')
  await expect(dock).toHaveAttribute('data-voice-state', 'hearing')
  mic.ends('Yes.')
  await expect(dock).not.toHaveAttribute('data-voice-state', 'hearing')
  await page.waitForTimeout(600)
  const card = page.getByRole('main').getByRole('button', { name: 'Add reminder' })
  await expect(card).toBeVisible()
  expect(answers).toEqual([])
  mic.says('Yes')
  await expect(dock).toHaveAttribute('data-voice-state', 'hearing')
  mic.ends('Yes.')
  await expect(card).toHaveCount(0)
  expect(answers).toMatchObject([{ answer: 'yes' }])
})

for (const place of ['a chat', 'the new-chat screen', 'a private chat'] as const) {
  test(`what is being said is read along, in ${place}`, async ({ page }) => {
    await voiceOn(page, { ...VOICE_ON, streaming: true })
    const mic = await listener(page)
    const ahead: unknown[] = []
    page.on('request', req => { if (req.url().endsWith('/v0/ahead')) ahead.push(req.postDataJSON()) })
    let id: string | null = null
    if (place !== 'the new-chat screen') id = (await (await page.request.post('/v0/threads')).json()).thread_id
    if (place === 'a private chat') {
      await page.route('**/v0/private', route => route.request().method() === 'POST'
        ? route.fulfill({ status: 201, json: { thread_id: id, token: 'sample' } }) : route.fulfill({ status: 204 }))
    }
    await page.goto(place === 'a chat' ? `/c/${id}` : '/today')
    if (place === 'a private chat') {
      await page.getByRole('navigation', { name: 'Conversations' })
        .getByRole('button', { name: 'Start private chat' }).click()
      await expect(page.getByRole('heading', { name: 'What’s on your mind?' })).toBeVisible()
    }
    await page.getByRole('button', { name: 'Hold to talk' }).click()
    const dock = page.getByTestId('voice-session')
    await expect(dock).toHaveAttribute('data-voice-state', 'listening')
    expect(ahead).toEqual([])

    mic.says('Tell me')
    await expect(dock).toContainText('Tell me')
    mic.says('Tell me something slow and long', false, 'Tell me something slow')
    await expect(dock).toContainText('slow and long')
    const message = page.waitForRequest(isMessage)
    mic.ends('Tell me something slow and long')
    const sent = (await message).postDataJSON()
    expect(ahead).toEqual(place === 'a private chat' ? [] : [
      { thread_id: id, text: '', screen: sent.screen },
      { thread_id: id, text: 'Tell me something slow', screen: sent.screen },
    ])
  })
}

for (const place of ['a chat', 'a private chat', 'the new-chat screen'] as const) {
  test(`two halves of a thought are one message with one answer, in ${place}`, async ({ page }) => {
    const first = 'Tell me something slow, and'
    const whole = 'Tell me something slow, and make it about the sea'
    await voiceOn(page, { ...VOICE_ON, streaming: true })
    const mic = await listener(page)
    const sent: { text: string; open?: boolean }[] = []
    const asked: string[] = []
    page.on('request', req => {
      if (isMessage(req)) sent.push(req.postDataJSON())
      if (req.url().endsWith('/take-back')) asked.push(req.url())
    })
    let id = ''
    if (place !== 'the new-chat screen') id = (await (await page.request.post('/v0/threads')).json()).thread_id
    if (place === 'a private chat') {
      await page.route('**/v0/private', route => route.request().method() === 'POST'
        ? route.fulfill({ status: 201, json: { thread_id: id, token: 'sample' } }) : route.fulfill({ status: 204 }))
    }
    await page.goto(place === 'a chat' ? `/c/${id}` : '/today')
    if (place === 'a private chat') {
      await page.getByRole('navigation', { name: 'Conversations' })
        .getByRole('button', { name: 'Start private chat' }).click()
      await expect(page.getByRole('heading', { name: 'What’s on your mind?' })).toBeVisible()
    }
    await page.getByRole('button', { name: 'Hold to talk' }).click()
    const dock = page.getByTestId('voice-session')
    await expect(dock).toHaveAttribute('data-voice-state', 'listening')

    // The first half goes out at the pause, and its answer begins.
    mic.says(first)
    await expect(dock).toContainText(first)
    mic.ends(first)
    const chat = page.getByRole('main')
    const bubble = chat.locator('.bg-bubble')
    await expect(bubble).toHaveText([first])
    await expect(chat.locator('.answer')).toContainText('Part 1.')
    await expect(dock).toHaveAttribute('data-voice-state', 'speaking')
    await bubble.evaluate(el => {
      Object.assign(window, { bubble: el, entries: 0 })
      el.addEventListener('transitionrun', () => { (window as unknown as { entries: number }).entries++ })
    })

    // The person goes on: the same bubble grows, and nothing of that answer stays.
    mic.says('make it')
    await expect(bubble).toHaveText([first + ' make it'])
    await expect(chat.locator('.answer')).toHaveCount(0)
    await expect(dock).toHaveAttribute('data-voice-state', 'hearing')
    await expect(dock).not.toContainText('make it')
    await expect.poll(() => mic.packets.filter(packet => packet.get('reopen') === 'true').length).toBe(1)
    mic.says(first + ' make it about', true)
    await expect(bubble).toHaveText([first + ' make it about'])
    expect(sent).toHaveLength(1)
    mic.ends(whole, true)
    await expect(bubble).toHaveText([whole])
    await expect(chat.locator('.answer')).toHaveCount(1)
    await expect(chat.locator('.answer')).toContainText('Part 1.')
    expect(sent.map(({ text, open }) => [text, open])).toEqual([[first, true], [whole, true]])
    expect(asked).toHaveLength(1)
    expect(mic.packets.every(packet => packet.get('patience') === 'open')).toBe(true)
    expect(await bubble.evaluate(el => {
      const page = window as unknown as { bubble: Element; entries: number }
      return [page.bubble === el, page.entries]
    }), 'the same element, which never came in again').toEqual([true, 0])
    if (!id) id = new URL(page.url()).pathname.split('/').at(-1)!
    const { turns } = await (await page.request.get(`/v0/threads/${id}`)).json()
    expect(turns.map((turn: { user: string }) => turn.user)).toEqual([whole])
  })
}

test('the exchange before stays on the screen as a message that waited for its answer goes out', async ({ page }) => {
  // An answer that is not spoken stands from its first words drawn.
  await page.request.put('/v0/settings', { data: { spoken_replies: 'never' } })
  await voiceOn(page, { ...VOICE_ON, streaming: true })
  const mic = await listener(page)
  const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
  await page.goto(`/c/${id}`)
  await page.getByRole('button', { name: 'Hold to talk' }).click()
  const dock = page.getByTestId('voice-session')
  await expect(dock).toHaveAttribute('data-voice-state', 'listening')
  const say = async (words: string) => {
    mic.says(words)
    await expect(dock).toHaveAttribute('data-voice-state', 'hearing')
    mic.ends(words)
  }
  const answers = page.getByRole('main').locator('.answer')
  await say('Tell me something slow')
  await expect(answers).toContainText('Part 1.')
  // Your messages in every frame from here on.
  await page.evaluate(() => {
    const seen: string[] = []
    Object.assign(window, { seen })
    const look = () => {
      const now = [...document.querySelectorAll('main .bg-bubble')].map(one => one.textContent).join(' | ')
      if (seen.at(-1) !== now) seen.push(now)
      requestAnimationFrame(look)
    }
    look()
  })
  await say('And what comes then?')
  await expect(answers).toHaveCount(2, { timeout: 20_000 })
  await expect(page.getByRole('button', { name: 'Copy answer' })).toHaveCount(2, { timeout: 20_000 })
  expect(await page.evaluate(() => (window as unknown as { seen: string[] }).seen))
    .toEqual(['Tell me something slow', 'Tell me something slow | And what comes then?'])
})

/** `/v0/voice` and `/v0/features` of a backend whose voice is where `at()` says. */
async function voiceSwitchable(page: Page, at: () => 'ready' | 'off' | 'away') {
  await page.route('**/v0/voice', (route) =>
    route.fulfill({
      json: at() === 'ready' ? VOICE_ON : { ...VOICE_ON, listen: false, speak: false, state: at() },
    }),
  )
  await page.route('**/v0/features', (route) =>
    route.fulfill({
      json: { ...VOICE_READY, voice: { installed: true, on: at() !== 'off', state: at() } },
    }),
  )
}

test('hands-free ends, its microphone closed, when voice is switched off', async ({ page }) => {
  let state: 'ready' | 'off' = 'ready'
  await voiceSwitchable(page, () => state)
  await page.route('**/v0/features/voice', (route) => {
    state = route.request().postDataJSON().on ? 'ready' : 'off'
    return route.fulfill({
      json: { ...VOICE_READY, voice: { installed: true, on: state === 'ready', state } },
    })
  })
  // Each microphone the page opens is kept where the test can see whether it is on.
  await page.addInitScript(() => {
    const opened: MediaStream[] = []
    Object.assign(window, { openedMicrophones: opened })
    const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      const stream = await open(constraints)
      opened.push(stream)
      return stream
    }
  })
  const live = () =>
    page.evaluate(
      () =>
        (window as unknown as { openedMicrophones: MediaStream[] }).openedMicrophones.filter(
          (stream) => stream.getTracks()[0].readyState === 'live',
        ).length,
    )
  await page.goto('/')
  await page.getByRole('button', { name: 'Hold to talk' }).click()
  await expect(page.getByRole('button', { name: 'Hands-free is on. Click to turn it off' })).toBeVisible()
  await expect(page.getByTestId('voice-session')).toContainText('Listening')
  await expect.poll(live).toBeGreaterThan(0)

  await page.getByRole('navigation', { name: 'Conversations' }).getByRole('button', { name: 'Settings' }).click()
  const settings = page.getByRole('dialog', { name: 'Settings' })
  const toggle = settings.getByRole('switch', { name: 'Voice chat', exact: true })
  await settings.getByRole('button', { name: 'Voice', exact: true }).click()
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  await page.keyboard.press('Escape')

  await expect(page.getByRole('button', { name: /^Hands-free|^Hold to talk/ })).toHaveCount(0)
  await expect(page.getByText('Hands-free is on', { exact: false })).toHaveCount(0)
  await expect.poll(live).toBe(0)
})

test('a clip refused because voice is off is no error: the microphone goes', async ({ page }) => {
  let state: 'ready' | 'away' = 'ready'
  await voiceSwitchable(page, () => state)
  await page.route('**/v0/voice/transcribe', (route) => {
    state = 'away'
    return route.fulfill({ status: 409, json: { error: 'voice_off' } })
  })
  await page.goto('/')
  await page.getByRole('button', { name: 'Hold to talk' }).focus()
  await page.keyboard.down(' ')
  await expect(page.getByRole('button', { name: 'Listening' })).toBeVisible()
  await page.waitForTimeout(600) // held past the shortest hold
  await page.keyboard.up(' ')
  await expect(page.getByRole('button', { name: /^Hold to talk|^Listening/ })).toHaveCount(0)
  // Read at once before a notice could clear. Today announces notifications separately.
  expect(await page.locator('.composer-dock [aria-live="polite"]').allTextContents()).toEqual([''])
})

test.describe("a spoken response's beat", () => {
  /** How the stand-in's words begin: the inbox summed up, and its long answer. */
  const SUMMARY = 'Two of the five'
  const LONG = 'Part 1.'
  /** The stand-in's: the long answer begins this long after the message (`FIRST_SIGN_MS`). */
  const WORDS_MS = 800
  /** The page's longest wait for the sound (`SYNC_BOUND_MS`). */
  const BOUND_MS = 1200

  /**
   * Types `message` in a chat already open, with spoken replies "Always", so its answer is
   * read aloud, watching for the words `line`; the page's time as it is sent. (Sent from the new-chat screen against the
   * dev server, its speech stream was seen to be let go of at once, its cause not looked into.)
   */
  async function sendSpoken(page: Page, message: string, line: string): Promise<number> {
    await voiceOn(page)
    await watchBeat(page, line)
    await page.request.put('/v0/settings', { data: { spoken_replies: 'always' } })
    const { thread_id: id } = await (await page.request.post('/v0/threads')).json()
    await page.goto(`/c/${id}`)
    // the page knows the backend speaks, and that answers are read aloud
    await expect(page.getByRole('button', { name: 'Hold to talk' })).toBeVisible()
    await page.getByRole('navigation', { name: 'Conversations' }).getByRole('button', { name: 'Settings' }).click()
    const voice = page.getByRole('dialog', { name: 'Settings' }).getByRole('region', { name: 'Voice' })
    await page.getByRole('dialog', { name: 'Settings' }).getByRole('button', { name: 'Voice', exact: true }).click()
    await expect(voice.getByRole('button', { name: /^Spoken replies / })).toHaveAccessibleName('Spoken replies Always')
    await page.keyboard.press('Escape')
    const field = page.getByLabel('Message Splash')
    await field.fill(message)
    const asked = page.waitForRequest(isMessage)
    const sent = await page.evaluate(() => performance.now())
    await field.press('Enter')
    expect((await asked).postDataJSON().speak, 'the answer is read aloud').toBe(true)
    return sent
  }

  test('the island opens as it comes, and the words are drawn in the frame their sound starts in', async ({ page }) => {
    await sendSpoken(page, `Summarise my inbox ${Date.now()}`, SUMMARY)
    await expect(page.getByRole('main').locator('.answer')).toContainText(SUMMARY)
    await expect.poll(async () => (await beatSeen(page)).sounds.length).toBeGreaterThan(0)
    const { island, line, sounds } = await beatSeen(page)
    expect(line!.at - island!.at, 'the island waits for no word').toBeGreaterThan(100)
    expect(Math.abs(sounds[0].frame - line!.frame), 'frames between the words and the sound').toBeLessThanOrEqual(1)
  })

  test('the words wait for their sound at most the bound, then go without it', async ({ page }) => {
    // The answer is still being written long after the bound and its late sound
    // (`VOICE_LATE_MS` after its first words): its end lets go of nothing before them.
    const sent = await sendSpoken(page, `A slow one, late voice ${Date.now()}`, LONG)
    await expect.poll(async () => (await beatSeen(page)).sounds.length, { timeout: 10_000 }).toBeGreaterThan(0)
    const { line, sounds } = await beatSeen(page)
    expect(line!.at - sent, 'held for the sound').toBeGreaterThan(WORDS_MS + BOUND_MS - 300)
    expect(line!.at - sent, 'let go at the bound').toBeLessThan(WORDS_MS + BOUND_MS + 600)
    expect(sounds[0].at - line!.at, 'not waiting for the late sound').toBeGreaterThan(800)
  })
})
