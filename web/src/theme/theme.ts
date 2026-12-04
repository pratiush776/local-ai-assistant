/*
 * The theme follows the system until the switch is used; the choice is then remembered on
 * this device. index.html applies the starting theme before first paint with the same key
 * and rule, so the page never shows the other theme first.
 */

export type Theme = 'light' | 'dark'

const STORAGE_KEY = 'splash-theme'
const darkQuery = () => window.matchMedia('(prefers-color-scheme: dark)')
const listeners = new Set<() => void>()

function storedTheme(): Theme | null {
  try {
    const value = localStorage.getItem(STORAGE_KEY)
    return value === 'light' || value === 'dark' ? value : null
  } catch {
    return null // storage is blocked (a private window): follow the system
  }
}

export function currentTheme(): Theme {
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'
}

function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme
  // The browser's and the installed app's frame take the page colour of the theme.
  const bone = getComputedStyle(document.documentElement).getPropertyValue('--bone').trim()
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', bone)
  for (const listener of listeners) listener()
}

export function subscribeTheme(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** The switch: apply the theme and remember it on this device. */
export function chooseTheme(theme: Theme): void {
  try {
    localStorage.setItem(STORAGE_KEY, theme)
  } catch {
    // Storage is blocked: the choice holds until the page closes.
  }
  applyTheme(theme)
}

/** Called once at start: applies the theme and follows the system while nothing is chosen. */
export function startTheme(): void {
  const query = darkQuery()
  applyTheme(storedTheme() ?? (query.matches ? 'dark' : 'light'))
  query.addEventListener('change', (event) => {
    if (storedTheme() === null) applyTheme(event.matches ? 'dark' : 'light')
  })
}
