import type { Page } from '@playwright/test'
import { expect, test, VOICE_ON, voiceOn } from './fixtures'

// Chromium touch input, fake microphone and the local stand-in only.
test.skip(({ browserName }) => browserName !== 'chromium', 'Requires Chromium fake devices and CDP touch input')

test.use({
  viewport: { width: 390, height: 844 },
  hasTouch: true,
  isMobile: true,
  permissions: ['microphone'],
  launchOptions: {
    args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream', '--mute-audio'],
  },
})

const mic = (page: Page) => page.getByRole('button', { name: /^Hold to talk/ })
const free = (page: Page) => page.getByRole('button', { name: /^Hands-free is on/ })

async function phone(page: Page, delay = false, streaming = false) {
  await voiceOn(page, { ...VOICE_ON, streaming })
  await page.addInitScript((delay) => {
    const tracks: MediaStreamTrack[] = []
    const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    const gate = new Promise<void>((resolve) => {
      window.addEventListener('release-device', () => resolve(), { once: true })
    })
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      const stream = await open(constraints)
      tracks.push(...stream.getTracks())
      if (delay) await gate
      return stream
    }
    Object.assign(window, { tracks })
  }, delay)
  await page.goto('/')
  await expect(mic(page)).toBeVisible()
}

const tracks = (page: Page) =>
  page.evaluate(() =>
    (window as unknown as { tracks: MediaStreamTrack[] }).tracks.map((track) => track.readyState),
  )

async function press(page: Page) {
  const session = await page.context().newCDPSession(page)
  const { x, y, width, height } = (await mic(page).boundingBox())!
  await session.send('Input.dispatchTouchEvent', {
    type: 'touchStart',
    touchPoints: [{ x: x + width / 2, y: y + height / 2 }],
  })
  return async () => {
    await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await session.detach()
  }
}

test('a long touch released before the device is ready never enables hands-free', async ({ page }) => {
  await phone(page, true)
  const release = await press(page)
  await expect.poll(() => tracks(page)).toEqual(['live'])
  await page.waitForTimeout(500) // a deliberate hold, longer than the 300 ms tap threshold
  await release()
  await page.evaluate(() => window.dispatchEvent(new Event('release-device')))
  await expect(page.getByText("Didn't catch that.", { exact: true })).toBeVisible()
  await expect(mic(page)).toBeEnabled()
  await expect.poll(() => tracks(page)).toEqual(['ended'])
  await expect(free(page)).toHaveCount(0)
})

test('a touch tap opens hands-free and hiding the page closes the microphone', async ({ page }) => {
  await phone(page)
  await mic(page).tap()
  await expect(free(page)).toBeVisible()
  await expect.poll(() => tracks(page)).toContain('live')
  await page.screenshot({ path: test.info().outputPath('hands-free.png') })
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: true })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await expect.poll(() => tracks(page)).not.toContain('live')
  await expect(mic(page)).toBeEnabled()
})

test('hiding and returning during a delayed tap cannot switch listening on later', async ({ page }) => {
  await phone(page, true)
  await mic(page).tap()
  await expect.poll(() => tracks(page)).toEqual(['live'])
  await page.evaluate(() => {
    for (const value of [true, false]) {
      Object.defineProperty(document, 'hidden', { configurable: true, value })
      document.dispatchEvent(new Event('visibilitychange'))
    }
    window.dispatchEvent(new Event('release-device'))
  })
  await expect(mic(page)).toBeEnabled()
  await expect.poll(() => tracks(page)).toEqual(['ended'])
})

test('a stale permission check cannot open a microphone after a tap and hide', async ({ page }) => {
  await phone(page)
  await page.evaluate(() => {
    const query = navigator.permissions.query.bind(navigator.permissions)
    navigator.permissions.query = async (options) => {
      if (options.name === 'microphone') {
        document.body.dataset.checkingMic = 'yes'
        await new Promise<void>((resolve) => window.addEventListener('resume-check', () => resolve(), { once: true }))
      }
      return query(options)
    }
  })
  await mic(page).tap()
  await expect(page.locator('body')).toHaveAttribute('data-checking-mic', 'yes')
  await page.evaluate(() => {
    for (const value of [true, false]) {
      Object.defineProperty(document, 'hidden', { configurable: true, value })
      document.dispatchEvent(new Event('visibilitychange'))
    }
    window.dispatchEvent(new Event('resume-check'))
  })
  await expect(mic(page)).toBeEnabled()
  expect(await tracks(page)).toEqual([])
  await expect(free(page)).toHaveCount(0)
})

test('hands-free follows the conversation screen until another tap turns it off', async ({ page }) => {
  let completed = false
  await page.route('**/v0/voice/listen/**', route => {
    const req = route.request()
    if (req.method() === 'DELETE') return route.fulfill({ status: 204 })
    const finish = new URL(req.url()).searchParams.get('finish') === 'true'
    const final = finish && !completed
      ? { text: 'Show my reminders', reopened: false, ms: 20, error: null }
      : null
    if (final) completed = true
    return route.fulfill({ json: {
      candidate: false, hearing: !completed, partial: completed ? '' : 'Show my reminders',
      pending: false, final,
    } })
  })
  await phone(page, false, true)
  await mic(page).tap()
  await expect(free(page)).toBeVisible()
  const session = page.getByTestId('voice-session')
  const field = page.getByLabel('Message Splash')
  await expect(field).toBeHidden()
  await expect(session).toHaveAttribute('data-voice-state', 'hearing')
  await expect(session).toContainText('Show my reminders')
  await page.screenshot({ path: test.info().outputPath('hands-free.png') })
  await session.getByRole('button', { name: 'Finish' }).tap()
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(field).toBeHidden()
  await expect(free(page)).toBeVisible()
  await expect(session).toHaveAttribute('data-voice-state', 'thinking')
  await expect.poll(() => session.getAttribute('data-voice-state'), {
    intervals: [60], timeout: 10000,
  }).toBe('speaking')
  await session.getByRole('button', { name: 'Interrupt' }).tap()
  await expect(session).toHaveAttribute('data-voice-state', 'listening')
  await expect.poll(() => tracks(page)).toContain('live')
  await free(page).tap()
  await expect.poll(() => tracks(page)).not.toContain('live')
  await expect(mic(page)).toBeEnabled()
  await expect(field).toBeVisible()
})

for (const hidden of [false, true]) {
  test(hidden ? 'hiding a review cancels the mic restart' : 'a message read over first resumes hands-free in the new chat', async ({ page }) => {
    const phrases = [
      { text: 'Uh.', reopened: false, ms: 8, error: null },
      { text: 'Mm.', reopened: false, ms: 7, error: null },
      { text: 'My name is Rain', reopened: false, ms: 11, error: null },
    ]
    await page.route('**/v0/voice/listen/**', route => {
      const req = route.request()
      if (req.method() === 'DELETE') return route.fulfill({ status: 204 })
      const final = phrases.shift() ?? null
      return route.fulfill({ json: { candidate: false, hearing: false, partial: '', pending: false, final } })
    })
    await page.request.put('/v0/settings', { data: { review_voice: true } })
    await phone(page, false, true)
    const sent: unknown[] = []
    page.on('request', req => {
      if (req.method() === 'POST' && req.url().endsWith('/messages')) sent.push(req.postDataJSON())
    })
    await mic(page).tap()
    const review = page.getByLabel('Review your message')
    await expect(review).toHaveValue('My name is Rain')
    await expect.poll(() => tracks(page)).toEqual(['ended'])
    const notice = page.getByText('Mic paused. Send to resume hands-free.')
    await expect(notice).toBeVisible()
    if (hidden) {
      await page.evaluate(() => window.dispatchEvent(new Event('splash-window-hidden')))
      await expect(notice).toBeHidden()
    }
    await review.fill('My name is Ray')
    expect(sent).toEqual([])
    await page.getByRole('button', { name: 'Send message' }).tap()
    await expect(page).toHaveURL(/\/c\/[^/]+$/)
    await expect.poll(() => sent.length).toBe(1)
    expect(sent[0]).toMatchObject({ text: 'My name is Ray', voice_input: true, speak: true })
    if (!hidden) {
      await expect(free(page)).toBeVisible()
      await expect(page.getByLabel('Message Splash')).toBeHidden()
      await expect.poll(() => tracks(page)).toEqual(['ended', 'live'])
      await expect(page.getByTestId('voice-session')).toHaveAttribute('data-voice-state', 'listening', { timeout: 15000 })
      await free(page).tap()
    }
    await expect(page.getByLabel('Message Splash')).toBeVisible()
    await expect.poll(() => tracks(page)).toEqual(hidden ? ['ended'] : ['ended', 'ended'])
    expect(sent).toHaveLength(1)
  })
}

test('a spoken touch hold submits just one clip and stops listening', async ({ page }) => {
  let clips = 0
  await page.route('**/v0/voice/transcribe', async (route) => {
    clips++
    await route.fulfill({ json: { text: 'Show my reminders', ms: 5 } })
  })
  await phone(page)
  const release = await press(page)
  await expect(page.getByRole('button', { name: 'Listening' })).toBeVisible()
  await page.waitForTimeout(500)
  const message = page.waitForRequest((req) => req.method() === 'POST' && req.url().endsWith('/messages'))
  await release()
  expect((await message).postDataJSON()).toMatchObject({ text: 'Show my reminders', speak: true })
  await expect(mic(page)).toBeEnabled()
  await expect.poll(() => tracks(page)).toEqual(['ended'])
  expect(clips).toBe(1)
})

test('a video pauses posting, a waiting message can be removed, and Cancel releases the rest once', async ({ page }) => {
  const sent: string[] = []
  page.on('request', (req) => {
    if (req.method() === 'POST' && req.url().endsWith('/messages')) sent.push(req.postDataJSON().text)
  })
  const say = async (text: string) => {
    await page.getByLabel('Message Splash').fill(text)
    await page.getByRole('button', { name: 'Send', exact: true }).tap()
  }

  await page.goto('/')
  const video = 'Video of a waterfall 8 seconds hold'
  await say(video)
  await expect(page.getByText("Splash pauses everything else until it's done.")).toBeVisible()
  await page.getByRole('button', { name: 'Make video' }).tap()
  const tile = page.getByRole('group', { name: 'A video being made' })
  await expect(tile).toBeVisible()
  await expect(page.getByPlaceholder('Message Splash: it waits for the video')).toBeVisible()
  await say('Drop this')
  await say('Keep this')
  await expect(page.getByText('2 messages, sent when the video is done')).toBeVisible()
  await page.getByRole('button', { name: 'Remove: Drop this' }).tap()
  await expect(page.getByRole('button', { name: 'Remove: Keep this' })).toBeVisible()
  expect(sent).toEqual([video])
  await page.screenshot({ path: test.info().outputPath('video-wait.png') })
  await tile.getByRole('button', { name: 'Cancel' }).tap()
  await expect.poll(() => sent, { timeout: 10_000 }).toEqual([video, 'Keep this'])
  await expect(page.getByText('Video not made')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Remove: Keep this' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Send', exact: true })).toBeVisible()
  expect(sent).toEqual([video, 'Keep this'])
})


test('losing the microphone during a hold drops the partial message and permits a new tap', async ({ page }) => {
  const posts: string[] = []
  page.on('request', (req) => {
    if (req.method() === 'POST' && /\/(transcribe|messages)$/.test(req.url())) posts.push(req.url())
  })
  await phone(page)
  const release = await press(page)
  await expect(page.getByRole('button', { name: 'Listening' })).toBeVisible()
  await page.waitForTimeout(400) // past the point at which a normal release would submit
  await page.evaluate(() => {
    const [track] = (window as unknown as { tracks: MediaStreamTrack[] }).tracks
    track.stop()
    // A device unplugged by the system also fires ended. Scripted stop alone doesn't.
    track.dispatchEvent(new Event('ended'))
  })
  await release()
  await expect(mic(page)).toBeEnabled()
  expect(posts).toEqual([])
  await expect(page.getByText('Microphone disconnected. Select a microphone and try again.')).toBeVisible()
  await mic(page).tap()
  await expect(free(page)).toBeVisible()
  await free(page).tap()
  await expect.poll(() => tracks(page)).not.toContain('live')
})

test('a refused microphone and an unavailable device give different recovery steps', async ({ page }) => {
  await voiceOn(page)
  await page.addInitScript(() => {
    const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    const failures = ['NotAllowedError', 'NotFoundError']
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      const name = failures.shift()
      if (name) throw new DOMException('Microphone unavailable', name)
      return open(constraints)
    }
  })
  await page.goto('/')
  await mic(page).tap()
  await expect(page.getByText(/Allow Splash to use the microphone/)).toBeVisible()
  await mic(page).tap()
  await expect(page.getByText("Couldn't start the microphone. Check your device and try again.")).toBeVisible()
  await expect(page.getByText(/Allow Splash to use the microphone/)).toHaveCount(0)
  await page.screenshot({ path: test.info().outputPath('mic-unavailable.png') })
  await mic(page).tap()
  await expect(free(page)).toBeVisible()
  await free(page).tap()
  await expect(mic(page)).toBeEnabled()
})

test('a failed video releases the composer and explains the failure', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel('Message Splash').fill('Video of a waterfall 8 seconds fail')
  await page.getByRole('button', { name: 'Send', exact: true }).tap()
  await page.getByRole('button', { name: 'Make video' }).tap()
  await expect(page.getByText('Video not made')).toBeVisible({ timeout: 10_000 })
  await expect(page.getByText(/I couldn't make that video/)).toBeVisible()
  await expect(page.getByPlaceholder('Message Splash', { exact: true })).toBeVisible()
  await page.getByLabel('Message Splash').fill('Show my reminders')
  const sent = page.waitForRequest((req) => req.method() === 'POST' && req.url().endsWith('/messages'))
  await page.getByRole('button', { name: 'Send', exact: true }).tap()
  expect((await sent).postDataJSON().text).toBe('Show my reminders')
})

test('an unplayable completed video retries the file without asking for another video', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 })
  const requests: string[] = []
  page.on('request', (req) => {
    if (req.method() === 'POST') requests.push(req.url())
  })
  await page.goto('/')
  await page.getByLabel('Message Splash').fill('Video of a fountain 8 seconds')
  await page.getByRole('button', { name: 'Send', exact: true }).tap()
  await page.getByRole('button', { name: 'Make video' }).tap()
  const tile = page.getByRole('group', { name: 'A video', exact: true })
  await expect(tile).toBeVisible({ timeout: 15_000 })
  // The stand-in supplies an incomplete MP4. No real file is played.
  const retry = tile.getByRole('button', { name: 'Retry video' })
  await expect(retry).toBeVisible()
  expect((await retry.boundingBox())!.height).toBeGreaterThanOrEqual(44)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await page.screenshot({ path: test.info().outputPath('video-unavailable.png') })
  const before = requests.length
  const retryFile = page.waitForRequest((req) => req.method() === 'GET' && req.url().includes('/attachments/'))
  await retry.tap()
  await retryFile
  await expect(retry).toBeVisible()
  expect(requests.slice(before)).toEqual([])
})

test('a lost device at hands-free startup never shows a dead microphone as listening', async ({ page }) => {
  await voiceOn(page)
  await page.addInitScript(() => {
    const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    let unplugged = false
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      const stream = await open(constraints)
      // Both capture modes use the same constraints. Lose that device
      // before its ended listener can be installed, then allow the next tap.
      const audio = constraints?.audio
      if (!unplugged && typeof audio === 'object' && audio.echoCancellation === true) {
        unplugged = true
        stream.getTracks().forEach((track) => track.stop())
      }
      return stream
    }
  })
  await page.goto('/')
  await mic(page).tap()
  await expect(page.getByText("Couldn't start the microphone. Check your device and try again.")).toBeVisible()
  await expect(free(page)).toHaveCount(0)
  await mic(page).tap()
  await expect(free(page)).toBeVisible()
  await free(page).tap()
  await expect(mic(page)).toBeEnabled()
})

// System interruptions can mute a track without ending it. A temporary
// loss must not turn a half sentence into a message or resume in silence.
for (const mode of ['hold', 'hands-free']) {
  test('a temporary mute stops an active ' + mode + ' without posting anything', async ({ page }) => {
    const sent: string[] = []
    page.on('request', (request) => {
      if (request.method() === 'POST' && /\/(transcribe|messages)$/.test(request.url())) sent.push(request.url())
    })
    await phone(page)
    const release = mode === 'hold' ? await press(page) : null
    if (release) {
      await expect(page.getByRole('button', { name: 'Listening' })).toBeVisible()
      await page.waitForTimeout(400)
    } else {
      await mic(page).tap()
      await expect(free(page)).toBeVisible()
    }
    await page.evaluate(() => {
      const track = (window as unknown as { tracks: MediaStreamTrack[] }).tracks.at(-1)!
      Object.defineProperty(track, 'muted', { configurable: true, value: true })
      track.dispatchEvent(new Event('mute'))
      Object.defineProperty(track, 'muted', { configurable: true, value: false })
      track.dispatchEvent(new Event('unmute'))
    })
    await release?.()
    await expect(page.getByText(/Microphone muted/)).toBeVisible()
    await expect(mic(page)).toBeEnabled()
    await expect.poll(() => tracks(page)).not.toContain('live')
    await mic(page).tap()
    await expect(free(page)).toBeVisible()
    await free(page).tap()
    await expect(mic(page)).toBeEnabled()
    expect(sent).toEqual([])
  })
}

for (const hide of [false, true]) {
  test('hands-free starting muted ' + (hide ? 'stays off across a hide' : 'waits for the device'), async ({ page }) => {
    await page.addInitScript(() => {
      const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
      navigator.mediaDevices.getUserMedia = async (constraints) => {
        const stream = await open(constraints)
        const audio = constraints?.audio
        if (typeof audio === 'object' && audio.echoCancellation === true) {
          const track = stream.getAudioTracks()[0]
          Object.defineProperty(track, 'muted', { configurable: true, value: true })
          window.addEventListener('input-ready', () => {
            Object.defineProperty(track, 'muted', { configurable: true, value: false })
            track.dispatchEvent(new Event('unmute'))
          }, { once: true })
        }
        return stream
      }
    })
    await phone(page)
    await mic(page).tap()
    await expect.poll(() => tracks(page)).toEqual(['live'])
    await page.waitForTimeout(170)
    await expect(free(page)).toHaveCount(0)
    if (hide) {
      await page.evaluate(() => {
        for (const value of [true, false]) {
          Object.defineProperty(document, 'hidden', { configurable: true, value })
          document.dispatchEvent(new Event('visibilitychange'))
        }
      })
      await expect.poll(() => tracks(page)).toEqual(['ended'])
    }
    await page.evaluate(() => window.dispatchEvent(new Event('input-ready')))
    if (!hide) {
      await expect(free(page)).toBeVisible()
      expect(await tracks(page)).toEqual(['live'])
      await free(page).tap()
    }
    await expect(mic(page)).toBeEnabled()
    await expect.poll(() => tracks(page)).toEqual(['ended'])
  })
}
