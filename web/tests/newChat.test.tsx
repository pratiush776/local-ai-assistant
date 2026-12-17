import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { createApi } from '../src/core/api'
import { NewChat } from '../src/routes/NewChat'
import { ServicesContext, type Services } from '../src/services'

// The composer and open-app subscriptions require browser state.
vi.mock('../src/components/Composer', () => ({
  MESSAGE_FIELD_ID: 'message',
  Composer: ({ placeholder }: { placeholder?: string }) => <textarea placeholder={placeholder} />,
}))
vi.mock('../src/services', async importOriginal => ({
  ...await importOriginal<typeof import('../src/services')>(),
  useLook: () => null,
  useMessagesWait: () => ({ away: false, waits: false }),
}))

function render(client: QueryClient, mode: 'initiative' | 'decision' | 'normal' = 'initiative') {
  client.setQueryData(['status'], { initiative_chat: mode === 'initiative', decision_chat: mode === 'decision' })
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={[{ pathname: '/', state: { findingId: 'focus' } }]}>
      <ServicesContext value={{ api: createApi('') } as Services}>
        <QueryClientProvider client={client}><NewChat /></QueryClientProvider>
      </ServicesContext>
    </MemoryRouter>,
  )
}

describe('new chat suggestions', () => {
  const calendar = 'What’s on my calendar today?'
  const day = ['day', 0]
  const project = { id: 'focus', summary: 'Rehearsal notes', personal: { title: 'A short rehearsal' } }

  it('offers schedule questions alone when there are no current findings', () => {
    const client = new QueryClient()
    client.setQueryData(day, { morning: { findings: [] } })
    const html = render(client)
    expect(html).toContain(calendar)
    expect(html).toContain('What’s next?')
    expect(html).toContain('Earlier messages stay in this chat.')
    expect(html).not.toContain('find overnight')
    expect(html).not.toContain('or a finding')
  })

  it('keeps the calendar available for a local proposal with or without a web finding', () => {
    const client = new QueryClient()
    client.setQueryData(day, { morning: { findings: [project] } })
    const local = render(client)
    expect(local).toContain('What about a short rehearsal?')
    expect(local).toContain(calendar)
    expect(local).not.toContain('find on the web')
    client.setQueryData(day, { morning: { findings: [project, { web: {} }] } })
    const both = render(client)
    expect(both).toContain('What did you find on the web?')
    expect(both).toContain(calendar)
  })

  it('hides a stale selected finding and its starter after a failed refresh', async () => {
    const client = new QueryClient()
    client.setQueryData(day, { morning: { findings: [project] } })
    expect(render(client)).toContain(project.summary)
    await client.prefetchQuery({ queryKey: day, queryFn: async () => { throw new Error('Unavailable') }, retry: false })
    const html = render(client)
    expect(html).not.toMatch(/rehearsal/i)
    expect(html).toContain(calendar)
  })

  it('keeps comparison and ordinary chat suggestions separate', () => {
    const client = new QueryClient()
    client.setQueryData(day, { morning: { findings: [{ comparison: {} }] } })
    expect(render(client, 'decision')).toContain('Which method looks better?')
    expect(render(client, 'decision')).not.toContain(calendar)
    expect(render(client, 'normal')).toContain('Any unread mail?')
  })
})
