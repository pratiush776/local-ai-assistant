import { useRef, useState } from 'react'
import { useLocation } from 'react-router'
import { FirstMessage } from '../components/FirstMessage'
import { BeginChat, SetTodayScreen, type BeginsChat } from '../components/todayScreen'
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
  const screen = useRef<(() => Screen | null) | null>(null)
  const beginChat = useRef<BeginsChat | null>(null)
  const [focus, setFocus] = useState<TodayScreen | null>(null)
  return (
    <SetTodayScreen.Provider value={setFocus}>
      <BeginChat.Provider value={beginChat}>
        {/* Reopening Today returns to Overview without throwing away a draft. */}
        <Today key={location.key} screen={screen} />
      </BeginChat.Provider>
      <FirstMessage screen={screen} focus={focus} beginChat={beginChat} />
    </SetTodayScreen.Provider>
  )
}
