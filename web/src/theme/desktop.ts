// Mac windows use an ephemeral WebKit store per launch. Mirror only the named
// appearance preferences. Browser profiles continue to use localStorage.
type Desktop = Window & {
  webkit?: { messageHandlers?: { splashPreference?: { postMessage: (choice: { key: string; value: string }) => void } } }
}

export function rememberAppearance(key: string, value: string) {
  if (typeof window === 'undefined') return
  const bridge = (window as Desktop).webkit?.messageHandlers?.splashPreference
  bridge?.postMessage({ key, value })
}
