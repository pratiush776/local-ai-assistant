import { useSyncExternalStore } from 'react'
import { chooseTheme, currentTheme, subscribeTheme } from '../theme/theme'
import { MoonIcon, SunIcon } from './Icons'

export function ThemeSwitch() {
  const theme = useSyncExternalStore(subscribeTheme, currentTheme)
  const next = theme === 'dark' ? 'light' : 'dark'
  return (
    <button
      type="button"
      aria-label={`Switch to ${next} theme`}
      onClick={() => chooseTheme(next)}
      // `theme-switch`: the one button that never moves (index.css).
      className="theme-switch flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-full text-ink"
    >
      {theme === 'dark' ? <SunIcon /> : <MoonIcon />}
    </button>
  )
}
