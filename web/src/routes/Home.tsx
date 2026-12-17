import { useRef, useState } from 'react'
import { useLocation } from 'react-router'
import { FirstMessage } from '../components/FirstMessage'
import { SetTodayScreen } from '../components/todayScreen'
import type { Screen, TodayScreen } from '../core/types'
import { Today } from './Today'

export function Home() {
  const location = useLocation()
  const screen = useRef<(() => Screen | null) | null>(null)
  const [focus, setFocus] = useState<TodayScreen | null>(null)
  return (
    <SetTodayScreen.Provider value={setFocus}>
      {/* Reopening Today returns to Overview without throwing away a draft. */}
      <Today key={location.key} screen={screen} />
      <FirstMessage screen={screen} focus={focus} />
    </SetTodayScreen.Provider>
  )
}
