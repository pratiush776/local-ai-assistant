/*
 * The chats panel in a wide window: docked (open) or closed. Open until it is closed; the
 * choice is then remembered on this device. index.html applies the starting state before
 * first paint with the same key and rule, so the page never shows the other state first.
 */

export type PanelState = 'open' | 'closed'

/**
 * The wide layout, where the panel is docked: the `wide` breakpoint of src/index.css. Under
 * it the panel is a full-screen sheet.
 */
export const WIDE_LAYOUT = '(width >= 56rem)'

const STORAGE_KEY = 'splash-panel'
const listeners = new Set<() => void>()

/** The remembered choice, or open when nothing (or something unknown) is stored. */
function storedPanel(): PanelState {
  try {
    return localStorage.getItem(STORAGE_KEY) === 'closed' ? 'closed' : 'open'
  } catch {
    return 'open' // storage is blocked (a private window): the panel starts open
  }
}

export function currentPanel(): PanelState {
  return document.documentElement.dataset.panel === 'closed' ? 'closed' : 'open'
}

function applyPanel(state: PanelState): void {
  document.documentElement.dataset.panel = state
  for (const listener of listeners) listener()
}

export function subscribePanel(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** Closing or docking the panel: apply it and remember it on this device. */
export function choosePanel(state: PanelState): void {
  try {
    localStorage.setItem(STORAGE_KEY, state)
  } catch {
    // Storage is blocked: the choice holds until the page closes.
  }
  applyPanel(state)
}

/** Called once at start. */
export function startPanel(): void {
  applyPanel(storedPanel())
}
