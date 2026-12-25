import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from '@tanstack/react-query'
import { flushSync } from 'react-dom'
import { Outlet, useLocation } from 'react-router'
import { createApi } from '../core/api'
import { SaveWatch } from '../core/chats'
import { handsFree } from '../core/handsfree'
import { LiveTurns } from '../core/live'
import { Looks, NEW_CHAT } from '../core/looks'
import type { PrivateSession } from '../core/private'
import { LocalPictures } from '../core/tray'
import { Voice } from '../core/voice'
import { WaitingMessages } from '../core/waiting'
import {
  changeUndone, PrivateDoor, ServicesContext, statusQuery, threadQuery, useAwayFollower, useServices, useVoiceFollowsFeatures,
  voiceQuery, type Services, type ShellContext,
} from '../services'
import { LockIcon } from './Icons'

const IDLE_MS = 30 * 60_000

/** A private transcript never enters the regular runtime, including React Query.
 * No chat list, automatic app reads, naming, save, or application drawer here. */
function privateProfile(session: PrivateSession) {
  const api = createApi(import.meta.env.VITE_API_BASE ?? '', session)
  const client = new QueryClient({
    defaultOptions: { queries: { networkMode: 'always', retry: false, gcTime: 0 } },
  })
  const live = new LiveTurns(api, {
    turnStarted() {},
    turnEnded: async (id) => (await client.fetchQuery({ ...threadQuery(api, id), staleTime: 0 })).turns.length,
    unreachable() {},
    shown() {},
    changed() {},
    undone: (id, requestId, undo) => changeUndone(client, api, id, requestId, undo),
  })
  const voice = new Voice(api, () => void client.invalidateQueries({ queryKey: voiceQuery(api).queryKey }))
  const services: Services = {
    privateSession: session, api, live, voice, looks: new Looks(), saves: new SaveWatch(),
    pictures: new LocalPictures(session.revoke), waiting: new WaitingMessages(),
  }
  return {
    services, client,
    close() {
      handsFree.stop()
      voice.dispose()
      live.dispose()
      client.clear()
      return session.close()
    },
  }
}

const states = {
  opening: 'Opening private chat…',
  unavailable: 'Couldn’t open a private chat. No message was sent.',
  closing: 'Ending private chat…',
  expired: 'Private chat ended. Open a new one to continue privately.',
  unconfirmed: 'Private chat closed on this device. Splash couldn’t confirm cleanup on the server.',
}

/** Change screens in place on Today. In particular, browser Back must never
 * restore an ended session, and loss of the token must never make a send public. */
export function PrivateGate({ children }: { children: ReactNode }) {
  const { api, voice, looks } = useServices()
  const regular = useQueryClient()
  const { key } = useLocation()
  const [phase, setPhase] = useState<keyof typeof states | 'active' | 'today'>('today')
  const [ended, setEnded] = useState(false)
  const beforeStart = useRef<(() => boolean) | null>(null)
  // Wait for a confirmed regular profile before exposing any entry point.
  const status = useQuery({ ...statusQuery(api), enabled: phase === 'today' })
  const eligible = status.isSuccess && status.data && !status.data.demo_at &&
    !status.data.decision_chat && !status.data.initiative_chat
  const [profile, setProfile] = useState<ReturnType<typeof privateProfile> | null>(null)
  const visit = useRef({ id: 0, active: null as typeof profile })
  const [page, setPage] = useState(key)
  if (page !== key) {
    setPage(key)
    setEnded(false)
    setPhase('today')
    setProfile(null)
  }
  const finish = useCallback((expired: boolean) => {
    const id = ++visit.current.id
    const old = visit.current.active
    visit.current.active = null
    setProfile(null)
    if (!old) {
      setPhase(expired ? 'expired' : 'today')
      return
    }
    setPhase('closing')
    // A delayed delete response must not leave the person stuck on this screen.
    const timeout = setTimeout(() => {
      if (id === visit.current.id) setPhase('unconfirmed')
    }, 8000)
    void old.close().then(
      () => {
        if (id === visit.current.id) {
          setEnded(!expired)
          setPhase(expired ? 'expired' : 'today')
        }
      },
      () => { if (id === visit.current.id) setPhase('unconfirmed') },
    ).finally(() => clearTimeout(timeout))
    // Only committed, approved actions should surface when Today reopens.
    void regular.invalidateQueries({ predicate: ({ queryKey }) => ['day', 'items', 'item', 'waiting'].includes(String(queryKey[0])) })
  }, [regular])

  function start() {
    if (!eligible || visit.current.active || phase === 'opening') return
    if (phase === 'today' && !beforeStart.current?.()) return
    const id = ++visit.current.id
    handsFree.stop()
    voice.discard()
    voice.stopSpeaking()
    looks.set(NEW_CHAT, null)
    setEnded(false)
    setPhase('opening')
    void api.startPrivate(() => {
      if (visit.current.id === id) finish(true)
    }).then(session => {
      if (visit.current.id !== id) {
        void session.close().catch(() => {})
        return
      }
      visit.current.active = privateProfile(session)
      setProfile(visit.current.active)
      setPhase('active')
    }, () => { if (id === visit.current.id) setPhase('unavailable') })
  }

  // Clear requests and credentials even on navigation, before the next page draws.
  useLayoutEffect(() => {
    const seen = visit.current
    return () => {
      seen.id++
      const old = seen.active
      seen.active = null
      if (old) void old.close().catch(() => {})
    }
  }, [key])

  useEffect(() => {
    if (phase !== 'active' && phase !== 'opening') return
    const session = profile?.services.privateSession
    const start = Date.now()
    let timer: ReturnType<typeof setTimeout>
    // The back/forward cache may freeze the DOM immediately on pagehide.
    const close = () => flushSync(() => finish(true))
    const check = () => {
      clearTimeout(timer)
      // Match server activity including voice and media. GET polls and a
      // stray click in the page can't keep an abandoned transcript visible.
      const remaining = (session?.lastAction ?? start) + IDLE_MS - Date.now()
      if (remaining <= 0) close()
      else timer = setTimeout(check, remaining)
    }
    check()
    window.addEventListener('pagehide', close)
    document.addEventListener('visibilitychange', check)
    return () => {
      clearTimeout(timer)
      window.removeEventListener('pagehide', close)
      document.removeEventListener('visibilitychange', check)
    }
  }, [phase, profile, finish])

  useEffect(() => {
    if (!ended) return
    const timer = setTimeout(() => setEnded(false), 4200)
    return () => clearTimeout(timer)
  }, [ended])
  if (phase === 'today') return <PrivateDoor value={eligible ? { start, ended, beforeStart } : null}>{children}</PrivateDoor>
  if (phase === 'active' && profile) return (
    <ServicesContext value={profile.services}>
      <QueryClientProvider client={profile.client}>
        <PrivateLayout end={() => finish(false)} />
      </QueryClientProvider>
    </ServicesContext>
  )
  return (
    <main className="flex h-full flex-col items-center justify-center gap-4 px-side text-center text-row text-ink">
      <LockIcon />
      <p role="status">{phase !== 'active' && states[phase]}</p>
      {phase !== 'closing' && (
        <div className="flex flex-wrap justify-center gap-2">
          <button type="button" onClick={() => finish(false)} className="min-h-11 cursor-pointer rounded-full bg-paper px-4">
            Back to Today
          </button>
          {eligible && phase !== 'opening' && (
            <button type="button" onClick={start} className="min-h-11 cursor-pointer rounded-full bg-ink px-4 text-paper">
              Start private chat
            </button>
          )}
        </div>
      )}
    </main>
  )
}

function PrivateLayout({ end }: { end: () => void }) {
  const [sourceSlot, setSourceSlot] = useState<HTMLDivElement | null>(null)
  useVoiceFollowsFeatures()
  useAwayFollower()
  return (
    <div className="relative flex h-full overflow-clip bg-tint/55 wide:gap-3 wide:p-3">
      <div className="chats-side relative isolate flex min-h-0 min-w-0 flex-1 flex-col">
        <header className="grid shrink-0 grid-cols-[minmax(0,1fr)_3.5rem_minmax(0,1fr)] items-center px-side pt-4 pb-2 text-meta wide:pt-0">
          <span className="flex w-fit items-center gap-1.5 rounded-full bg-ink px-3 py-1.5 font-semibold text-paper">
            <LockIcon /> Private
          </span>
          <button type="button" aria-label="End private chat" onClick={end}
            className="col-start-3 min-h-11 cursor-pointer justify-self-end rounded-full border border-rule bg-paper px-3.5 font-semibold text-ink pointer-fine:hover:bg-tint">
            End<span className="hidden wide:inline"> private chat</span>
          </button>
        </header>
        <main className="flex min-h-0 min-w-0 flex-1 flex-col">
          <Outlet context={{ sourceSlot, openApp() {}, onPaper: false, paper: null, opening: null, setOpening() {} } satisfies ShellContext} />
        </main>
      </div>
      <div ref={setSourceSlot} className="contents" />
    </div>
  )
}

export function PrivateTools({ session, running }: { session: PrivateSession; running: boolean }) {
  const [enabled, setEnabled] = useState(false)
  const [changing, setChanging] = useState(false)
  const [failed, setFailed] = useState(false)
  async function change() {
    setChanging(true)
    setFailed(false)
    try {
      await session.knowledge(!enabled)
      setEnabled(!enabled)
    } catch {
      setFailed(true)
    } finally {
      setChanging(false)
    }
  }
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-3 px-2 pb-1 text-chip text-ink-muted">
      <button type="button" role="switch" aria-checked={enabled} aria-label="Use my Knowledge"
        disabled={running || changing} onClick={() => void change()}
        className="flex min-h-11 cursor-pointer items-center gap-2 font-semibold text-ink disabled:cursor-default disabled:opacity-65">
        <span aria-hidden className={`flex h-4.5 w-7.5 shrink-0 items-center rounded-full p-0.5 ${enabled ? 'bg-ink' : 'bg-ink-muted/60'}`}>
          <span className={`size-3.5 rounded-full bg-paper transition-transform motion-reduce:transition-none ${enabled ? 'translate-x-3' : ''}`} />
        </span>
        Use my Knowledge
      </button>
      <span role="status">{failed ? 'Couldn’t confirm access. Try again.' : changing ? 'Updating…'
        : enabled ? 'Read-only access ends with this chat.' : 'Knowledge off'}</span>
    </div>
  )
}
