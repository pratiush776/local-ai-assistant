import type { Page } from '@playwright/test'
import type { ChatStorage, Media, Usage } from '../src/core/storage'
import { expect, test } from './fixtures'

const threadId = 'studio-lake'
const title = 'Paper boat'
const created = '2026-12-16T08:00:00Z'
const file = (id: string, origin: Media['origin'], from?: string): Media => ({
  id, origin, kind: origin === 'video' ? 'video' : 'image',
  media_type: origin === 'video' ? 'video/mp4' : 'image/png', created_at: created,
  source_ids: from ? [from] : [], root_id: 'a', bytes: 1_000_000, kept: false,
})

async function sample(page: Page) {
  const chat: ChatStorage = {
    thread_id: threadId, title, pinned: false, extracted: true, expires_at: '2027-01-15T08:00:00Z', bytes: 4_000_000,
    files: [file('a', 'upload'), file('b', 'edit', 'a'), { ...file('c', 'edit', 'b'), version: 'Edit 2', label: 'Birds in the sky', source_label: 'Edit 1' }, { ...file('v', 'video', 'c'), duration_s: 4, version: 'Clip' }],
  }
  let kept: Media[] = []
  const pressure = { free_bytes: 6_000_000_000, low_space: true }
  const writes: string[] = []
  await page.route('**/v0/storage/pressure', route => route.fulfill({ json: pressure }))
  await page.route('**/v0/storage', route => {
    const retained = kept.filter(f => !chat.files.some(c => c.id === f.id)).length * 1_000_000
    const usage: Usage = {
      ...pressure, total_bytes: chat.bytes + retained + 6_000_000, media_bytes: chat.bytes, kept_bytes: retained,
      temporary_bytes: 0, models_bytes: 3_000_000, other_bytes: 1_000_000, knowledge_bytes: 2_000_000, threads: [chat], kept,
    }
    return route.fulfill({ json: usage })
  })
  await page.route('**/v0/storage/threads/' + threadId, route => route.fulfill({ json: chat }))
  await page.route('**/v0/threads', route => route.fulfill({ json: { threads: [{
    thread_id: threadId, title, last_message_at: new Date().toISOString(), pinned: chat.pinned, memory: 'saved',
    running: false, deleting: false, naming: false,
  }] } }))
  await page.route('**/v0/threads/' + threadId, route => route.fulfill({ json: {
    thread_id: threadId, title, memory: 'saved', running: false, deleting: false, naming: false, created_at: created,
    stats: { context_tokens: 0, window_tokens: 8000, summaries: 0, turns: 1 },
    turns: [{ turn_id: 'turn', user: 'A boat', user_attachments: chat.files.filter(f => f.origin === 'upload'),
      parts: [], reply_attachments: chat.files.filter(f => f.origin === 'edit'), jobs: [], steps: [], stopped: null }],
  } }))
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64')
  await page.route('**/v0/threads/' + threadId + '/attachments/*', route => route.fulfill({ contentType: 'image/png', body: png }))
  await page.route('**/v0/storage/kept/*', route => {
    if (route.request().method() === 'GET') return route.fulfill({ contentType: 'image/png', body: png })
    const id = route.request().url().split('/').at(-1)
    writes.push('unkeep ' + id)
    kept = kept.filter(f => f.id !== id)
    return route.fulfill({ status: 204 })
  })
  await page.route('**/v0/storage/threads/' + threadId + '/**', route => {
    const req = route.request()
    if (req.url().endsWith('/pin')) {
      chat.pinned = req.postDataJSON().pinned
      writes.push('pinned ' + chat.pinned)
    } else {
      const id = req.url().split('/files/')[1].split('/')[0]
      if (req.method() === 'DELETE') {
        writes.push('delete ' + id)
        chat.files = chat.files.filter(f => f.id !== id)
        chat.bytes -= 1_000_000
      } else {
        writes.push('keep ' + id)
        const f = chat.files.find(c => c.id === id)!
        f.kept = true
        kept.push({ ...f, origin: 'kept', source_ids: [] })
      }
    }
    return route.fulfill({ status: 204 })
  })
  return writes
}

test('review pressure, compare, keep, remove one file and release its final link', async ({ page }) => {
  const writes = await sample(page)
  await page.goto('/today')
  await page.getByRole('button', { name: /Running low on space/ }).click()
  await page.getByRole('button', { name: 'Manage storage' }).click()
  const storage = page.getByRole('region', { name: 'Storage', exact: true })
  await expect(storage).toContainText('10 MB used')
  await expect(storage).toContainText('6 GB free')
  await expect(storage).toContainText('Edits2 MB')
  await expect(storage).toContainText('Uploads1 MB')
  await expect(storage).toContainText('Videos1 MB')
  await storage.getByRole('button', { name: /Paper boat/ }).click()
  const review = page.getByRole('dialog', { name: title })
  await review.getByRole('button', { name: 'Edit 2', exact: true }).click()
  await review.getByRole('button', { name: 'Compare' }).click()
  await expect(review.getByRole('img')).toHaveCount(2)
  await review.getByRole('combobox').selectOption('a')
  await expect(review.getByRole('img').first()).toHaveAttribute('src', /attachments\/a$/)
  await review.getByRole('button', { name: 'Edit 1', exact: true }).click()
  await review.getByRole('button', { name: 'Keep' }).click()
  await expect(review).toContainText('Kept in Settings')
  await review.getByRole('button', { name: 'Remove version' }).click()
  await expect(review).toContainText('won’t free space')
  await review.getByRole('button', { name: 'Cancel' }).click()
  expect(writes).toEqual(['keep b'])
  await review.getByRole('button', { name: 'Remove version' }).click()
  await review.getByRole('button', { name: 'Remove from chat' }).click()
  await expect(review.getByRole('group', { name: 'Versions' }).getByRole('button')).toHaveCount(3)
  await review.getByRole('button', { name: 'Undo' }).click()
  await expect(review.getByRole('group', { name: 'Versions' }).getByRole('button')).toHaveCount(4)
  expect(writes).toEqual(['keep b'])
  await review.getByRole('button', { name: 'Remove version' }).click()
  await review.getByRole('button', { name: 'Remove from chat' }).click()
  await review.getByRole('button', { name: 'Remove now' }).click()
  await expect(review.getByRole('button', { name: 'Edit 1', exact: true })).toHaveCount(0)
  await review.getByRole('button', { name: 'Edit 2', exact: true }).click()
  await expect(review).toContainText('Birds in the sky')
  await expect(review).toContainText('From Edit 1 · Source removed')
  await expect(review.getByRole('button', { name: 'Clip' })).toContainText('4 sec')
  await review.getByRole('button', { name: 'Close' }).click()
  await expect(storage).toContainText('10 MB used')
  await storage.getByRole('button', { name: /Kept files/ }).click()
  const retained = page.getByRole('dialog', { name: 'Kept files' })
  await expect(retained.getByRole('link', { name: 'Save' })).toHaveAttribute('href', /kept\/b$/)
  await retained.getByRole('button', { name: 'Remove kept file' }).click()
  await retained.getByRole('button', { name: 'Remove from kept files' }).click()
  await expect(storage).toContainText('9 MB used')
  expect(writes).toEqual(['keep b', 'delete b', 'unkeep b'])
})

test('sidebar pin protects the chat and unpin requires a second click', async ({ page }) => {
  const writes = await sample(page)
  await page.goto('/today')
  const row = page.locator('.chat-row').filter({ hasText: title })
  const menu = row.getByRole('button', { name: 'Chat options' })
  await row.hover()
  await menu.click()
  await page.getByRole('menuitem', { name: 'Pin chat' }).click()
  await expect(row.getByRole('img', { name: 'Pinned' })).toBeVisible()
  await menu.click()
  await page.getByRole('menuitem', { name: 'Unpin chat' }).click()
  expect(writes).toEqual(['pinned true'])
  await page.getByRole('menuitem', { name: 'Confirm unpin' }).click()
  await expect(row.getByRole('img', { name: 'Pinned' })).toHaveCount(0)
  expect(writes).toEqual(['pinned true', 'pinned false'])
})

test('on a phone, opening the original can reach later versions and stage an edit', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 680 })
  await sample(page)
  await page.goto('/c/' + threadId)
  await page.getByRole('main').getByRole('button', { name: 'Picture 1 of 1' }).click()
  const review = page.getByRole('dialog')
  await expect(review.getByRole('region', { name: /Splash island: Picture/ })).toBeVisible()
  await review.getByRole('button', { name: 'Edit 2', exact: true }).click()
  await expect(review.getByRole('link', { name: 'Save' })).toHaveAttribute('href', /attachments\/c$/)
  expect(await review.evaluate(e => e.scrollWidth <= e.clientWidth)).toBe(true)
  await review.getByRole('button', { name: 'Edit', exact: true }).click()
  await expect(page.getByRole('list', { name: 'Attached pictures' }).getByRole('img')).toHaveAttribute('src', /attachments\/c$/)
})

test('a phone opens Storage from the island, and zoom pans at native size', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 680 })
  await sample(page)
  await page.route('**/v0/threads/' + threadId + '/attachments/c', route => route.fulfill({
    contentType: 'image/svg+xml',
    body: '<svg width="1400" height="1150" xmlns="http://www.w3.org/2000/svg"><rect width="1400" height="1150" fill="teal"/></svg>',
  }))
  await page.goto('/today')
  await page.getByRole('button', { name: /Running low on space/ }).click()
  await expect(page.getByText('4 MB', { exact: true }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Manage storage' }).click()
  const storage = page.getByRole('region', { name: 'Storage', exact: true })
  await expect(storage.getByRole('heading', { name: 'Chat media on this Mac' })).toBeInViewport()
  expect(await storage.evaluate(e => e.scrollWidth <= e.clientWidth)).toBe(true)
  await storage.getByRole('button', { name: /Paper boat/ }).click()
  const review = page.getByRole('dialog', { name: title })
  await review.getByRole('button', { name: 'Edit 2', exact: true }).click()
  const zoom = review.getByRole('button', { name: /Full resolution/ })
  await zoom.click()
  const full = page.getByRole('dialog', { name: /Full resolution/ })
  await expect(full.getByRole('img')).toBeVisible()
  const size = await full.getByRole('img').boundingBox()
  expect(size?.width).toBe(1400)
  expect(size?.height).toBe(1150)
  await page.mouse.move(230, 480)
  await page.mouse.down()
  await page.mouse.move(80, 120, { steps: 4 })
  await page.mouse.up()
  expect(await full.getByRole('region').evaluate(el => el.scrollLeft > 0 && el.scrollTop > 0)).toBe(true)
  await page.keyboard.press('Escape')
  await expect(zoom).toBeFocused()
})

test('empty chat media still has a legend, the free space and text-only chats', async ({ page }) => {
  await sample(page)
  const usage: Usage = {
    free_bytes: 30_000_000_000, low_space: false, total_bytes: 50_000_000_000, media_bytes: 0, kept_bytes: 0,
    temporary_bytes: 0, models_bytes: 50_000_000_000, other_bytes: 0, knowledge_bytes: 0, kept: [],
    threads: [{ thread_id: threadId, title, extracted: false, pinned: false, expires_at: null, bytes: 0, files: [] }],
  }
  await page.route('**/v0/storage', route => route.fulfill({ json: usage }))
  await page.goto('/today')
  await page.getByRole('button', { name: 'Settings' }).click()
  await page.getByRole('button', { name: 'Storage', exact: true }).click()
  const storage = page.getByRole('region', { name: 'Storage', exact: true })
  await expect(storage).toContainText('No media in your chats yet.')
  await expect(storage).toContainText('Videos0 B')
  await expect(storage).toContainText('Generated0 B')
  await expect(storage.getByRole('button', { name: /Paper boat/ })).toContainText('Text only')
  await storage.getByText('Storage on this Mac').click()
  await expect(storage.getByText('Models', { exact: true })).toBeVisible()
})

test('closing review commits a staged removal, while refusal restores the file', async ({ page }) => {
  const writes = await sample(page)
  await page.goto('/today')
  await page.getByRole('button', { name: 'Settings' }).click()
  await page.getByRole('button', { name: 'Storage', exact: true }).click()
  const storage = page.getByRole('region', { name: 'Storage', exact: true })
  await storage.getByRole('button', { name: /Paper boat/ }).click()
  const review = page.getByRole('dialog', { name: title })
  const request = async () => {
    await review.getByRole('button', { name: 'Edit 2', exact: true }).click()
    await review.getByRole('button', { name: 'Remove version' }).click()
    await expect(review).toContainText('The clip will still play.')
    await review.getByRole('button', { name: 'Remove 1 MB' }).click()
    await expect(review.getByRole('button', { name: 'Undo' })).toBeVisible()
  }
  await page.route('**/v0/storage/threads/' + threadId + '/files/c', route => route.fulfill({ status: 409 }), { times: 1 })
  await request()
  await expect(review.getByRole('alert')).toContainText('Finish any pending question', { timeout: 15000 })
  await expect(review.getByRole('button', { name: 'Edit 2', exact: true })).toHaveAttribute('aria-pressed', 'true')
  expect(writes).toEqual([])
  await request()
  await review.getByRole('button', { name: /return to Storage/ }).click()
  await expect(storage.getByRole('button', { name: /Paper boat/ })).toContainText('3 files')
  expect(writes).toEqual(['delete c'])
})
