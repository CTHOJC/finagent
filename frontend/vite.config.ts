import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// Dev only: /api proxies to the backend so the frontend never needs
// a hardcoded backend host in components. Production uses nginx.conf.
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
      // /health is top-level, not under /api/v1; proxy it too so the
      // Workspace status display works in dev (nginx.conf does the
      // same in production).
      '/health': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
