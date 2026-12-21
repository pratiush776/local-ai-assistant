// Mac windows use an ephemeral WebKit store per launch. Mirror only the named
// appearance preferences. Browser profiles continue to use localStorage.
type Desktop = Window & {
  webkit?: {
    messageHandlers?: {
      splashPreference?: { postMessage: (choice: { key: string; value: string }) => void }
      splashReset?: { postMessage: (choice: 'request') => void }
    }
  }
}

export function rememberAppearance(key: string, value: string) {
  if (typeof window === 'undefined') return
  const bridge = (window as Desktop).webkit?.messageHandlers?.splashPreference
  bridge?.postMessage({ key, value })
}

/** Only the Mac host can confirm or carry out a reset. */
export function desktopResetRequest() {
  if (typeof window === 'undefined') return
  const bridge = (window as Desktop).webkit?.messageHandlers?.splashReset
  if (typeof bridge?.postMessage === 'function') return () => bridge.postMessage('request')
}
