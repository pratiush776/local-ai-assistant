import { QueryClient } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SwitchRow } from '../src/components/SwitchRow'
import { createApi, type Api } from '../src/core/api'
import type { Features, FeatureSwitch } from '../src/core/types'
import { Voice } from '../src/core/voice'
import { featuresPoll, featuresQuery, FEATURES_POLL_MS, switchFeature } from '../src/services'

/** The features with voice on and ready and pictures on, with any part changed. */
function features(changes: Partial<Features> = {}): Features {
  return {
    voice: { installed: true, on: true, state: 'ready' },
    pictures: { installed: true, on: true },
    ...changes,
  }
}

const row = (props: Partial<Parameters<typeof SwitchRow>[0]> = {}) =>
  renderToStaticMarkup(
    <SwitchRow
      id="row"
      label="Pictures"
      line="Splash draws a picture when you ask for one, on this Mac."
      checked={false}
      onCheckedChange={() => {}}
      {...props}
    />,
  )

describe('a switch row', () => {
  it('is a switch named by the row, its line describing it', () => {
    const html = row()
    expect(html).toContain('role="switch"')
    expect(html).toContain('aria-labelledby="row"')
    expect(html).toContain('<span id="row" class="text-row font-medium wrap-break-word">Pictures</span>')
    expect(html).toContain('aria-describedby="row-line"')
    expect(html).toContain('id="row-line"')
    expect(html).toContain('Splash draws a picture when you ask for one, on this Mac.')
  })

  it('shows off and on', () => {
    expect(row()).toContain('aria-checked="false"')
    expect(row()).toContain('data-unchecked')
    expect(row({ checked: true })).toContain('aria-checked="true"')
    expect(row({ checked: true })).toMatch(/data-checked/)
  })

  it('is dimmed and out of reach when disabled', () => {
    const html = row({ disabled: true, line: 'Not set up on this Mac.' })
    expect(html).toContain('aria-disabled="true"')
    expect(html).toContain('data-disabled')
    expect(html).toContain('data-disabled:opacity-45')
    expect(html).toContain('Not set up on this Mac.')
    expect(row()).not.toContain('aria-disabled="true"')
  })

  it('keeps the switch its size and moves its thumb without animating under reduced motion', () => {
    const html = row()
    expect(html).toContain('h-6 w-[2.6rem] shrink-0')
    expect(html).toContain('duration-150 ease-out')
    expect(html).toContain('motion-reduce:transition-none')
  })
})

describe('switching a feature', () => {
  /** A query client holding `start`, and an api whose switch answers when the test says. */
  function rig(start: Features) {
    const queryClient = new QueryClient()
    const sent: [string, boolean][] = []
    let answer: (value: FeatureSwitch | Error) => void = () => {}
    const api = {
      features: async () => start,
      setFeature: (name: string, on: boolean) => {
        sent.push([name, on])
        return new Promise<FeatureSwitch>((resolve, reject) => {
          answer = (value) => (value instanceof Error ? reject(value) : resolve(value))
        })
      },
    } as unknown as Api
    const key = featuresQuery(api).queryKey
    queryClient.setQueryData(key, start)
    const shown = () => queryClient.getQueryData<Features>(key)
    return { queryClient, api, sent, answer: (value: FeatureSwitch | Error) => answer(value), shown }
  }

  it('shows the switch moved at once, then takes the answer as the truth', async () => {
    const { queryClient, api, sent, answer, shown } = rig(
      features({ voice: { installed: true, on: false, state: 'off' } }),
    )
    const done = switchFeature(queryClient, api, 'voice', true)
    await vi.waitFor(() => expect(sent).toEqual([['voice', true]]))
    expect(shown()?.voice).toEqual({ installed: true, on: true, state: 'off' })
    answer(features({ voice: { installed: true, on: true, state: 'loading' } }))
    expect(await done).toBeNull()
    expect(shown()?.voice).toEqual({ installed: true, on: true, state: 'loading' })
  })

  it('moves it back when Splash is answering', async () => {
    const { queryClient, api, answer, shown } = rig(features())
    const done = switchFeature(queryClient, api, 'pictures', false)
    await vi.waitFor(() => expect(shown()?.pictures.on).toBe(false))
    answer('busy')
    expect(await done).toBe('busy')
    expect(shown()).toEqual(features())
  })

  it('moves it back on any other failure', async () => {
    const { queryClient, api, answer, shown } = rig(features())
    const done = switchFeature(queryClient, api, 'pictures', false)
    await vi.waitFor(() => expect(shown()?.pictures.on).toBe(false))
    answer(new Error('PUT /v0/features/pictures answered 500'))
    expect(await done).toBe('failed')
    expect(shown()).toEqual(features())
  })
})

describe('the features read while voice loads', () => {
  it('is made again about once a second while voice loads, and stops when it leaves loading', () => {
    expect(featuresPoll(features({ voice: { installed: true, on: true, state: 'loading' } }))).toBe(
      FEATURES_POLL_MS,
    )
    expect(FEATURES_POLL_MS).toBe(1000)
    for (const state of ['off', 'ready', 'away', 'failed'] as const) {
      expect(featuresPoll(features({ voice: { installed: true, on: true, state } })), state).toBe(false)
    }
    expect(featuresPoll(undefined)).toBe(false)
  })

  it('is what the features query polls by', () => {
    const api = { features: async () => features() } as unknown as Api
    const poll = featuresQuery(api).refetchInterval as (query: { state: { data: Features | undefined } }) => unknown
    expect(poll({ state: { data: features({ voice: { installed: true, on: true, state: 'loading' } }) } })).toBe(
      FEATURES_POLL_MS,
    )
    expect(poll({ state: { data: features() } })).toBe(false)
  })
})

describe('the features calls', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('reads the features, and puts a switch with only `on` in its body', async () => {
    const calls: [string, RequestInit | undefined][] = []
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
      calls.push([url, init])
      return Response.json(features())
    })
    const api = createApi('')
    expect(await api.features()).toEqual(features())
    expect(await api.setFeature('pictures', false)).toEqual(features())
    expect(calls[0][0]).toBe('/v0/features')
    expect(calls[1][0]).toBe('/v0/features/pictures')
    expect(calls[1][1]?.method).toBe('PUT')
    expect(JSON.parse(calls[1][1]?.body as string)).toEqual({ on: false })
  })

  it('answers busy for a 409 busy, and throws on anything else', async () => {
    const answers = [
      Response.json({ error: 'busy' }, { status: 409 }),
      Response.json({ error: 'not_installed' }, { status: 422 }),
      Response.json({ error: 'voice_off' }, { status: 409 }),
    ]
    vi.stubGlobal('fetch', async () => answers.shift())
    const api = createApi('')
    expect(await api.setFeature('voice', true)).toBe('busy')
    await expect(api.setFeature('voice', true)).rejects.toMatchObject({ status: 422 })
    await expect(api.setFeature('voice', true)).rejects.toMatchObject({ status: 409 })
  })
})

describe('voice refused as off', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('a clip answered 409 voice_off has no words and tells the page; other refusals are no words', async () => {
    const answers = [
      Response.json({ error: 'voice_off' }, { status: 409 }),
      Response.json({ error: 'unavailable' }, { status: 503 }),
      Response.json({ text: ' Hello ', ms: 5 }),
    ]
    vi.stubGlobal('fetch', async () => answers.shift())
    const off = vi.fn()
    const voice = new Voice(createApi(''), off)
    const wav = new Blob(['x'], { type: 'audio/wav' })
    expect(await voice.transcribe(wav)).toBeNull()
    expect(off).toHaveBeenCalledTimes(1)
    expect(await voice.transcribe(wav)).toBe('')
    expect(await voice.transcribe(wav)).toBe('Hello')
    expect(off).toHaveBeenCalledTimes(1)
  })

  it('the sample line answered 409 voice_off tells the page; a 409 of another kind does not', async () => {
    vi.stubGlobal(
      'AudioContext',
      class {
        resume = async () => {}
      },
    )
    const answers = [
      Response.json({ error: 'voice_off' }, { status: 409 }),
      Response.json({ error: 'taken' }, { status: 409 }),
    ]
    const off = vi.fn()
    const voice = new Voice({ preview: async () => answers.shift() } as unknown as Api, off)
    await voice.preview(null)
    expect(off).toHaveBeenCalledTimes(1)
    expect(voice.current().speaking).toBe(false)
    await voice.preview(null)
    expect(off).toHaveBeenCalledTimes(1)
  })
})
