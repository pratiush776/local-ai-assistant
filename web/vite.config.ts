import { readFileSync } from 'node:fs'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { VitePWA } from 'vite-plugin-pwa'

/** A light-theme colour from src/theme/tokens.css, so the manifest holds no second copy. */
function lightToken(name: string): string {
  const css = readFileSync(new URL('./src/theme/tokens.css', import.meta.url), 'utf8')
  const light = css.slice(css.indexOf(':root'), css.indexOf('}', css.indexOf(':root')))
  const value = light.match(new RegExp(`--${name}:\\s*([^;]+);`))?.[1]
  if (!value) throw new Error(`src/theme/tokens.css has no light --${name}`)
  return value.trim()
}

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    VitePWA({
      registerType: 'autoUpdate',
      // While the product is being built the page keeps no saved copy of itself: a service
      // worker would go on showing the previous build until every tab was closed. This one
      // removes any worker already installed. Take the line out to make the app work offline.
      selfDestroying: true,
      injectRegister: 'script-defer',
      // Placeholder icon: generated from this one SVG.
      pwaAssets: {
        image: 'public/icon.svg',
        preset: 'minimal-2023',
        overrideManifestIcons: true,
        injectThemeColor: false,
      },
      manifest: {
        name: 'Splash',
        short_name: 'Splash',
        display: 'standalone',
        start_url: '/',
        theme_color: lightToken('bone'),
        background_color: lightToken('bone'),
      },
      // The service worker stores only the app's built files. Every /v0 call goes to the
      // network: nothing caches it at run time, and the navigation fallback skips it.
      workbox: {
        globPatterns: ['**/*.{js,css,html,svg,png,ico,woff2}'],
        navigateFallback: 'index.html',
        navigateFallbackDenylist: [/^\/v0(\/|$)/],
        runtimeCaching: [],
      },
      devOptions: { enabled: false },
    }),
  ],
  server: {
    // In development the page and the calls share the dev server's origin; the calls are
    // passed on to the backend (`npm run dev:mock` points this at the stand-in). So is
    // `/open`, the backend's way in: opening `/open?k=<secret>` on the dev server gives
    // its origin the backend's window cookie, which the calls then carry.
    proxy: {
      '/v0': { target: process.env.SPLASH_BACKEND ?? 'http://127.0.0.1:8000' },
      '/open': { target: process.env.SPLASH_BACKEND ?? 'http://127.0.0.1:8000' },
    },
  },
})
