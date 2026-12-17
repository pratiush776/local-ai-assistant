import { useRef, useState } from 'react'
import { FirstMessage } from '../components/FirstMessage'
import { SetTodayScreen } from '../components/todayScreen'
import type { Screen, TodayScreen } from '../core/types'
import { Today } from './Today'

export function Home() {
  const screen = useRef<(() => Screen | null) | null>(null)
  const [focus, setFocus] = useState<TodayScreen | null>(null)
  return (
    <SetTodayScreen.Provider value={setFocus}>
      <Today screen={screen} />
      <FirstMessage screen={screen} focus={focus} />
    </SetTodayScreen.Provider>
  )
}
