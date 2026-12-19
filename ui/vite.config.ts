import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000,
    proxy: { '/api': { target: process.env.CONSOLE_API ?? 'http://localhost:8700', changeOrigin: true } },
  },
  build: { chunkSizeWarningLimit: 1500 },
});
