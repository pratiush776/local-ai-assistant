import { defineConfig, devices } from '@playwright/test'

// The browser tests run the app against the stand-in backend, on ports of their own so a
// dev server already running is never reused by mistake.
const WEB_PORT = 4319
const MOCK_PORT = 8788

export default defineConfig({
  testDir: 'e2e',
  outputDir: 'test-results',
  // The stand-in keeps one set of chats in memory; the tests run one at a time against it.
  workers: 1,
  timeout: 45_000,
  reporter: 'list',
  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: 'node mock/dev.mjs',
    url: `http://127.0.0.1:${WEB_PORT}`,
    env: { SPLASH_WEB_PORT: String(WEB_PORT), SPLASH_MOCK_PORT: String(MOCK_PORT) },
    reuseExistingServer: false,
    timeout: 60_000,
  },
})
