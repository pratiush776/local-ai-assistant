import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApi } from '../src/core/api'
import { LiveTurns } from '../src/core/live'
import { isPictureType, LARGEST_BYTES, LONGEST_SIDE, shrunkSize } from '../src/core/pictures'
import { LocalPictures, NOT_A_PICTURE, TOO_MANY, Tray, UNREADABLE, UPLOAD_FAILED, type TrayHooks } from '../src/core/tray'
import type { Attachment } from '../src/core/types'
import { sse, streamOf } from './helpers'

describe('the resize rule', () => {
  it('is the two numbers of the brief', () => {
    expect(LONGEST_SIDE).toBe(1568)
    expect(LARGEST_BYTES).toBe(2 * 1024 * 1024)
  })

  it('leaves a picture as it is when its longer side and its file are within both', () => {
    expect(shrunkSize(1568, 1000, LARGEST_BYTES)).toBeNull()
    expect(shrunkSize(800, 1568, 10_000)).toBeNull()
  })

  it('draws a picture longer than 1568 at 1568 on its longer side, keeping its shape', () => {
    expect(shrunkSize(4032, 3024, 10_000)).toEqual({ width: 1568, height: 1176 })
    expect(shrunkSize(1000, 3136, 10_000)).toEqual({ width: 500, height: 1568 })
    expect(shrunkSize(1569, 10, 10_000)).toEqual({ width: 1568, height: 10 })
  })

  it('saves a file over 2 MB again even when its sides are short, at its own size', () => {
    expect(shrunkSize(1200, 900, LARGEST_BYTES + 1)).toEqual({ width: 1200, height: 900 })
  })

  it('takes JPEG, PNG and WebP only', () => {
    expect(['image/jpeg', 'image/png', 'image/webp'].map(isPictureType)).toEqual([true, true, true])
    expect(['image/gif', 'image/heic', 'application/pdf', ''].some(isPictureType)).toBe(false)
  })
})

const picture = (name: string, type = 'image/png') => new File([name], name, { type })

/** A deferred upload, settled by the test. */
interface Pending {
  threadId: string
  picture: Blob
  resolve: (attachment: Attachment) => void
  reject: (error: Error) => void
}

function trayOf(changes: Partial<TrayHooks> = {}) {
  const uploads: Pending[] = []
  const notices: string[] = []
  const revoked: string[] = []
  const local = new LocalPictures((url) => revoked.push(url))
  const chat = vi.fn(async () => 't1')
  const tray = new Tray({
    chat,
    prepare: async (file) => file,
    upload: (threadId, blob) =>
      new Promise<Attachment>((resolve, reject) => uploads.push({ threadId, picture: blob, resolve, reject })),
    preview: (file) => `blob:${(file as File).name}`,
    revoke: (url) => revoked.push(url),
    notice: (line) => notices.push(line),
    local,
    ...changes,
  })
  return { tray, uploads, notices, revoked, local, chat }
}

const attachment = (id: string): Attachment => ({ id, kind: 'image', media_type: 'image/png' })
const states = (tray: Tray) => tray.current().map((p) => p.state)

describe('the tray', () => {
  it('takes four pictures at most: the rest are not attached, and the line says why', async () => {
    const { tray, notices, uploads } = trayOf()
    tray.add([picture('a'), picture('b'), picture('c')])
    tray.add([picture('d'), picture('e')])
    expect(tray.current().map((p) => p.url)).toEqual(['blob:a', 'blob:b', 'blob:c', 'blob:d'])
    expect(notices).toEqual([TOO_MANY])
    tray.add([picture('f')])
    expect(tray.current()).toHaveLength(4)
    expect(notices).toEqual([TOO_MANY, TOO_MANY])
    await vi.waitFor(() => expect(uploads).toHaveLength(4))
  })

  it('does not attach a file of another type, and says so', () => {
    const { tray, notices } = trayOf()
    tray.add([picture('notes.pdf', 'application/pdf'), picture('a.webp', 'image/webp'), picture('b.gif', 'image/gif')])
    expect(tray.current().map((p) => p.url)).toEqual(['blob:a.webp'])
    expect(notices).toEqual([NOT_A_PICTURE])
  })

  it('uploads each picture to the chat as it is attached; the message waits until all are up', async () => {
    const { tray, uploads, chat } = trayOf()
    tray.add([picture('a'), picture('b')])
    expect(states(tray)).toEqual(['uploading', 'uploading'])
    expect(tray.waiting).toBe(true)
    await vi.waitFor(() => expect(uploads).toHaveLength(2))
    expect(uploads.map((u) => u.threadId)).toEqual(['t1', 't1'])
    expect(chat).toHaveBeenCalledTimes(2)

    uploads[0].resolve(attachment('x'))
    await vi.waitFor(() => expect(states(tray)).toEqual(['ready', 'uploading']))
    expect(tray.waiting).toBe(true)
    uploads[1].resolve(attachment('y'))
    await vi.waitFor(() => expect(tray.waiting).toBe(false))
  })

  it('uploads the picture as prepared (made smaller), not the file', async () => {
    const smaller = new Blob(['small'], { type: 'image/jpeg' })
    const { tray, uploads } = trayOf({ prepare: async () => smaller })
    tray.add([picture('a')])
    await vi.waitFor(() => expect(uploads).toHaveLength(1))
    expect(uploads[0].picture).toBe(smaller)
  })

  it('removes a picture and lets its file go', () => {
    const { tray, revoked } = trayOf()
    tray.add([picture('a'), picture('b')])
    tray.remove(tray.current()[0].key)
    expect(tray.current().map((p) => p.url)).toEqual(['blob:b'])
    expect(revoked).toEqual(['blob:a'])
  })

  it('marks a failed upload, which keeps the message waiting, can be tried again, and can be removed', async () => {
    const { tray, uploads, notices } = trayOf()
    tray.add([picture('a'), picture('b')])
    await vi.waitFor(() => expect(uploads).toHaveLength(2))
    uploads[0].reject(new Error('413'))
    uploads[1].resolve(attachment('y'))
    await vi.waitFor(() => expect(states(tray)).toEqual(['failed', 'ready']))
    expect(notices).toEqual([UPLOAD_FAILED])
    expect(tray.waiting).toBe(true)

    tray.retry(tray.current()[0].key)
    expect(states(tray)).toEqual(['uploading', 'ready'])
    await vi.waitFor(() => expect(uploads).toHaveLength(3))
    uploads[2].reject(new Error('offline'))
    await vi.waitFor(() => expect(states(tray)).toEqual(['failed', 'ready']))

    tray.remove(tray.current()[0].key)
    expect(states(tray)).toEqual(['ready'])
    expect(tray.waiting).toBe(false)
  })

  it('drops a picture it can not read, and says so', async () => {
    const { tray, notices, revoked } = trayOf({
      prepare: async () => {
        throw new Error('not a picture')
      },
    })
    tray.add([picture('a')])
    await vi.waitFor(() => expect(tray.current()).toHaveLength(0))
    expect(notices).toEqual([UNREADABLE])
    expect(revoked).toEqual(['blob:a'])
  })

  it('empties for a message, handing its pictures to be drawn from this device, and puts them back when it is not taken', async () => {
    const { tray, uploads, local } = trayOf()
    tray.add([picture('a'), picture('b')])
    await vi.waitFor(() => expect(uploads).toHaveLength(2))
    uploads[0].resolve(attachment('x'))
    uploads[1].resolve(attachment('y'))
    await vi.waitFor(() => expect(tray.waiting).toBe(false))

    const { attachments, putBack } = tray.take()
    expect(attachments.map((a) => a.id)).toEqual(['x', 'y'])
    expect(tray.current()).toHaveLength(0)
    expect(local.get('x')).toBe('blob:a')

    putBack()
    expect(tray.current().map((p) => p.url)).toEqual(['blob:a', 'blob:b'])
    expect(local.get('x')).toBeUndefined()
  })

  it('a picture removed while it uploads stays removed', async () => {
    const { tray, uploads } = trayOf()
    tray.add([picture('a')])
    await vi.waitFor(() => expect(uploads).toHaveLength(1))
    tray.remove(tray.current()[0].key)
    uploads[0].resolve(attachment('x'))
    await Promise.resolve()
    expect(tray.current()).toHaveLength(0)
  })
})

describe('the pictures of a message sent from this page', () => {
  it('are drawn from this device until released, then let go', () => {
    const revoked: string[] = []
    const local = new LocalPictures((url) => revoked.push(url))
    local.keep('x', 'blob:a')
    expect(local.get('x')).toBe('blob:a')
    local.release('x')
    expect(local.get('x')).toBeUndefined()
    expect(revoked).toEqual(['blob:a'])
  })
})

describe('a message with pictures', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('carries the ids of its pictures, and no list when it has none', async () => {
    const bodies: unknown[] = []
    vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
      bodies.push(JSON.parse(init.body as string))
      return new Response(null, { status: 204 })
    })
    const api = createApi('')
    await api.send('t', '', 'c1', false, ['x', 'y'])
    await api.send('t', 'Hi', 'c2', true, ['x'])
    await api.send('t', 'Hi', 'c3')
    expect(bodies).toEqual([
      { text: '', client_id: 'c1', attachments: ['x', 'y'], screen: null },
      { text: 'Hi', client_id: 'c2', speak: true, attachments: ['x'], screen: null },
      { text: 'Hi', client_id: 'c3', screen: null },
    ])
  })

  it('is drawn at once with its pictures, and sends their ids', async () => {
    const sent: string[][] = []
    const api = {
      send: async (_id: string, _text: string, _clientId: string, _speak?: boolean, ids: string[] = []) => {
        sent.push(ids)
        return new Response(streamOf([sse(1, 'done', { stopped: null })]), {
          headers: { 'content-type': 'text/event-stream' },
        })
      },
    } as unknown as ConstructorParameters<typeof LiveTurns>[0]
    const live = new LiveTurns(api, { turnStarted: vi.fn(), turnEnded: vi.fn(async () => {}), unreachable: vi.fn(), shown: vi.fn(), changed: vi.fn() })
    const pictures = [attachment('x'), attachment('y')]
    const started = live.send('t', '', 0, { attachments: pictures })
    expect(live.get('t')?.turn).toMatchObject({ user: '', user_attachments: pictures })
    await started
    expect(sent).toEqual([['x', 'y']])
  })

  it('uploads a picture as its own bytes and type, and reads the attachment back', async () => {
    const calls: { url: string; init: RequestInit }[] = []
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      calls.push({ url, init })
      return Response.json({ id: 'x', kind: 'image', media_type: 'image/jpeg', bytes: 5 }, { status: 201 })
    })
    const api = createApi('')
    const blob = new Blob(['bytes'], { type: 'image/jpeg' })
    expect(await api.upload('t 1', blob)).toEqual({ id: 'x', kind: 'image', media_type: 'image/jpeg' })
    expect(calls[0].url).toBe('/v0/threads/t%201/attachments')
    expect(calls[0].init.headers).toEqual({ 'content-type': 'image/jpeg' })
    expect(calls[0].init.body).toBe(blob)
    expect(api.attachmentUrl('t 1', 'x')).toBe('/v0/threads/t%201/attachments/x')
  })

  it.each([413, 415, 404])('is refused (%i): the upload throws', async (status) => {
    vi.stubGlobal('fetch', async () => Response.json({ error: 'no' }, { status }))
    await expect(createApi('').upload('t', new Blob(['x'], { type: 'image/png' }))).rejects.toMatchObject({ status })
  })

  it("reads a turn's attachments, the person's and the replies', and the sentence it ended with", async () => {
    const image = attachment('x')
    const video: Attachment = { id: 'v', kind: 'video', media_type: 'video/mp4' }
    vi.stubGlobal('fetch', async () =>
      Response.json({
        thread_id: 't',
        turns: [
          { turn_id: 'a', user: '', user_attachments: [image], parts: [], reply_attachments: [video], stopped: null, ending: null },
          { turn_id: 'b', user: 'Hi', user_attachments: [image], parts: [], reply_attachments: [], stopped: 'unsupported', ending: "qwen3.5 can't see pictures." },
          { turn_id: 'c', user: 'Hi', user_attachments: [{ id: 'z', kind: 'model' }], parts: [], reply_attachments: null, stopped: null },
        ],
      }),
    )
    const { turns } = await createApi('').thread('t')
    expect(turns.map((t) => [t.user_attachments, t.reply_attachments, t.ending])).toEqual([
      [[image], [video], null],
      [[image], [], "qwen3.5 can't see pictures."],
      [[], [], null],
    ])
  })
})
