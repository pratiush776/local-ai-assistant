import { rememberAppearance } from './desktop'
/*
 * The theme follows the system ("Match the Mac") until Light or Dark is chosen in
 * Settings; that choice is then remembered on this device, and choosing "Match the Mac"
 * forgets it. index.html applies the starting theme before first paint with the same key
 * and rule, so the page never shows the other theme first.
 */

export type Theme = 'light' | 'dark'

/** What Settings offers: a theme, or the system's (`system`). */
export type ThemeChoice = Theme | 'system'

const STORAGE_KEY = 'splash-theme'
const darkQuery = () => window.matchMedia('(prefers-color-scheme: dark)')
const listeners = new Set<() => void>()
/** The choice of this page: the remembered one at start, then each made here. */
let choice: ThemeChoice = 'system'

function storedTheme(): Theme | null {
  try {
    const value = localStorage.getItem(STORAGE_KEY)
    return value === 'light' || value === 'dark' ? value : null
  } catch {
    return null // storage is blocked (a private window): follow the system
  }
}

function systemTheme(): Theme {
  return darkQuery().matches ? 'dark' : 'light'
}

/** The choice in Settings. */
export function chosenTheme(): ThemeChoice {
  return choice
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

/**
 * Settings' choice: a theme is applied and remembered on this device; `system` forgets
 * the remembered one and follows the system again, also as it changes later.
 */
export function chooseTheme(next: ThemeChoice): void {
  choice = next
  try {
    if (next === 'system') localStorage.removeItem(STORAGE_KEY)
    else localStorage.setItem(STORAGE_KEY, next)
  } catch {
    // Storage is blocked: the choice holds until the page closes.
  }
  rememberAppearance(STORAGE_KEY, next)
  applyTheme(next === 'system' ? systemTheme() : next)
}

/** Called once at start: applies the theme and follows the system while nothing is chosen. */
export function startTheme(): void {
  choice = storedTheme() ?? 'system'
  applyTheme(choice === 'system' ? systemTheme() : choice)
  darkQuery().addEventListener('change', (event) => {
    if (choice === 'system') applyTheme(event.matches ? 'dark' : 'light')
  })
}
