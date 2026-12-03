import { test as base, expect } from '@playwright/test'

/**
 * Every test fails if the page asked anything of another origin: the page loads nothing
 * from a third party (fonts are bundled, the calls go to its own origin).
 */
export const test = base.extend<{ sameOrigin: void }>({
  sameOrigin: [
    async ({ page, baseURL }, use) => {
      const origin = new URL(baseURL ?? '').origin
      const foreign: string[] = []
      page.on('request', (request) => {
        const url = new URL(request.url())
        if (url.protocol === 'data:' || url.protocol === 'blob:') return
        if (url.origin !== origin) foreign.push(request.url())
      })
      await use()
      expect(foreign, 'requests that left the page origin').toEqual([])
    },
    { auto: true },
  ],
})

export { expect }
