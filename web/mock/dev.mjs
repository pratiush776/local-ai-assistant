// `npm run dev:mock`: the stand-in backend and the dev server in one process, with the
// dev server passing /v0 on to the stand-in, and the browser tests' `POST /__reset` too.

import { createServer } from 'vite'
import { startMockServer } from './server.mjs'

const mockPort = Number(process.env.SPLASH_MOCK_PORT ?? 8787)
const webPort = Number(process.env.SPLASH_WEB_PORT ?? 5173)

await startMockServer(mockPort)
console.log(`Stand-in backend on http://127.0.0.1:${mockPort}`)

process.env.SPLASH_BACKEND = `http://127.0.0.1:${mockPort}`
const vite = await createServer({
  server: {
    host: '127.0.0.1',
    port: webPort,
    strictPort: true,
    proxy: { '/__reset': { target: process.env.SPLASH_BACKEND } },
  },
})
await vite.listen()
vite.printUrls()
