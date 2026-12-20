import { useRef, useState } from 'react'
import { Link, Navigate, useLocation } from 'react-router'
import { DayIsland } from '../components/DayIsland'
import { Hello } from '../components/DesktopWelcome'
import { useDesktopProfile } from '../components/useDesktopProfile'
import { FirstMessage } from '../components/FirstMessage'
import { SetTodayScreen } from '../components/todayScreen'
import type { Screen, TodayScreen } from '../core/types'
import { Today } from './Today'
import { useServices } from '../services'
import { ConversationView } from './Conversation'

export function Home() {
  const { privateSession } = useServices()
  if (privateSession) return <ConversationView threadId={privateSession.threadId} />
  return <TodayHome />
}

function TodayHome() {
  const location = useLocation()
  const profile = useDesktopProfile()
  const resume = profile?.resume ? `/c/${encodeURIComponent(profile.resume)}` : null
  const hello = !!profile && !resume && (!profile.onboarded || location.state?.meeting === true)
  const screen = useRef<(() => Screen | null) | null>(null)
  const [focus, setFocus] = useState<TodayScreen | null>(null)
  if (resume && location.state?.meeting) return <Navigate replace to={resume} />
  return (
    <SetTodayScreen.Provider value={setFocus}>
      {/* Reopening Today returns to Overview without throwing away a draft. */}
      {hello ? (
        <DayIsland receipt={null} disabled={false} screenRef={screen} change={() => {}}>
          <Hello first={!profile.onboarded} />
        </DayIsland>
      ) : <Today key={location.key} screen={screen} />}
      {resume && <Link to={resume} className="mx-auto mb-1 rounded-full px-3 py-2 text-meta text-ink-muted hover:bg-tint hover:text-ink">
        Continue introduction
      </Link>}
      <FirstMessage screen={screen} focus={hello ? null : focus} hello={hello} />
    </SetTodayScreen.Provider>
  )
}
