import { afterEach, describe, expect, it, vi } from 'vitest'
import { bytes, expiry, fileNames, mediaTotals, relatedFiles, storageApi, type ChatStorage, type Media } from '../src/core/storage'

const media = (id: string, source_ids: string[] = [], video = false): Media => ({
  id, source_ids, media_type: video ? 'video/mp4' : 'image/png', bytes: 1000, kept: false, created_at: '2026-12-16T12:00:00Z',
  kind: video ? 'video' : 'image', origin: video ? 'video' : source_ids.length ? 'edit' : 'upload',
})

describe('chat media', () => {
  const history = [
    media('a'), media('ref'), media('b', ['a', 'ref']), media('c', ['b']),
    media('d', ['a']), media('v', ['b'], true), media('other'),
  ]
  it('follows a branch in both directions and leaves unrelated references out', () => {
    for (const id of ['a', 'c', 'd', 'v']) {
      const versions = relatedFiles(history, id)
      expect(versions.map(file => file.id)).toEqual(['a', 'b', 'c', 'd', 'v'])
      expect([...fileNames(versions).values()]).toEqual(['Original', 'Edit 1', 'Edit 2', 'Edit 3', 'Video'])
    }
  })
  it('preserves stored version numbers when an earlier version disappears', () => {
    const files = [media('a'), { ...media('c', ['b']), version: 'Edit 2' }, { ...media('v', ['c'], true), version: 'Clip' }]
    expect([...fileNames(files).values()]).toEqual(['Original', 'Edit 2', 'Clip'])
  })
  it('never tries to render a removed parent or loops through a malformed cycle', () => {
    const files = history.filter(file => file.id !== 'b')
    expect(relatedFiles(files, 'v').map(file => file.id)).toEqual(['c', 'v'])
    const roots = files.map(file => file.id === 'c' ? { ...file, root_id: 'a' } : file)
    expect(relatedFiles(roots, 'a').map(file => file.id)).toEqual(['a', 'c', 'd', 'v'])
    const loop = [media('a', ['b']), media('b', ['a'])]
    expect(relatedFiles(loop, 'a')).toEqual(loop)
  })
  it('does not promise a deletion date until the chat is processed and unpinned', () => {
    const chat: ChatStorage = { thread_id: 'a', title: 'A', pinned: false, extracted: false, files: [], bytes: 0, expires_at: '2027-01-10T12:00:00Z' }
    expect(expiry(chat)).toBe('Awaiting memory save')
    const processed = { ...chat, extracted: true }
    expect(expiry(processed, Date.parse('2026-11-01T01:00:00Z'))).toContain('Expires')
    expect(expiry(processed, Date.parse('2027-01-02T12:00:00Z'))).toBe('8 days until deletion')
    expect(expiry(processed, Date.parse('2027-01-10T11:30:00Z'))).toBe('1 day until deletion')
    expect(expiry(processed, Date.parse('2027-01-11T00:00:00Z'))).toBe('Eligible for deletion')
    expect(expiry({ ...chat, pinned: true, extracted: true })).toBe('Pinned')
    expect(bytes(0)).toBe('0 B')
    expect(bytes(10_000_000_000)).toBe('10 GB')
    expect(mediaTotals([{ ...chat, files: history }])).toEqual({ video: 1000, upload: 3000, edit: 3000, generation: 0, kept: 0 })
  })
})

describe('storage transport', () => {
  afterEach(() => vi.unstubAllGlobals())
  it('addresses kept files and conversation media separately, encoding both IDs', async () => {
    const call = vi.fn(async () => new Response(null, { status: 204 }))
    vi.stubGlobal('fetch', call)
    const api = storageApi(path => '/base' + path)
    await api.pin('a/b', true)
    await api.keep('a/b', 'c?d')
    await api.remove('a/b', 'c?d')
    await api.unkeep('c?d')
    expect(call.mock.calls).toEqual([
      ['/base/v0/storage/threads/a%2Fb/pin', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pinned: true }) }],
      ['/base/v0/storage/threads/a%2Fb/files/c%3Fd/keep', { method: 'PUT' }],
      ['/base/v0/storage/threads/a%2Fb/files/c%3Fd', { method: 'DELETE' }],
      ['/base/v0/storage/kept/c%3Fd', { method: 'DELETE' }],
    ])
    expect(api.keptUrl('c?d')).toBe('/base/v0/storage/kept/c%3Fd')
  })
  it('refuses a busy removal without retrying', async () => {
    const call = vi.fn(async () => new Response(null, { status: 409 }))
    vi.stubGlobal('fetch', call)
    await expect(storageApi(path => path).remove('thread', 'file')).rejects.toMatchObject({ status: 409 })
    expect(call).toHaveBeenCalledOnce()
  })
})
