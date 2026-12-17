import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ChatsPanel } from '../src/components/ChatsPanel'
import { createApi } from '../src/core/api'
import { ServicesContext, type Services } from '../src/services'
import { chooseExpanded, groupExpanded, subscribeGroups } from '../src/theme/chatGroups'

// ChatMenu normally measures the document to position its popup.
vi.mock('../src/theme/rem', () => ({ rem: (value: number) => value * 16 }))
vi.mock('../src/services', async importOriginal => ({
  ...await importOriginal<typeof import('../src/services')>(),
  usePendingMessage: () => undefined,
  useAnswering: () => false,
}))

function panel(path: string, variant: 'panel' | 'sheet', empty = false) {
  const client = new QueryClient()
  client.setQueryData(['threads'], empty ? [] : ['A', 'B'].map((id, daysAgo) => ({
    thread_id: id,
    title: `Conversation ${id}`,
    last_message_at: new Date(2026, 11, 10 - daysAgo, 9).toISOString(),
  })))
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={[path]}>
      <ServicesContext value={{ api: createApi('') } as Services}>
        <QueryClientProvider client={client}>
          <ChatsPanel variant={variant} />
        </QueryClientProvider>
      </ServicesContext>
    </MemoryRouter>,
  )
}

describe('conversation navigation', () => {
  beforeEach(() => {
    vi.useFakeTimers({ now: new Date(2026, 11, 10, 10) })
    const storage = new Map<string, string>()
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => storage.get(key) ?? null,
      setItem: (key: string, value: string) => storage.set(key, value),
    })
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('keeps a single home and Apps before any messages', () => {
    const html = panel('/today', 'panel', true)
    expect(html.match(/href="\/today"/g)).toHaveLength(1)
    expect(html).toContain('>Apps</button>')
    expect(html).not.toMatch(/New chat|Collapse Today|Expand Today|Yesterday/)
  })

  it('links the whole Today bar and makes only older headings expandable', () => {
    const html = panel('/today', 'panel')
    expect(html).not.toContain('aria-current="page"')
    expect(html).toMatch(/href="\/today"[^>]*>.*Today<span[^>]*><svg.*<\/span><\/a>/)
    expect(html).toMatch(/href="\/c\/A".*Collapse Yesterday.*href="\/c\/B"/)
    expect(html).not.toMatch(/Collapse Today|Expand Today|href="\/history\//)
    expect(html.match(/aria-expanded="true"/g)).toHaveLength(1)
  })

  it('ignores an old closed Today preference and shares older choices between the sheet and dock', () => {
    vi.stubGlobal('window', new EventTarget())
    localStorage.setItem('splash-chats-today', 'closed')
    const changed = vi.fn()
    const unsubscribe = subscribeGroups(changed)
    chooseExpanded('yesterday', false)
    unsubscribe()
    expect(localStorage.getItem('splash-chats-yesterday')).toBe('closed')
    for (const variant of ['sheet', 'panel'] as const) {
      const html = panel('/c/A', variant)
      expect(html).toMatch(/aria-current="page"[^>]*href="\/c\/A".*Expand Yesterday/)
      expect(html).not.toContain('href="/c/B"')
    }
    chooseExpanded('yesterday', true)
    expect(changed).toHaveBeenCalledTimes(1)
    expect(panel('/c/B', 'panel')).toMatch(/aria-current="page"[^>]*href="\/c\/B"/)
  })

  it('defaults to expanded and retains the choice for this page if storage is blocked', () => {
    vi.stubGlobal('localStorage', undefined)
    expect(groupExpanded('earlier')).toBe(true)
    chooseExpanded('earlier', false)
    expect(groupExpanded('earlier')).toBe(false)
  })
})
