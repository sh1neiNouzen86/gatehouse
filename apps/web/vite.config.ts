import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// The dev proxy adds the API token server-side so it never ends up in the browser bundle.
const basePath = process.env.VITE_BASE_PATH ?? '/'
export default defineConfig({
  base: basePath.endsWith('/') ? basePath : basePath + '/',
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8787',
        headers: { Authorization: `Bearer ${process.env.GATEHOUSE_API_TOKEN ?? ''}` },
      },
    },
  },
  test: { environment: 'node' },
})
