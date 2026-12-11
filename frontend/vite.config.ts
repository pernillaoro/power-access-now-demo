import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// In development the API runs on :8000. With VITE_API_URL unset, the app calls
// /api on its own address and this proxy passes those calls to the API.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  // MapLibre and deck.gl are ~1 MB each (WebGL map engines); that's expected.
  build: { chunkSizeWarningLimit: 1600 },
  server: {
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
})
