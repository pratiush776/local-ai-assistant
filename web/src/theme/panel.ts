import { rememberAppearance } from './desktop'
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

/** True while the window is in the wide layout. */
export function isWide(): boolean {
  return window.matchMedia(WIDE_LAYOUT).matches
}

export function subscribeWide(listener: () => void): () => void {
  const wide = window.matchMedia(WIDE_LAYOUT)
  wide.addEventListener('change', listener)
  return () => wide.removeEventListener('change', listener)
}

/**
 * The two buttons that swap places when the panel closes or docks: the panel's own close
 * button and the top bar's Chats button. The one pressed disappears, so focus is handed to
 * the other (`handFocusTo`).
 */
export const CLOSE_CHATS_ID = 'close-chats'
export const OPEN_CHATS_ID = 'open-chats'

/**
 * An item of the chats panel (Today, Apps, a chat's row) under a pointer that can hover:
 * a faint `tint` while hovered. A finger leaves no hover behind. Pressed, each item takes
 * the whole `tint` (Today while held, Apps while its menu is open, a chat's row while its
 * link is held). The colour eases in (src/index.css).
 */
export const ROW_HOVER = 'pointer-fine:hover:bg-tint/50'

/** Moves focus to the element with `id` once the page has drawn it. */
export function handFocusTo(id: string): void {
  requestAnimationFrame(() => document.getElementById(id)?.focus())
}

/** Moves focus to the first of the elements with `ids` that is there once the page has drawn. */
export function handFocusToFirst(ids: string[]): void {
  requestAnimationFrame(() => {
    const target = ids.map((id) => document.getElementById(id)).find((element) => element !== null)
    target?.focus()
  })
}

/**
 * Moves focus back to the element with `id` once the page has drawn it, unless something
 * took the focus meanwhile (a press elsewhere that closed what held it keeps its own).
 */
export function handFocusBack(id: string): void {
  requestAnimationFrame(() => {
    const at = document.activeElement
    if (at === null || at === document.body) document.getElementById(id)?.focus()
  })
}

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
  rememberAppearance(STORAGE_KEY, state)
  applyPanel(state)
}

/** Called once at start. */
export function startPanel(): void {
  applyPanel(storedPanel())
}
