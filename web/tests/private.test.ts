import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApi } from '../src/core/api'

const credentials = { thread_id: 'one-use-chat', token: 'test-session-token' }
const base = 'http://localhost:8000'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('private transport', () => {
  it('keeps one session on every upload, approval, stream, voice request and cleanup without changing ordinary requests', async () => {
    const fetcher = vi.fn(async (input: string, init?: RequestInit) => {
      if (input.endsWith('/private') && init?.method === 'POST') return Response.json(credentials)
      if (input.endsWith('/attachments')) return Response.json({ id: 'new', kind: 'image', media_type: 'image/png' }, { status: 201 })
      if (input.endsWith('/transcribe')) return Response.json({ text: 'okay', ms: 2 })
      return Response.json({})
    })
    vi.stubGlobal('fetch', fetcher)
    const regular = createApi(base)
    const session = await regular.startPrivate(vi.fn())
    const api = createApi(base, session)
    const id = session.threadId
    expect(id).toBe(credentials.thread_id)
    await session.knowledge(true)
    await api.upload(id, new Blob(['picture'], { type: 'image/png' }))
    await api.send(id, 'private', 'c', true, ['new'])
    await api.answer(id, 'ask', 'yes')
    await api.events(id, 5)
    const controller = new AbortController()
    await api.speech(id, 'reply', controller.signal)
    await api.jobSpeech('movie', controller.signal)
    await api.transcribe(new Blob(['voice']))
    await api.timings({})
    await session.close()
    await regular.send('ordinary', 'regular', 'test')
    expect(fetcher).toHaveBeenCalledTimes(11)
    const calls = fetcher.mock.calls
    for (const [url, options] of calls.slice(1, -1)) {
      expect(new Headers(options?.headers).get('x-splash-private')).toBe(credentials.token)
      expect(options?.cache).toBe('no-store')
      expect(options?.redirect).toBe('error')
      expect(url).not.toContain(credentials.token)
      expect(url).not.toContain('timings')
    }
    expect(calls[1][1]).toMatchObject({ method: 'PATCH', body: JSON.stringify({ knowledge: true }) })
    expect(new Headers(calls[2][1]?.headers).get('content-type')).toBe('image/png')
    expect(new Headers(calls[3][1]?.headers).get('accept')).toBe('text/event-stream')
    expect(calls[3][1]?.signal?.aborted).toBe(true)
    expect(calls[6][1]?.signal?.aborted).toBe(true)
    expect(calls.at(-2)?.[1]).toMatchObject({ method: 'DELETE', keepalive: true })
    expect(new Headers(calls.at(-1)?.[1]?.headers).has('x-splash-private')).toBe(false)
    await expect(api.send(id, 'late', 'send')).rejects.toMatchObject({ name: 'AbortError' })
    await expect(api.storage.usage()).rejects.toThrow('Storage unavailable')
    expect(fetcher).toHaveBeenCalledTimes(11)
  })

  it('releases temporary media and a local preview on exit, even when server cleanup cannot be confirmed', async () => {
    const fetcher = vi.fn(async (input: string, init?: RequestInit) => {
      if (init?.method === 'DELETE') throw new Error('offline')
      if (input.endsWith('/private')) return Response.json(credentials)
      return new Response(new Blob(['picture']))
    })
    vi.stubGlobal('fetch', fetcher)
    vi.spyOn(URL, 'createObjectURL').mockReturnValueOnce('blob:one').mockReturnValueOnce('blob:two')
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    const session = await createApi(base).startPrivate(vi.fn())
    const url = createApi(base, session).attachmentUrl(session.threadId, 'pic')
    const local = session.preview(new Blob())
    expect(await Promise.all([session.media(url), session.media(url)])).toEqual(['blob:two', 'blob:two'])
    expect(fetcher).toHaveBeenCalledTimes(2)
    await expect(session.media('https://other.invalid/')).rejects.toThrow('Invalid private request')
    await expect(session.close()).rejects.toThrow('offline')
    expect(revoke.mock.calls).toEqual([[local], ['blob:two']])
  })

  it('fails closed for invalid credentials and reports expiry without retrying on the regular profile', async () => {
    const expired = vi.fn()
    const fetcher = vi.fn()
      .mockResolvedValueOnce(Response.json({ thread_id: 'missing-token' }))
      .mockResolvedValueOnce(Response.json(credentials))
      .mockResolvedValueOnce(new Response(null, { status: 410 }))
    vi.stubGlobal('fetch', fetcher)
    const regular = createApi(base)
    await expect(regular.startPrivate(expired)).rejects.toThrow('Invalid private')
    const session = await regular.startPrivate(expired)
    await expect(session.knowledge(false)).rejects.toThrow('Knowledge')
    expect(expired).toHaveBeenCalledOnce()
    expect(fetcher).toHaveBeenCalledTimes(3)
  })

  it('does not send the next message before a Knowledge change is confirmed', async () => {
    let reject!: (error: Error) => void
    const change = new Promise<Response>((_, fail) => { reject = fail })
    const expired = vi.fn()
    const fetcher = vi.fn()
      .mockResolvedValueOnce(Response.json(credentials))
      .mockReturnValueOnce(change)
    vi.stubGlobal('fetch', fetcher)
    const session = await createApi(base).startPrivate(expired)
    const toggle = session.knowledge(false)
    const send = createApi(base, session).send(session.threadId, 'new question', 'next')
    expect(fetcher).toHaveBeenCalledTimes(2)
    reject(new Error('offline'))
    await expect(toggle).rejects.toThrow('offline')
    await expect(send).rejects.toThrow('offline')
    expect(expired).toHaveBeenCalledOnce()
    expect(fetcher).toHaveBeenCalledTimes(2)
  })
})
