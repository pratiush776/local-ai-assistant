import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { RouterProvider } from 'react-router/dom'
import '@fontsource-variable/figtree'
import '@fontsource-variable/bricolage-grotesque/opsz.css'
import './index.css'
import { router } from './router'
import { DesktopWelcome } from './components/DesktopWelcome'
import { answerOver } from './components/useMeeting'
import { refreshOwner } from './components/useNotes'
import { createApi } from './core/api'
import { SaveWatch } from './core/chats'
import { LiveTurns } from './core/live'
import { Looks } from './core/looks'
import { LocalPictures } from './core/tray'
import { Voice } from './core/voice'
import { WaitingMessages } from './core/waiting'
import {
  appsQuery,
  assistantChanged,
  changeUndone,
  readFailed,
  retryUnlessMissing,
  savedLive,
  ServicesContext,
  showLive,
  threadQuery,
  threadsQuery,
  voiceQuery,
  waitingQuery,
} from './services'
import { startPanel } from './theme/panel'
import { startTheme } from './theme/theme'

startTheme()
startPanel()

const api = createApi(import.meta.env.VITE_API_BASE ?? '')

// How each place's island looks: the page's alone, lost on a reload.
const looks = new Looks()

// The backend is on this Mac: a read is made whether or not the browser thinks it is
// online, never paused waiting for a network.
const queryClient: QueryClient = new QueryClient({
  defaultOptions: { queries: { retry: retryUnlessMissing, networkMode: 'always' } },
  // A mail read answered `not_connected` clears what the page kept of the mailbox.
  queryCache: new QueryCache({
    onError: (error, query) => readFailed(queryClient, looks, live, error, query.queryKey),
  }),
})

const live = new LiveTurns(api, {
  // The chats list refreshes when a turn starts and when it ends; so do the questions
  // that wait, which lock the rows they are about.
  turnStarted: () => void queryClient.invalidateQueries({ queryKey: threadsQuery(api).queryKey }),
  turnEnded: async (threadId) => {
    void queryClient.invalidateQueries({ queryKey: threadsQuery(api).queryKey })
    void queryClient.invalidateQueries({ queryKey: waitingQuery(api).queryKey })
    answerOver(queryClient, threadId)
    const { queryKey } = threadQuery(api, threadId)
    // A read under way (`useNotesFollower`) may have been made before the turn was over.
    await queryClient.cancelQueries({ queryKey })
    const thread = await queryClient.fetchQuery({ ...threadQuery(api, threadId), staleTime: 0 })
    if (!thread.noting && thread.turns.at(-1)?.noted) void refreshOwner(queryClient)
    return thread.turns.length
  },
  // Asking for the chats again is how the page finds out, and says, that the backend is
  // not there (Shell).
  unreachable: () => void queryClient.invalidateQueries({ queryKey: threadsQuery(api).queryKey }),
  // A list or an item the assistant showed, or the app it closed: drawn in the island of
  // the chat in view, live.
  shown: (threadId, show, isLive) => void showLive(queryClient, api, looks, threadId, show, isLive),
  // Items the assistant changed: the lists and items that hold them are read again, and a
  // list it showed lets them go. One saved in a spoken turn, or in the first meeting, opens
  // where it lives.
  changed: (threadId, refs, isLive, turn) => {
    void assistantChanged(queryClient, queryClient.getQueryData(appsQuery(api).queryKey), looks, refs)
    void savedLive(queryClient, api, looks, threadId, refs, isLive, turn)
  },
  undone: (threadId, requestId, undo) => changeUndone(queryClient, api, threadId, requestId, undo),
})

const saves = new SaveWatch()

// Voice refused as off (switched off, or away): what the page can do by voice is read again.
const voice = new Voice(api, () => void queryClient.invalidateQueries({ queryKey: voiceQuery(api).queryKey }))

const pictures = new LocalPictures()

const waiting = new WaitingMessages()

// The personal Mac window supplies this flag before the page starts.
const app = <RouterProvider router={router} />
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ServicesContext value={{ api, live, saves, looks, voice, pictures, waiting }}>
      <QueryClientProvider client={queryClient}>
        {document.documentElement.hasAttribute('data-splash-personal') || ('splashDesktop' in window && window.splashDesktop === true) ? <DesktopWelcome>{app}</DesktopWelcome> : app}
      </QueryClientProvider>
    </ServicesContext>
  </StrictMode>,
)
