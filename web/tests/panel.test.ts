import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import {
  choosePanel,
  currentPanel,
  startPanel,
  subscribePanel,
  WIDE_LAYOUT,
} from '../src/theme/panel'

// The tests run in Node: the page's storage and root element are stood in for.
let stored: Map<string, string>
let root: { dataset: Record<string, string> }

beforeEach(() => {
  stored = new Map()
  root = { dataset: {} }
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => stored.get(key) ?? null,
    setItem: (key: string, value: string) => void stored.set(key, value),
  })
  vi.stubGlobal('document', { documentElement: root })
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('the chats panel choice', () => {
  it('passes only the appearance choice to the Mac window', () => {
    const postMessage = vi.fn()
    vi.stubGlobal('window', { webkit: { messageHandlers: { splashPreference: { postMessage } } } })
    choosePanel('closed')
    expect(postMessage).toHaveBeenCalledWith({ key: 'splash-panel', value: 'closed' })
  })

  it('is open when nothing is stored', () => {
    startPanel()
    expect(currentPanel()).toBe('open')
    expect(root.dataset.panel).toBe('open')
  })

  it('reads a stored closed panel at start', () => {
    stored.set('splash-panel', 'closed')
    startPanel()
    expect(currentPanel()).toBe('closed')
  })

  it('is open when the stored value is unknown', () => {
    stored.set('splash-panel', 'sideways')
    startPanel()
    expect(currentPanel()).toBe('open')
  })

  it('is open when storage is blocked, and a choice still holds for the page', () => {
    vi.stubGlobal('localStorage', {
      getItem: () => {
        throw new Error('blocked')
      },
      setItem: () => {
        throw new Error('blocked')
      },
    })
    startPanel()
    expect(currentPanel()).toBe('open')
    choosePanel('closed')
    expect(currentPanel()).toBe('closed')
  })

  it('stores a choice under splash-panel, applies it and tells the page', () => {
    startPanel()
    const listener = vi.fn()
    const unsubscribe = subscribePanel(listener)
    choosePanel('closed')
    expect(stored.get('splash-panel')).toBe('closed')
    expect(currentPanel()).toBe('closed')
    expect(listener).toHaveBeenCalledTimes(1)

    choosePanel('open')
    expect(stored.get('splash-panel')).toBe('open')
    expect(currentPanel()).toBe('open')
    unsubscribe()
    choosePanel('closed')
    expect(listener).toHaveBeenCalledTimes(2)
  })

  it('a stored choice is read again on the next start', () => {
    choosePanel('closed')
    root.dataset = {}
    startPanel()
    expect(currentPanel()).toBe('closed')
  })
})

describe('the wide layout', () => {
  it('is asked the same way in TypeScript as in the stylesheet', () => {
    const css = readFileSync(join(import.meta.dirname, '..', 'src', 'index.css'), 'utf8')
    const width = css.match(/--breakpoint-wide:\s*([^;]+);/)?.[1]
    expect(width).toBeDefined()
    expect(WIDE_LAYOUT).toBe(`(width >= ${width})`)
  })
})
