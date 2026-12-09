import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider } from 'react-router/dom'
import '@fontsource-variable/figtree'
import '@fontsource-variable/bricolage-grotesque/opsz.css'
import './index.css'
import { router } from './router'
import { createApi } from './core/api'
import { SaveWatch } from './core/chats'
import { DraftChat } from './core/draft'
import { LiveTurns } from './core/live'
import { LocalPictures } from './core/tray'
import { Voice } from './core/voice'
import { WaitingMessages } from './core/waiting'
import { retryUnlessMissing, ServicesContext, threadQuery, threadsQuery, voiceQuery } from './services'
import { startPanel } from './theme/panel'
import { startTheme } from './theme/theme'

startTheme()
startPanel()

const api = createApi(import.meta.env.VITE_API_BASE ?? '')

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: retryUnlessMissing } },
})

const live = new LiveTurns(api, {
  // The chats list refreshes when a turn starts and when it ends.
  turnStarted: () => void queryClient.invalidateQueries({ queryKey: threadsQuery(api).queryKey }),
  turnEnded: async (threadId) => {
    void queryClient.invalidateQueries({ queryKey: threadsQuery(api).queryKey })
    await queryClient.fetchQuery({ ...threadQuery(api, threadId), staleTime: 0 })
  },
  // Asking for the chats again is how the page finds out, and says, that the backend is
  // not there (Shell).
  unreachable: () => void queryClient.invalidateQueries({ queryKey: threadsQuery(api).queryKey }),
})

const saves = new SaveWatch()

// Voice refused as off (switched off, or away): what the page can do by voice is read again.
const voice = new Voice(api, () => void queryClient.invalidateQueries({ queryKey: voiceQuery(api).queryKey }))

const pictures = new LocalPictures()

const waiting = new WaitingMessages()

// Read into the page as it is checked, so the new-chat screen draws its app, if it has
// one open, from the start.
const draft = new DraftChat()
draft.restore((id) => queryClient.fetchQuery(threadQuery(api, id)))

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ServicesContext value={{ api, live, saves, draft, voice, pictures, waiting }}>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </ServicesContext>
  </StrictMode>,
)
