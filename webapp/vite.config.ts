import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The V4 server (web/v4_app.py) serves the build at /app/ and the API on the same origin.
export default defineConfig({
  base: '/app/',
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { '/api': 'http://127.0.0.1:8800', '/v4': 'http://127.0.0.1:8800' },
  },
});
