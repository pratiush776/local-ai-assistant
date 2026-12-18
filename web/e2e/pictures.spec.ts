import { crc32, deflateSync } from 'node:zlib'
import type { Page, Request } from '@playwright/test'
import { expect, test } from './fixtures'
import { sse } from '../tests/helpers'

// Pictures in the chat, against the stand-in backend (mock/server.mjs): pasted or dropped
// onto the message box or picked, sent with a message or alone, shown in
// the chat and opened larger; and whatever is attached to Splash's answer, shown.

const WIDTHS = [320, 390, 720, 864, 1024, 1440, 1920]

const main = (page: Page) => page.getByRole('main')
const tray = (page: Page) => page.getByRole('list', { name: 'Attached pictures' })

/** A file as the tests hand it to the page. */
interface FileGiven {
  name: string
  mimeType: string
  buffer: Buffer
}

/** Drops `files` onto the message box, as a person drags them from the desktop. */
async function drop(page: Page, files: FileGiven[]) {
  const box = page.locator('form').filter({ has: page.getByLabel('Message Splash') })
  await box.evaluate(
    (element, given) => {
      const data = new DataTransfer()
      for (const { name, type, bytes } of given) data.items.add(new File([new Uint8Array(bytes)], name, { type }))
      element.dispatchEvent(new DragEvent('drop', { dataTransfer: data, bubbles: true, cancelable: true }))
    },
    files.map(({ name, mimeType, buffer }) => ({ name, type: mimeType, bytes: [...buffer] })),
  )
}

const isMessage = (request: Request) =>
  request.method() === 'POST' && /\/v0\/threads\/[^/]+\/messages$/.test(request.url())

/** A PNG of `width` by `height` pixels, a soft two-colour gradient from `from` to `to` (RGB). */
function png(width: number, height: number, from: number[], to: number[]): Buffer {
  const chunk = (type: string, data: Buffer) => {
    const head = Buffer.alloc(4)
    head.writeUInt32BE(data.length)
    const body = Buffer.concat([Buffer.from(type, 'latin1'), data])
    const crc = Buffer.alloc(4)
    crc.writeUInt32BE(crc32(body))
    return Buffer.concat([head, body, crc])
  }
  const header = Buffer.alloc(13)
  header.writeUInt32BE(width, 0)
  header.writeUInt32BE(height, 4)
  header.set([8, 2, 0, 0, 0], 8) // 8 bits, RGB
  const rows = Buffer.alloc((width * 3 + 1) * height)
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const t = (x / width + y / height) / 2
      const at = y * (width * 3 + 1) + 1 + x * 3
      for (let c = 0; c < 3; c++) rows[at + c] = Math.round(from[c] + (to[c] - from[c]) * t)
    }
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', header),
    chunk('IDAT', deflateSync(rows)),
    chunk('IEND', Buffer.alloc(0)),
  ])
}

const PALETTES = [
  [[214, 134, 26], [120, 60, 30]],
  [[90, 140, 200], [30, 50, 90]],
  [[120, 170, 110], [40, 80, 50]],
  [[200, 120, 150], [90, 40, 70]],
  [[150, 150, 150], [60, 60, 60]],
]

/** The `n` pictures of the tests. */
function pictures(n: number, size: [number, number] = [320, 240]) {
  return PALETTES.slice(0, n).map(([from, to], index) => ({
    name: `picture-${index + 1}.png`,
    mimeType: 'image/png',
    buffer: png(size[0], size[1], from, to),
  }))
}

/** Attaches `files` with a drop and waits until each is uploaded. */
async function attach(page: Page, files: ReturnType<typeof pictures>) {
  await drop(page, files)
  await expect(tray(page).getByRole('listitem')).toHaveCount(files.length)
  await expect(tray(page).locator('[aria-busy="true"]')).toHaveCount(0)
}

/** Sets a file in the page as `window.picture`, for a paste or a drop. */
async function pictureInPage(page: Page) {
  await page.evaluate(async (bytes) => {
    const file = new File([new Uint8Array(bytes)], 'pasted.png', { type: 'image/png' })
    ;(window as unknown as { picture: File }).picture = file
  }, [...png(200, 150, [214, 134, 26], [90, 40, 70])])
}

test('pictures attached on the new-chat screen go into one chat, and send with no text', async ({ page }) => {
  const created: string[] = []
  page.on('request', (request) => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === '/v0/threads') created.push(request.url())
  })
  await page.goto('/')
  await expect(page.getByRole('button', { name: 'Attach pictures' })).toBeVisible()
  await expect(page.locator('input[type="file"]')).toHaveAttribute('accept', 'image/jpeg,image/png,image/webp')
  await expect(page.getByRole('button', { name: 'Send' })).toBeDisabled()

  await attach(page, pictures(2))
  await expect(tray(page).getByRole('img', { name: 'Picture 1' })).toBeVisible()
  // Pictures alone are a message.
  const send = page.getByRole('button', { name: 'Send' })
  await expect(send).toBeEnabled()
  const sent = page.waitForRequest(isMessage)
  await send.click()
  const body = (await sent).postDataJSON()
  expect(body.text).toBe('')
  expect(body.attachments).toHaveLength(2)
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  expect(created).toHaveLength(1)
  expect((await sent).url()).toContain(page.url().split('/c/')[1])

  // Shown at once from this device, then from the backend; no bubble for no text.
  const first = main(page).getByRole('button', { name: 'Picture 1 of 2' })
  await expect(first).toBeVisible()
  await expect(first.locator('img')).toHaveAttribute('src', /^blob:/)
  await expect(main(page).getByRole('button', { name: 'Picture 2 of 2' })).toBeVisible()
  await expect(main(page).locator('.answer')).toContainText('Here is a short answer')
  await expect(first.locator('img')).toHaveAttribute('src', new RegExp(`/v0/threads/[^/]+/attachments/${body.attachments[0]}$`))
  await expect(first.locator('img')).toHaveJSProperty('complete', true)
  expect(await first.locator('img').evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(320)
  await expect(tray(page)).toHaveCount(0)
  // A chat begun with pictures alone is titled so by the backend.
  await expect(
    page.getByRole('navigation', { name: 'Conversations' }).locator('[aria-current="page"]'),
  ).toHaveAccessibleName(/^\[picture\]/)
})

/** Starts a chat with a typed message, and waits for its answer. */
async function startChat(page: Page) {
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await field.fill(`A chat for pictures ${Date.now()}`)
  await field.press('Enter')
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(main(page).getByText('Here is a short answer')).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
}

test('a picture longer than 4096 is drawn at 4096 with support for transparency', async ({ page }) => {
  await page.goto('/')
  const upload = page.waitForRequest(
    (request) => request.method() === 'POST' && /\/v0\/threads\/[^/]+\/attachments$/.test(request.url()),
  )
  await drop(page, [{ name: 'wide.png', mimeType: 'image/png', buffer: png(4200, 1050, [214, 134, 26], [30, 50, 90]) }])
  expect((await upload).headers()['content-type']).toBe('image/webp')
  await expect(tray(page).locator('[aria-busy="true"]')).toHaveCount(0)
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  const picture = main(page).getByRole('img', { name: 'Picture 1 of 1' })
  // Read from the backend once the turn is recorded: what was uploaded, not the file chosen.
  await expect(picture).toHaveAttribute('src', /\/v0\/threads\/[^/]+\/attachments\/[^/]+$/, { timeout: 15_000 })
  await expect.poll(() => picture.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(4096)
  expect(await picture.evaluate((img: HTMLImageElement) => img.naturalHeight)).toBe(1024)
})

test('picked photo and reference keep their order and the selected area from Today to chat', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 })
  await page.goto('/')
  const picker = page.waitForEvent('filechooser')
  await page.getByRole('button', { name: 'Attach pictures' }).click()
  await (await picker).setFiles(pictures(2))
  await expect(tray(page).getByRole('listitem')).toHaveCount(2)
  await expect(tray(page).locator('[aria-busy="true"]')).toHaveCount(0)
  const second = await tray(page).getByRole('img', { name: 'Picture 2' }).getAttribute('src')
  await tray(page).getByRole('button', { name: 'Edit picture 2' }).click({ position: { x: 10, y: 30 } })
  await expect(tray(page).getByRole('img', { name: 'Picture 1' })).toHaveAttribute('src', second!)
  await expect(page.getByRole('button', { name: 'Send' })).toBeDisabled()
  await page.getByRole('button', { name: 'Select area' }).click()
  const area = page.getByRole('dialog').getByRole('img')
  await expect(area).toBeVisible()
  const bounds = (await area.boundingBox())!
  await page.mouse.move(bounds.x + bounds.width * 0.75, bounds.y + bounds.height * 0.8)
  await page.mouse.down()
  await page.mouse.move(bounds.x + bounds.width * 0.2, bounds.y + bounds.height * 0.3)
  await page.mouse.up()
  await page.getByRole('button', { name: 'Use area' }).click()
  await expect(page.getByRole('button', { name: 'Change area' })).toBeVisible()
  await expect(page.getByLabel('Message Splash')).toBeFocused()
  await page.getByLabel('Message Splash').fill('Match the color to the reference')
  const sent = page.waitForRequest(isMessage)
  await page.getByRole('button', { name: 'Send' }).click()
  const body = (await sent).postDataJSON()
  expect(body.edit).toBe(true)
  expect(body.attachments).toHaveLength(2)
  expect(body.region).toHaveLength(4)
  for (const [index, value] of [0.2, 0.3, 0.75, 0.8].entries()) {
    expect(body.region[index]).toBeCloseTo(value, 1)
  }
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(tray(page)).toHaveCount(0)
})

async function openRevisions(page: Page, portrait = false) {
  const id = `revisions-${Date.now()}`
  const picture = (id: string) => ({ id, kind: 'image', media_type: 'image/png' })
  const turns = ['first', 'second'].map((version, i) => ({
    turn_id: version, user: 'Rotate left', user_attachments: i === 0 ? [picture('original')] : [],
    parts: [], reply_attachments: [picture(version)], stopped: null, steps: [],
    jobs: [{
      id: 'job-' + version, kind: 'picture', attachment: picture(version), state: 'done', size: 'small',
      description: 'Rotate left', source_ids: [i === 0 ? 'original' : 'first'],
    }],
  }))
  await page.route(`**/v0/threads/${id}`, route => route.fulfill({ json: {
    thread_id: id, title: 'Revisions', turns, running: false, naming: false, memory: 'pending', deleting: false,
    created_at: new Date().toISOString(), stats: { context_tokens: 100, window_tokens: 16384, turns: 2, summaries: 0 },
  } }))
  await page.route(`**/v0/threads/${id}/attachments/*`, route => route.fulfill({
    contentType: 'image/png', body: png(portrait ? 512 : 240, portrait ? 768 : 180, [90, 140, 200], [30, 50, 90]),
  }))
  const requests: string[] = []
  page.on('request', req => { if (req.method() === 'POST' && req.url().endsWith('/attachments')) requests.push(req.url()) })
  await page.goto(`/c/${id}`)
  return requests
}

test('compare an edit and continue from the older version without a new upload', async ({ page }) => {
  const requests = await openRevisions(page)
  await expect(main(page).getByRole('button', { name: 'Animate' })).toHaveCount(0)
  await main(page).getByRole('button', { name: 'Compare' }).last().click()
  const view = page.getByRole('dialog')
  await expect(view.getByRole('img')).toHaveAttribute('src', /attachments\/second$/)
  await view.getByRole('button', { name: 'Before' }).click()
  await expect(view.getByRole('link', { name: 'Save' })).toHaveAttribute('href', /attachments\/first$/)
  await view.getByRole('button', { name: 'Original' }).click()
  await expect(view.getByRole('img')).toHaveAttribute('src', /attachments\/original$/)
  await view.getByRole('button', { name: 'Edit', exact: true }).click()
  await expect(tray(page).getByRole('img')).toHaveAttribute('src', /attachments\/original$/)
  await expect(page.getByLabel('Message Splash')).toBeFocused()
  await page.getByLabel('Message Splash').fill('Rotate right')
  const sent = page.waitForRequest(isMessage)
  await page.getByRole('button', { name: 'Send' }).click()
  expect((await sent).postDataJSON()).toMatchObject({ edit: true, attachments: ['original'] })
  expect(requests).toEqual([])
})

function videoOn(page: Page, pictures = false) {
  return page.route('**/v0/features', route => route.fulfill({ json: {
    voice: { installed: false, on: false, state: 'off' },
    pictures: { installed: true, on: pictures, editing: true },
    video: { installed: true },
  } }))
}

// Serve one approved pair from the chat and its job reads. The mock has no GPU.
async function drawAndAnimate(page: Page, finishOnCancel = false) {
  await videoOn(page, true)
  const id = 'animated'
  const scene = 'A little lighthouse above breaking waves on a rocky beach'
  const motion = 'Pan out as the waves roll in'
  const decision = {
    request_id: 'pair', kind: 'picture', title: 'Make and animate this picture?', action: 'Make and animate',
    rows: [['Picture', scene], ['Size', 'Small'], ['Quality', 'Normal'], ['Motion', motion], ['Length', '4 seconds']]
      .map(([label, value]) => ({ label, value, was: null })),
    note: 'Splash will use the new picture as the first frame.', warning: null, refs: [], replaces: null,
    done: 'Picture and video queued', not_done: 'Not made', failed: 'Couldn’t start the picture and video',
  }
  const still = { id: 'still', kind: 'picture', state: 'working', step: 1, steps: 8, description: scene, size: 'small' }
  const clip = {
    id: 'clip', kind: 'video', state: 'waiting', ahead: 1, source_job_id: still.id, description: motion,
    length_s: 4, stage: 'waiting', piece: 1, pieces: 1, step: 0, steps: 11,
  }
  const frame = { id: 'frame', kind: 'image', media_type: 'image/png' }
  const film = { id: 'film', kind: 'video', media_type: 'video/mp4' }
  function finishPicture() {
    Object.assign(still, { state: 'done', attachment: frame, said: 'Your picture is ready.' })
    if (clip.state === 'waiting') Object.assign(clip, { state: 'working', stage: 'drawing', source_ids: [frame.id] })
  }
  const part = { type: 'decision', decision, outcome: 'waiting' }
  const requests: string[] = []
  await page.route(`**/v0/threads/${id}`, route => route.fulfill({ json: {
    thread_id: id, title: 'Lighthouse', running: false, naming: false, memory: 'pending', deleting: false,
    created_at: new Date().toISOString(), stats: { context_tokens: 100, window_tokens: 16384, turns: 1, summaries: 0 },
    turns: [{
      turn_id: 'one', user: 'Draw a lighthouse and animate it', user_attachments: [], parts: [part],
      reply_attachments: [still.state === 'done' && frame, clip.state === 'done' && film].filter(Boolean),
      jobs: part.outcome === 'done' ? [still, clip] : [], steps: [], stopped: null,
    }],
  } }))
  await page.route(`**/v0/threads/${id}/decisions/pair`, route => {
    requests.push(route.request().postDataJSON().answer)
    part.outcome = 'done'
    return route.fulfill({ contentType: 'text/event-stream', body: [
      sse(1, 'outcome', { request_id: 'pair', outcome: 'done' }),
      sse(2, 'job', still), sse(3, 'job', clip), sse(4, 'done', { stopped: null }),
    ].join('') })
  })
  for (const job of [still, clip]) {
    await page.route(`**/v0/jobs/${job.id}`, route => route.fulfill({ json: job }))
    await page.route(`**/v0/jobs/${job.id}/cancel`, route => {
      requests.push(job.id)
      if (job === still && finishOnCancel) finishPicture()
      if (job.state !== 'done') {
        job.state = 'cancelled'
        clip.state = 'cancelled'
      }
      return route.fulfill({ json: job })
    })
  }
  await page.route('**/attachments/frame', route => route.fulfill({
    contentType: 'image/png', body: png(240, 240, [90, 140, 200], [30, 50, 90]),
  }))
  await page.route('**/attachments/film', route => route.fulfill({ status: 404 }))
  await page.goto(`/c/${id}`)
  await expect(main(page).getByText(motion)).toBeVisible()
  await main(page).getByRole('button', { name: 'Make and animate' }).click()
  await expect(main(page).getByText('Starts when the picture is ready')).toBeVisible()
  await expect(main(page).getByRole('button', { name: 'Cancel both' })).toBeVisible()
  await expect(main(page).getByRole('button', { name: 'Cancel video' })).toBeVisible()
  return { requests, clip, film, finishPicture }
}

test('one approval runs both jobs and each result stays in the chat once across reloads', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 })
  const warnings: string[] = []
  page.on('console', line => {
    if (line.text().includes('Cannot update a component')) warnings.push(line.text())
  })
  const pair = await drawAndAnimate(page)
  await page.reload()
  await expect(main(page).getByText('Video queued')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  pair.finishPicture()
  await expect(main(page).getByText('Animating a picture')).toBeVisible()
  await expect(main(page).getByRole('button', { name: 'Cancel both' })).toHaveCount(0)
  Object.assign(pair.clip, { state: 'done', attachment: pair.film })
  await expect(main(page).getByText('Video ready')).toBeVisible()
  await page.reload()
  await expect(main(page).getByRole('button', { name: 'Picture 1 of 1' })).toHaveCount(1)
  await expect(main(page).locator('video')).toHaveAttribute('src', /attachments\/film$/)
  // The movie read failed. Retry the bytes without submitting another generation.
  const fetchAgain = page.waitForRequest('**/attachments/film')
  await main(page).getByRole('button', { name: 'Retry video' }).click()
  await fetchAgain
  await main(page).getByRole('button', { name: 'Edit', exact: true }).click()
  await expect(tray(page).getByRole('img')).toHaveAttribute('src', /attachments\/frame$/)
  expect(pair.requests).toEqual(['yes'])
  expect(warnings).toEqual([])
})

test('cancel video leaves the drawing intact', async ({ page }) => {
  const pair = await drawAndAnimate(page)
  await main(page).getByRole('button', { name: 'Cancel video' }).click()
  await expect(main(page).getByText('Video not made')).toBeVisible()
  pair.finishPicture()
  await expect(main(page).getByText('Picture ready')).toBeVisible()
  expect(pair.requests).toEqual(['yes', 'clip'])
})

for (const finishOnCancel of [false, true]) {
  test(`cancel both stops the animation ${finishOnCancel ? 'if the picture just finished' : 'while drawing'}`, async ({ page }) => {
    const pair = await drawAndAnimate(page, finishOnCancel)
    await main(page).getByRole('button', { name: 'Cancel both' }).click()
    await expect(main(page).getByText('Video not made')).toBeVisible()
    await expect(main(page).getByText(finishOnCancel ? 'Picture ready' : 'Picture not drawn')).toBeVisible()
    expect(pair.requests).toEqual(finishOnCancel ? ['yes', 'still', 'clip'] : ['yes', 'still'])
  })
}

test('an edit queues the next message exactly once until chat is available', async ({ page }) => {
  let editing = true
  const sent: string[] = []
  page.on('request', request => {
    if (isMessage(request)) sent.push(request.postDataJSON().text)
  })
  await page.route('**/v0/status', route => route.fulfill({ json: {
    model: 'ready', version: 'test', away: editing ? { job_id: 'edit', thread_id: 'chat', kind: 'picture' } : null,
  } }))
  await page.goto('/')
  const field = page.getByPlaceholder('Your message will wait for the picture')
  await field.fill('Hello')
  await field.press('Enter')
  await expect(page.getByText('Sent when the picture is done')).toBeVisible()
  expect(sent).toEqual([])
  editing = false
  await expect(page.getByText('Sent when the picture is done')).toHaveCount(0)
  await expect.poll(() => sent).toEqual(['Hello'])
})

test('animate an earlier version from Compare with only its source attached', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 320, height: 640 })
  await videoOn(page)
  const uploads = await openRevisions(page, true)
  await expect(main(page).getByRole('button', { name: 'Animate' })).toHaveCount(2)
  await main(page).getByRole('button', { name: 'Compare' }).last().click()
  const view = page.getByRole('dialog')
  await view.getByRole('button', { name: 'Before' }).click()
  await expect.poll(() => view.getByRole('button', { name: 'Before' }).evaluate(button => {
    const style = getComputedStyle(button)
    return style.color !== style.backgroundColor
  })).toBe(true)
  await expect(view.getByRole('img')).toBeInViewport({ ratio: 0.99 })
  await expect(view.getByRole('button', { name: 'Animate' })).toBeInViewport({ ratio: 0.99 })
  await expect(view.getByRole('link', { name: 'Save' })).toBeInViewport({ ratio: 0.99 })
  await page.screenshot({ path: testInfo.outputPath('compare-portrait.png'), animations: 'disabled' })
  await view.getByRole('button', { name: 'Animate' }).click()
  await expect(page.getByPlaceholder('Describe the motion')).toBeFocused()
  await expect(tray(page).getByRole('img')).toHaveAttribute('src', /attachments\/first$/)
  await expect(page.getByRole('button', { name: 'Attach pictures' })).toBeDisabled()
  await expect(page.getByRole('button', { name: 'Send' })).toBeInViewport({ ratio: 0.99 })
  await page.screenshot({ path: testInfo.outputPath('animate-portrait.png'), animations: 'disabled' })
  const field = page.getByLabel('Message Splash')
  await field.fill('Follow the runner for 4 seconds')
  const sent = page.waitForRequest(isMessage)
  await field.press('Enter')
  const body = (await sent).postDataJSON()
  expect(body).toMatchObject({ animate: true, attachments: ['first'] })
  expect(body.edit).toBeUndefined()
  expect(body.region).toBeUndefined()
  expect(uploads).toEqual([])
})

test('animate an attachment from Today only with a single source', async ({ page }) => {
  await videoOn(page)
  await page.goto('/')
  await attach(page, pictures(2))
  const animate = page.getByRole('button', { name: 'Animate', exact: true })
  await expect(animate).toHaveCount(0)
  await tray(page).getByRole('button', { name: 'Remove picture 2' }).click()
  await animate.click()
  await expect(page.getByRole('button', { name: 'Send' })).toBeDisabled()
  const field = page.getByLabel('Message Splash')
  await field.fill('Pan to the right')
  const sent = page.waitForRequest(isMessage)
  await field.press('Enter')
  const body = (await sent).postDataJSON()
  expect(body).toMatchObject({ animate: true, attachments: [expect.any(String)] })
  expect(body.edit).toBeUndefined()
  expect(body.region).toBeUndefined()
})

test('Try again on a turn with pictures sends them again', async ({ page }) => {
  await page.goto('/')
  await attach(page, pictures(1))
  await page.getByLabel('Message Splash').fill('Cut this one short')
  const first = page.waitForRequest(isMessage)
  await page.getByRole('button', { name: 'Send' }).click()
  const ids = (await first).postDataJSON().attachments
  expect(ids).toHaveLength(1)
  await expect(page.getByText('This answer was cut off before it finished.')).toBeVisible({ timeout: 15_000 })
  const again = page.waitForRequest(isMessage)
  await page.getByRole('button', { name: 'Try again' }).click()
  expect((await again).postDataJSON()).toMatchObject({ text: 'Cut this one short', attachments: ids })
  await expect(main(page).getByRole('button', { name: 'Picture 1 of 1' })).toHaveCount(2)
})

test('a message refused because a turn runs returns its text to the field and its pictures to the tray', async ({
  page,
}) => {
  await startChat(page)
  await page.route('**/v0/threads/*/messages', (route) => route.fulfill({ status: 409, json: { error: 'busy' } }), {
    times: 1,
  })
  await attach(page, pictures(2))
  const field = page.getByLabel('Message Splash')
  await field.fill('Two more')
  await field.press('Enter')
  await expect(page.getByText('Still working on your last message. Stop it to send another.')).toBeVisible()
  await expect(field).toHaveValue('Two more')
  await expect(tray(page).getByRole('listitem')).toHaveCount(2)
  await expect(tray(page).getByRole('img', { name: 'Picture 2' })).toHaveJSProperty('complete', true)
  expect(await tray(page).getByRole('img', { name: 'Picture 2' }).evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(320)
})

test('a picture opens larger, and Escape or a press outside closes it with the focus back on it', async ({ page }) => {
  await page.goto('/')
  await attach(page, pictures(1))
  await page.getByLabel('Message Splash').fill('What is in this picture?')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page).toHaveURL(/\/c\/[^/]+$/)
  await expect(main(page).getByText('What is in this picture?', { exact: true })).toBeVisible()

  const thumbnail = main(page).getByRole('button', { name: 'Picture 1 of 1' })
  await thumbnail.click()
  const larger = page.getByRole('dialog', { name: 'Picture 1 of 1' })
  await expect(larger).toBeVisible()
  await expect(larger.getByRole('img', { name: 'Picture 1 of 1' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(larger).toHaveCount(0)
  await expect(thumbnail).toBeFocused()

  await thumbnail.press('Enter')
  await expect(larger).toBeVisible()
  await page.mouse.click(5, 5)
  await expect(larger).toHaveCount(0)
  await expect(thumbnail).toBeFocused()
})

test('a picture pasted into the field is attached; text pastes as it always does', async ({ page }) => {
  await page.goto('/')
  const field = page.getByLabel('Message Splash')
  await pictureInPage(page)
  await field.evaluate((element) => {
    const data = new DataTransfer()
    data.items.add((window as unknown as { picture: File }).picture)
    element.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
  })
  await expect(tray(page).getByRole('listitem')).toHaveCount(1)
  await field.evaluate((element) => {
    const data = new DataTransfer()
    data.setData('text/plain', 'just words')
    element.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
  })
  await expect(tray(page).getByRole('listitem')).toHaveCount(1)

  await expect(tray(page).locator('[aria-busy="true"]')).toHaveCount(0)
  await field.fill('Pasted one')
  const sent = page.waitForRequest(isMessage)
  await field.press('Enter')
  expect((await sent).postDataJSON()).toMatchObject({ text: 'Pasted one', attachments: [expect.any(String)] })
  await expect(main(page).getByText('Pasted one', { exact: true })).toBeVisible()
  await expect(main(page).getByRole('button', { name: 'Picture 1 of 1' })).toBeVisible()
})

test('pictures dropped onto the message box are attached; a drag of no files is not taken', async ({ page }) => {
  await page.goto('/')
  const box = page.locator('form').filter({ has: page.getByLabel('Message Splash') })
  await pictureInPage(page)
  const drag = (type: string, files: boolean) =>
    box.evaluate(
      (element, { type, files }) => {
        const data = new DataTransfer()
        if (files) data.items.add((window as unknown as { picture: File }).picture)
        else data.setData('text/plain', 'words')
        element.dispatchEvent(new DragEvent(type, { dataTransfer: data, bubbles: true, cancelable: true }))
      },
      { type, files },
    )

  await drag('dragenter', false)
  await expect(box).not.toHaveAttribute('data-dropping')
  await drag('dragenter', true)
  await drag('dragover', true)
  await expect(box).toHaveAttribute('data-dropping', 'true')
  await drag('drop', true)
  await expect(box).not.toHaveAttribute('data-dropping')
  await expect(tray(page).getByRole('listitem')).toHaveCount(1)
})

test('four pictures at most, of the three types: the rest are not attached, and the line says why', async ({ page }) => {
  await page.goto('/')
  await attach(page, pictures(3))
  await drop(page, [...pictures(2), { name: 'notes.gif', mimeType: 'image/gif', buffer: Buffer.from('GIF89a') }])
  await expect(page.getByText('A message can carry 4 pictures at most.')).toBeVisible()
  await expect(tray(page).getByRole('listitem')).toHaveCount(4)

  await tray(page).getByRole('button', { name: 'Remove picture 2' }).click()
  await expect(tray(page).getByRole('listitem')).toHaveCount(3)
  await drop(page, [{ name: 'notes.gif', mimeType: 'image/gif', buffer: Buffer.from('GIF89a') }])
  await expect(page.getByText('Only JPEG, PNG and WebP pictures can be attached.')).toBeVisible()
  await expect(tray(page).getByRole('listitem')).toHaveCount(3)
})

test('an upload that fails says so on its picture, holds the message, and can be tried again', async ({ page }) => {
  let refused = 0
  await page.route('**/v0/threads/*/attachments', (route) => {
    if (refused === 0) {
      refused += 1
      return route.fulfill({ status: 500, json: { error: 'stand_in_failed' } })
    }
    return route.continue()
  })
  await page.goto('/')
  await drop(page, pictures(1))
  const retry = tray(page).getByRole('button', { name: 'Try picture 1 again' })
  await expect(retry).toBeVisible()
  await expect(page.getByText("A picture didn't upload. Try it again, or remove it.")).toBeVisible()
  await page.getByLabel('Message Splash').fill('With a picture')
  await expect(page.getByRole('button', { name: 'Send' })).toBeDisabled()
  await retry.click()
  await expect(retry).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Send' })).toBeEnabled()
})

test("a model that takes no pictures ends the turn with the backend's sentence, once, live and read back", async ({
  page,
}) => {
  // The models named by their labels: the one in use, then those that see pictures.
  const SENTENCE = /^Qwen 3\.5 can't see pictures\. Choose one that can in Settings: Spark\.$/
  const switched = await page.request.put('/v0/models/current', { data: { model: 'qwen3.5:9b-q4_K_M' } })
  expect(switched.ok()).toBe(true)
  try {
    await page.goto('/')
    await attach(page, pictures(1))
    await page.getByLabel('Message Splash').fill('What is this?')
    await page.getByRole('button', { name: 'Send' }).click()
    await expect(page).toHaveURL(/\/c\/[^/]+$/)
    // Drawn as an ending line, as the turn's other code-written endings are: not as its text,
    // and with no Try again (the same model would say the same).
    await expect(main(page).getByText(SENTENCE)).toHaveCount(1)
    await expect(page.getByRole('button', { name: 'Send' })).toBeVisible({ timeout: 15_000 })
    await expect(main(page).getByText(SENTENCE)).toHaveCount(1)
    await expect(main(page).locator('.answer')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Try again' })).toHaveCount(0)
    await expect(page.getByText("I couldn't answer just now.")).toHaveCount(0)

    await page.reload()
    await expect(main(page).getByText(SENTENCE)).toHaveCount(1)
    await expect(main(page).locator('.answer')).toHaveCount(0)
    await expect(main(page).getByRole('button', { name: 'Picture 1 of 1' })).toBeVisible()
    await expect(page.getByText("I couldn't answer just now.")).toHaveCount(0)
  } finally {
    await page.request.put('/v0/models/current', { data: { model: 'maternion/spark-x2.6:4b' } })
  }
})

test("whatever is attached to Splash's replies is shown: a picture, sound and video", async ({ page }) => {
  const id = `seeded-${Date.now()}`
  const replyAttachments = [
    { id: 'pic', kind: 'image', media_type: 'image/png' },
    { id: 'snd', kind: 'audio', media_type: 'audio/wav' },
    { id: 'vid', kind: 'video', media_type: 'video/mp4' },
  ]
  await page.route(`**/v0/threads/${id}`, (route) =>
    route.fulfill({
      json: {
        thread_id: id,
        title: 'Seeded',
        turns: [
          {
            turn_id: 'a',
            user: 'Show me what you made',
            user_attachments: [],
            parts: [{ type: 'text', text: 'Here they are.' }],
            reply_attachments: replyAttachments,
            steps: [],
            stopped: null,
            ending: null,
          },
          {
            // A turn the backend kept no sentence for: the page says it in its own words.
            turn_id: 'b',
            user: '',
            user_attachments: [{ id: 'pic', kind: 'image', media_type: 'image/png' }],
            parts: [],
            reply_attachments: [],
            steps: [],
            stopped: 'unsupported',
            ending: null,
          },
        ],
        running: false,
        naming: false,
        memory: 'pending',
        deleting: false,
        created_at: new Date().toISOString(),
        stats: { context_tokens: 3000, window_tokens: 16384, turns: 2, summaries: 0 },
        view: null,
      },
    }),
  )
  await page.route(`**/v0/threads/${id}/attachments/pic`, (route) =>
    route.fulfill({ contentType: 'image/png', body: png(240, 180, [90, 140, 200], [30, 50, 90]) }),
  )
  await page.route(`**/v0/threads/${id}/attachments/snd`, (route) => route.fulfill({ status: 404 }))
  await page.route(`**/v0/threads/${id}/attachments/vid`, (route) => route.fulfill({ status: 404 }))
  await page.goto(`/c/${id}`)

  const answer = main(page).locator('.answer').first()
  await expect(main(page).getByText('Here they are.')).toBeVisible()
  const picture = main(page).getByRole('img', { name: 'Picture 1 of 1' }).first()
  await expect(picture).toBeVisible()
  await expect(picture).toHaveAttribute('src', `/v0/threads/${id}/attachments/pic`)
  const sound = main(page).locator('audio')
  await expect(sound).toHaveAttribute('src', `/v0/threads/${id}/attachments/snd`)
  await expect(sound).toHaveAttribute('controls', '')
  const video = main(page).locator('video')
  await expect(video).toHaveAttribute('src', `/v0/threads/${id}/attachments/vid`)
  await expect(video).toHaveAttribute('controls', '')
  // The two missing files can each be retried without sending another message.
  for (const [kind, file] of [['audio', 'snd'], ['video', 'vid']]) {
    const retry = main(page).getByRole('button', { name: `Retry ${kind}` })
    await expect(retry).toBeVisible()
    const request = page.waitForRequest(`**/v0/threads/${id}/attachments/${file}`)
    await retry.click()
    expect((await request).method()).toBe('GET')
    await expect(retry).toBeVisible()
  }
  // In the answer's column, above its text.
  const [pictureBox, textBox, columnBox] = await Promise.all([
    picture.boundingBox(),
    main(page).getByText('Here they are.').boundingBox(),
    answer.boundingBox(),
  ])
  expect(pictureBox!.y).toBeLessThan(textBox!.y)
  expect(Math.abs(pictureBox!.x - columnBox!.x)).toBeLessThan(2)

  // The person's picture alone, with no bubble, and the line for a model that can not see.
  await expect(main(page).getByRole('button', { name: 'Picture 1 of 1' })).toHaveCount(2)
  await expect(main(page).getByText("The model in use can't see pictures.")).toBeVisible()
})

test('four pictures in the tray never scroll the page sideways, at every width', async ({ page }) => {
  await page.goto('/')
  await attach(page, pictures(4))
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 })
    const overflow = await page.evaluate(() => {
      const root = document.documentElement
      return root.scrollWidth - root.clientWidth
    })
    expect(overflow, `at ${width}px`).toBeLessThanOrEqual(0)
    const items = await tray(page).getByRole('listitem').all()
    const form = await page.locator('form').filter({ has: page.getByLabel('Message Splash') }).boundingBox()
    for (const item of items) {
      const box = await item.boundingBox()
      expect(box!.x + box!.width, `a picture past the box at ${width}px`).toBeLessThanOrEqual(form!.x + form!.width)
    }
  }
})
